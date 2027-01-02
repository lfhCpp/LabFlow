"""One supervised output owns its instrument until verified release. No task queue."""

import math
import statistics
import threading
import time
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from labflow.tek import _log
from labflow.workspace import now

from ..storage import unique
from . import scan


def match_point(params, output_id, step, channel, target):
    if (
        params["output_id"] != output_id
        or params["step"] != step
        or params["channel"] != channel
        or params["voltage_v"] == target
    ):
        raise PermissionError("Wrong session, point, channel or unchanged target")


class CurrentWatch:
    """Optional advisory only. Compare to the first settled window of this output."""

    def __init__(self, delta, duration):
        self.delta = delta
        self.duration = duration
        self.reset()

    def reset(self):
        self.window = []
        self.baseline = None
        self.since = None
        self.warned = False

    def update(self, t, current, stable):
        if not stable or current is None:
            self.reset()
            return None
        if self.delta is None:
            return None
        if self.baseline is None:
            self.window.append((t, current))
            if len(self.window) >= 5 and t - self.window[0][0] >= self.duration:
                self.baseline = statistics.median(v for _, v in self.window)
            return None
        if abs(current - self.baseline) < self.delta:
            self.since = None
            self.warned = False
        elif self.since is None:
            self.since = t
        elif not self.warned and t - self.since >= self.duration:
            self.warned = True
            return dict(
                baseline_ua=self.baseline,
                delta_ua=current - self.baseline,
                duration_s=t - self.since,
                threshold_ua=self.delta,
            )
        return None


class Output(threading.Event):
    """Cancellation plus a readback channel for a maintained plugin."""

    def __init__(self, hub, key, params):
        super().__init__()
        self.hub, self.key = hub, key
        self.id = uuid4().hex
        self.params = params
        self.started = threading.Event()
        self.reply = None
        self.error = None
        self.end = None
        self.recheck = 0
        self.off_verified = False
        self.last = None
        self.stable_since = None
        self.warning = None
        self.watch = CurrentWatch(params.get("warn_delta_ua"), params.get("warn_seconds", 5))
        self.reason = None
        self.triggered = False
        self.adjust_lock = threading.Lock()
        self.pending = None
        self.step = 0
        self.target = params.get("voltage_v")

    def run(self, msg, confirm):
        try:
            self.hub.dispatch(msg, confirm, self)
            if self.reply is None:
                raise RuntimeError("Output ended before first verified sample")
        except Exception as exc:
            self.error = exc
        finally:
            self.started.set()

    def start(self, msg, confirm):
        threading.Thread(
            target=self.run, args=(msg, confirm), name="output-" + self.key, daemon=False
        ).start()
        self.started.wait()
        if self.error:
            raise self.error
        return self.reply

    def adjustment_ready(self, params):
        from labflow.panels import current_observation

        h = self.hub
        link = h.links[self.key]
        row = link.get("output") or {}
        match_point(params, self.id, self.step, self.params["channel"], self.target)
        self.check_deadline(time.monotonic())
        if (
            self.is_set()
            or h.tasks.get(self.key) is not self
            or not getattr(self, "detector_review", None)
            or not self.detector_review["channels"]
            or row.get("id") != self.id
            or row.get("phase") != "stable"
            or row.get("step") != self.step
            or not current_observation(link)
            or h.board.state.get("active")
            or any(getattr(t, "capture", False) for t in h.tasks.copy().values())
            or any(v.get("alert") or v.get("monitor", {}).get("alarm") for v in h.links.copy().values())
        ):
            raise PermissionError("Check stable output, point, channel, alarms and stopped acquisition")

    def adjust(self, msg, params, confirm, grant=None):
        """Review off the I/O thread. Only the current owner may consume a request."""
        from ..mcp.bridge import request

        if not self.adjust_lock.acquire(False):
            raise PermissionError("Adjustment already pending")
        try:
            h = self.hub
            p, m, root, device, _ = h.handles[self.key]
            link = h.links[self.key]
            base = Path(msg["base"]).resolve()
            if (
                not root
                or not base.is_relative_to(Path(root) / "Experiments")
                or not msg.get("lease")
                or msg["lease"] != link["lease"]
                or msg.get("serial") != p.serial
                or not hasattr(self, "expected_settings")
            ):
                raise PermissionError("Check device lease and experiment")

            def review():
                if grant:
                    scan.authorize(h, grant, self.key, "hv_adjust", params, self.detector_review)
                self.adjustment_ready(params)
                device.module.adjustment_plan(
                    p,
                    deepcopy(self.expected_settings),
                    h.links[self.key]["output"]["values"]["voltage_v"],
                    params["voltage_v"],
                    self.end - time.monotonic(),
                    self.params["stable_s"],
                )
                if (
                    h.profile(self.key) != (p, m, root)
                    or request(
                        "detector_review",
                        ipc_timeout=5,
                        key=self.key,
                        serial=p.serial,
                        lease=msg["lease"],
                        root=str(root),
                        operation="hv_adjust",
                        scan_token=grant["token"] if grant else None,
                        params=params,
                    )
                    != self.detector_review
                ):
                    raise PermissionError("Detector, limits or binding changed")

            review()
            plan = dict(
                action="hv_adjust",
                serial=p.serial,
                identity=link["identity"],
                approved_preset=self.expected_settings,
                live=h.links[self.key]["output"],
                proposed=params,
                detector_review=self.detector_review,
                policy=m.operations["hv_adjust"].policy.model_dump(),
            )
            if not grant and (not callable(confirm) or confirm(deepcopy(plan)) is not True):
                raise PermissionError("Operator approval required")
            review()
            if not h.gate.acquire(blocking=False):
                raise PermissionError("Acquisition backend busy")
            try:
                self.adjustment_ready(params)
                if not grant:
                    h.grant = None
                folder = unique(base, "hv_adjust")
                log = folder / "audit.jsonl"
                _log(log, "approved", **plan)
                job = dict(params=params, log=log, done=threading.Event(), grant=grant)
                self.pending = job
                deadline = time.monotonic() + self.ttl
                while not job["done"].wait(0.1):
                    if time.monotonic() > deadline:
                        self.trip("adjust_timeout")
                        raise RuntimeError("Adjustment unconfirmed. Verify shutdown.")
                    if self.is_set() or h.tasks.get(self.key) is not self:
                        raise RuntimeError("Output interrupted. Check readback, never replay.")
                if "error" in job:
                    raise RuntimeError(job["error"])
                return dict(directory=str(folder), output=job["result"])
            finally:
                h.gate.release()
        finally:
            self.adjust_lock.release()

    def consume_adjustment(self, settings, live, apply):
        job = self.pending
        if job is None:
            return False
        self.pending = None
        try:
            params = job["params"]
            h = self.hub
            p, m, root, device, _ = h.handles[self.key]
            if (
                settings != self.expected_settings
                or h.profile(self.key) != (p, m, root)
                or device.identity(p) != h.links[self.key]["identity"]
            ):
                raise PermissionError("Identity or settings changed")
            self.adjustment_ready(params)
            target = params["voltage_v"]
            _log(job["log"], "before", settings=live)
            grant = job["grant"]
            if grant:
                scan.authorize(h, grant, self.key, "hv_adjust", params, self.detector_review)
            result, readback = apply(target)
            if grant:
                scan.used(grant, "hv_adjust", params, self.id)
            _log(job["log"], "readback", settings=readback)
            self.check_deadline(time.monotonic())
            if self.is_set():
                raise InterruptedError("Output ended during adjustment")
            self.expected_settings = result
            self.step += 1
            self.target = target
            self.stable_since = None
            self.recheck = 0
            self.watch.reset()
            self.warning = None
            link = h.links[self.key]
            row = dict(
                id=self.id,
                channel=params["channel"],
                phase="settling",
                step=self.step,
                target_v=target,
                at=now(),
                detector=link["output"]["detector"],
                remaining_s=max(0, self.end - time.monotonic()),
                stable_s=0,
            )
            h.links[self.key] = dict(link, output=row)
            h.monitor.event(self.key, "output_settling", output=row)
            h.note(f"{self.key} · CH{params['channel']} → {target} V")
            _log(job["log"], "complete", output=row)
            job["result"] = row
            return True
        except Exception as exc:
            self.trip("adjustment_failed")
            job["error"] = str(exc)
            _log(job["log"], "failed", error=str(exc))
            raise
        finally:
            job["done"].set()

    def arm(self):
        if self.is_set() or self.end is not None:
            raise InterruptedError("Output cancelled or already armed")
        self.hub.latch.check()
        if getattr(self, "scan_grant", None):
            scan.validate(self.hub, self.scan_grant)
        self.last = time.monotonic()
        self.end = self.last + self.params["seconds"]
        if getattr(self, "scan_grant", None):
            self.end = min(self.end, self.scan_grant["deadline"])

    def release(self, reason):
        if not self.reason:
            self.reason = reason
        self.set()
        if self.end is not None:
            link = self.hub.links[self.key]
            out = link.get("output") or {}
            if out.get("id") == self.id:
                self.hub.links[self.key] = dict(
                    link, output=dict(out, phase="stopping", reason=self.reason)
                )
            self.hub.interrupt_capture()

    def trip(self, reason, **fields):
        if self.triggered:
            return
        self.triggered = True
        self.release("fault")
        self.hub.alert(
            self.key, reason, output_id=self.id, **dict({"channel": self.params.get("channel")}, **fields)
        )

    def check_deadline(self, t):
        if self.hub.latch.active or (
            getattr(self, "scan_grant", None) and self.hub.grant is not self.scan_grant
        ):
            if not self.reason:
                self.release("emergency" if self.hub.latch.active else "revoked")
            return
        if self.end is None or self.is_set():
            return
        if t - self.last > self.ttl:
            self.trip("stale_output")
        elif t >= self.end:
            self.release("expired")

    def sample(self, settings, stable, **values):
        """Called after a fresh, validated read by the plugin. Never energizes hardware."""
        t = time.monotonic()
        if (
            self.end is None
            or type(stable) is not bool
            or not values
            or any(type(v) not in (float, int) or not math.isfinite(v) for v in values.values())
        ):
            raise ValueError("Invalid monitored output sample")
        self.check_deadline(t)
        if self.is_set():
            return
        review = getattr(self, "detector_review", None)
        if review and review["channels"]:
            limits = review["channels"][str(self.params["channel"])]
            if (
                abs(values["current_ua"]) >= limits["max_current_ua"]
                or abs(values["voltage_v"]) > limits["max_voltage_v"]
            ):
                self.trip("detector_limit", **values)
                raise RuntimeError("Detector limit reached")
        refresh = t >= self.recheck
        if refresh:
            p, m, folder, dev, _ = self.hub.handles[self.key]
            if (
                self.hub.profile(self.key) != (p, m, folder)
                or dev.identity(p) != self.hub.links[self.key]["identity"]
            ):
                raise PermissionError("Profile, limits or hardware identity changed")
            if getattr(dev.module, "check_limits", None):
                full = dev.settings(p, self.hub.links[self.key]["identity"])
                fault = dev.module.check_limits(p, full)
                if fault:
                    self.trip(fault.pop("reason"), **fault)
                    raise RuntimeError("Channel limit")
                settings = full
            self.recheck = t + m.monitor.interval_s
        self.check_deadline(time.monotonic())
        if self.is_set():
            return
        self.last = t
        if not stable:
            self.stable_since = None
        elif self.stable_since is None:
            self.stable_since = t
        elapsed = t - self.stable_since if stable else 0
        phase = "stable" if stable and elapsed >= self.params["stable_s"] else "settling"
        hub, key = self.hub, self.key
        prev = hub.links[key].get("output") or {}
        if prev.get("phase") == "stable" and not stable:
            raise RuntimeError("Output lost stability")
        warning = self.watch.update(t, values.get("current_ua"), phase == "stable")
        at = now()
        if warning:
            self.warning = dict(at=at, **warning)
        row = dict(
            id=self.id,
            phase=phase,
            at=at,
            channel=self.params.get("channel"),
            stable_s=elapsed,
            remaining_s=max(0, self.end - t),
            values=values,
            baseline_ua=self.watch.baseline,
            watch="disabled"
            if self.watch.delta is None
            else "learning"
            if self.watch.baseline is None
            else "deviation"
            if self.watch.warned
            else "tracking",
            last_warning=self.warning,
        )
        if self.target is not None:
            row.update(step=self.step, target_v=self.target)
        if review and review["channels"]:
            row["detector"] = limits["id"]
        hub.links[key] = dict(hub.links[key], state="ready", output=row)
        # Keep other channels and their original timestamp until the next full read.
        if refresh:
            hub.monitor.observe(key, settings, at, "output")
        if self.is_set():
            self.release(self.reason)
            return
        if not hub.links[key]["monitor"]["enabled"] or hub.links[key]["monitor"].get("alarm"):
            raise RuntimeError("Output monitoring unavailable or alarm active")
        if warning:
            hub.note(
                f"{key} · Check current / 电流变化待核对 · CH {row['channel']} · {values['current_ua']} µA"
            )
            hub.monitor.event(key, "current_warning", severity="warning", output=row)
        if phase != prev.get("phase"):
            hub.monitor.event(key, "output_" + phase, output=row)
            hub.note(key + " · " + phase)
        if not self.started.is_set():
            self.reply = dict(device=key, output=row)
            self.started.set()
