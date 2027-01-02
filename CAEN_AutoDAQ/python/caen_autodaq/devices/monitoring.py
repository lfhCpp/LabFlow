"""Device-service owned observation. Neither the GUI nor an agent schedules reads."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from labflow.operation_guard import pending
from labflow.telemetry import append
from labflow.workspace import now, root


def select_values(spec, values):
    if not isinstance(values, dict):
        raise ValueError("Expected a settings object")

    def select(data, keys):
        return {k: data[k] for k in keys if k in data and data[k] is not None}

    out = select(values, spec.fields)
    if spec.channel_fields:
        rows = []
        seen = set()
        for row in values.get("channels", []):
            channel = row["channel"]
            if type(channel) is not int or not 0 <= channel <= 4095 or channel in seen:
                raise ValueError("Invalid channel")
            seen.add(channel)
            fields = select(row, spec.channel_fields)
            if fields:
                rows.append(dict(channel=channel, **fields))
        if rows:
            out["channels"] = sorted(rows, key=lambda r: r["channel"])
    raw = json.dumps(out, allow_nan=False, ensure_ascii=False)
    if len(raw.encode()) > 32768:
        raise ValueError("Oversized observation")
    return json.loads(raw)


class Monitoring:
    def __init__(self, hub):
        self.hub = hub
        self.stop = threading.Event()
        self.locks = {}
        self.due = {}
        self.error = None
        self.previous = {}
        self.last_board = None
        self.worker = threading.Thread(target=self.loop, name="device-monitor", daemon=True)

    def lock(self, key):
        return self.locks.setdefault(key, threading.Lock())

    def record(self, folder, kind, key, **fields):
        if not folder:
            return
        try:
            append(folder, kind, key, **fields)
            if self.error:
                self.error = None
                self.hub.note("Monitoring history resumed · check gaps")
        except Exception as exc:
            if not self.error:
                self.hub.note("Monitoring history unavailable")
            self.error = type(exc).__name__

    def event(self, key, kind, **fields):
        link = self.hub.links.get(key)
        if link:
            self.record(
                link["root"], kind, key, instrument=link["instrument"], serial=link["serial"], **fields
            )

    def connect(self, key):
        p, m, folder, *_ = self.hub.handles[key]
        spec = m.monitor
        source = spec.source if spec else "undeclared"
        enabled = bool(
            spec and spec.interval_s and folder and (p.auto_monitor or source == "acquisition")
        )
        link = self.hub.links[key]
        link["monitor"] = dict(
            source=source,
            enabled=enabled,
            interval_s=spec.interval_s if spec else None,
            ttl_s=spec.ttl_s if spec else None,
        )
        self.event(
            key,
            "connected",
            monitor=link["monitor"],
            driver_sha256=link["driver_sha256"],
            firmware=link["identity"].get("firmware"),
            meaning=spec.meaning if spec else {},
        )
        self.previous.pop(key, None)

    def observe(self, key, settings, at, origin):
        link = self.hub.links[key]
        spec = self.hub.handles[key][1].monitor
        values = select_values(spec, settings)
        if not values:
            self.hub.links[key] = dict(
                link, observation=None, monitor=dict(link["monitor"], enabled=False, reason="unsupported")
            )
            self.previous.pop(key, None)
            self.event(key, "unavailable")
            self.hub.note(key + " · No declared readback")
            return
        flag = spec.alarm_nonzero
        alarm = None
        if flag:
            raw = str(values.get(flag, ""))
            if not raw.isdecimal():
                raise ValueError("Invalid alarm register")
            alarm = int(raw) != 0
        before = link.get("monitor", {}).get("alarm")
        observation = dict(identity=link["identity"], at=at, settings=values, origin=origin)
        self.hub.links[key] = dict(
            link, observation=observation, monitor=dict(link["monitor"], alarm=alarm)
        )
        if alarm != before and (alarm or before):
            self.hub.note(key + (" · ALARM" if alarm else " · Alarm register zero"))
            self.event(key, "alarm" if alarm else "alarm_cleared", register=values[flag])
        if alarm and not before:
            self.hub.alert(key, "instrument_alarm", register=values[flag])
        if origin != "output":
            hook = getattr(self.hub.handles[key][3].module, "check_limits", None)
            if hook and not link.get("alert"):
                warning = hook(self.hub.handles[key][0], values)
                if warning:
                    self.hub.alert(key, **warning)
        self.change(key, values, at, origin, spec)

    def change(self, key, values, at, origin, spec):
        before, t = self.previous.get(key, (None, 0))
        if before != values or time.monotonic() - t >= 60:
            kind = "sample" if before is None else "changed" if before != values else "heartbeat"
            self.event(
                key,
                kind,
                values=values,
                units=spec.units,
                meaning=spec.meaning,
                observed_at=at,
                origin=origin,
            )
            self.previous[key] = values, time.monotonic()

    def poll(self, key, lease):
        hub = self.hub
        with self.lock(key):
            link = hub.links.get(key)
            if (
                not link
                or link["lease"] != lease
                or link["state"] != "ready"
                or not link["monitor"]["enabled"]
                or self.stop.is_set()
            ):
                return
            p, m, folder, dev, _ = hub.handles[key]
            try:
                if hub.profile(key) != (p, m, folder):
                    raise PermissionError("Profile changed")
                if any(v["serial"] == p.serial for v in pending()):
                    raise PermissionError("Unconfirmed device operation")
                identity = dev.identity(p)
                if identity != link["identity"]:
                    raise PermissionError("Device changed")
                if m.monitor.source == "telemetry":
                    values = dev.module.telemetry(dev.dev, p, identity)
                else:
                    values = dev.settings(p, identity)
                self.observe(key, values, now(), "automatic")
            except Exception as exc:
                # A timeout may leave a delayed reply in the transport. Never retry or reconnect.
                reason = type(exc).__name__
                hub.links[key] = dict(
                    link,
                    state="unknown",
                    error=reason,
                    observation=None,
                    monitor=dict(link["monitor"], enabled=False, reason=reason),
                )
                if p.bias_limits:
                    hub.alert(key, "monitor_failed", error=reason)
                self.event(key, "monitor_failed", reason=reason)
                hub.note(key + " · Monitor failed · " + reason)
            finally:
                self.due[lease] = time.monotonic() + m.monitor.interval_s

    def acquisition(self):
        hub = self.hub
        board = hub.board.status()
        if not board.get("connected") or board.get("needs_reconnect"):
            self.last_board = None
            self.previous.pop("@board", None)
            return
        model = hub.board.model
        spec = model.monitor
        if not spec or spec.source != "acquisition":
            return
        folder = Path(hub.board.folder)
        if folder != root():
            return
        key = next((k for k, v in hub.links.copy().items() if v["driver"] == "dt5740"), "@caen")
        stage = board.get("stage", "idle")
        marker = (board.get("path"), stage, str(board["board"]["serial"]))
        if self.last_board != marker:
            self.last_board = marker
            self.record(
                folder,
                "acquisition_finished" if stage in ("stopped", "failed") else "acquisition_stage",
                key,
                stage=stage,
                serial=marker[2],
                instrument=model.id,
            )
            if stage in ("stopped", "failed"):
                hub.note(key + " · " + stage)
        elif time.monotonic() < self.due.get("@board", 0):
            return
        self.due["@board"] = time.monotonic() + spec.interval_s
        data = dict(board, stage=stage)
        if data.get("seconds", 0) > 0 and "events" in data:
            data["mean_rate"] = data["events"] / data["seconds"]
        values = select_values(spec, data)
        before, t = self.previous.get("@board", (None, 0))
        if before != values or time.monotonic() - t >= 60:
            self.record(
                folder,
                "heartbeat" if before == values else "changed" if before else "sample",
                key,
                serial=marker[2],
                instrument=model.id,
                values=values,
                units=spec.units,
                origin="acquisition",
                meaning=spec.meaning,
            )
            self.previous["@board"] = values, time.monotonic()

    def loop(self):
        tasks = {}
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="readback") as pool:
            while not self.stop.wait(0.25):
                try:
                    from . import scan
                    from .outputs import Output

                    scan.watch(self.hub)
                    if self.hub.latch.active:
                        self.hub.interrupt_capture()
                        for key, job in self.hub.tasks.copy().items():
                            if self.hub.links.get(key, {}).get("operation") != "hv_off":
                                job.set()

                    for token in self.hub.tasks.copy().values():
                        if isinstance(token, Output):
                            token.check_deadline(time.monotonic())
                    self.acquisition()
                    for lease, future in list(tasks.items()):
                        if future.done():
                            del tasks[lease]
                            future.result()
                    for k, v in self.hub.links.copy().items():
                        info = v.get("monitor", {})
                        if (
                            k in self.hub.tasks
                            or not info.get("enabled")
                            or info["source"] == "acquisition"
                            or v["state"] != "ready"
                        ):
                            continue
                        lease = v["lease"]
                        if (
                            not self.lock(k).locked()
                            and lease not in tasks
                            and time.monotonic() >= self.due.get(lease, 0)
                        ):
                            tasks[lease] = pool.submit(self.poll, k, lease)
                except Exception as exc:
                    if not self.error:
                        self.hub.note("Monitoring scheduler error")
                    self.error = type(exc).__name__
                    self.stop.wait(2)
