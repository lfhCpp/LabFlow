"""One supervised output owns its instrument until verified release. No task queue."""

import math
import statistics
import threading
import time
from uuid import uuid4

from labflow.workspace import now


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

    def arm(self):
        if self.is_set() or self.end is not None:
            raise InterruptedError("Output cancelled or already armed")
        self.last = time.monotonic()
        self.end = self.last + self.params["seconds"]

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
