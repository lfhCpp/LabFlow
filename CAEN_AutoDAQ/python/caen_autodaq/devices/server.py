"""Single per-user owner of SDK, VISA, text TCP and serial connections."""

import fcntl
import json
import os
import re
import socket
import socketserver
import struct
import threading
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from labflow import assisted, tek
from labflow.devices import DeviceProfile, catalog
from labflow.instruments import REQUESTS
from labflow.topology import MONITORS

from ..storage import asjson, now
from . import n14xx, plugins, scan
from .client import endpoint
from .emergency import Latch
from .monitoring import Monitoring
from .outputs import Output
from .transports import transport


def capture_preview(action, result, identity):
    """Publish compact metadata and the first window of an already verified archive."""
    values = {
        k: result[k] for k in ("points", "events", "rows", "channels", "channel", "dt_s") if k in result
    }
    snapshot = dict(at=now(), identity=identity, capture=values)
    if action in ("capture", "capture_frame") and result.get("trace") == "volts":
        try:
            import numpy as np
            from labflow.inputs import waveform_window

            row = max(0, result.get("rows", 1) - 1) if action == "capture" else 0
            window = waveform_window(result["path"], row, "volts", count=8192)
            if window["unit"] != "V" or window["serial"] != identity["serial"]:
                return snapshot
            samples = np.asarray(window["values"])
            if len(samples) > 1 and np.isfinite(samples).all():
                values["channel"] = window["event"]["channel_id"]
                values["points"] = window["total_points"]
                snapshot["envelope"] = [
                    [float(chunk.min()), float(chunk.max())]
                    for chunk in np.array_split(samples, min(160, len(samples)))
                ]
        except Exception as exc:
            snapshot["preview_error"] = str(exc)[:160]
    return snapshot


class Hub:
    def __init__(self):
        self.board = plugins.Acquisition()
        self.links = {}
        self.handles = {}
        self.latch = Latch()
        self.grant = None
        self.gate = threading.Lock()
        self.tasks = {}
        self.quitting = False
        self.events = []
        self.boot = uuid4().hex
        self.prev = None
        self.frame = 0
        self.frame_guard = threading.Lock()
        self.monitor = Monitoring(self)
        self.event_lock = threading.Lock()

    def note(self, text):
        with self.event_lock:
            self.events = (self.events + [dict(time=now(), message=text)])[-20:]

    def snapshot(self):
        board = self.board.status()
        acquisitions = {}
        identity = board.get("board") or {}
        if (
            board.get("connected")
            and identity.get("serial") is not None
            and not board.get("needs_reconnect")
        ):
            data = {
                k: board[k] for k in ("stage", "events", "rows", "event_unit", "seconds") if k in board
            }
            if data.get("seconds", 0) > 0 and "events" in data:
                data["mean_rate"] = data["events"] / data["seconds"]
            kind = self.board.model.id
            data.setdefault("stage", "idle")
            acquisitions[kind] = {
                str(identity["serial"]): dict(
                    instrument=kind,
                    state="ready",
                    identity=identity,
                    last=dict(identity=identity, at=now(), acquisition=data),
                )
            }
        return dict(
            running=True,
            protocol=24,
            emergency=self.latch.status(self),
            scan=scan.progress(self),
            history_error=self.monitor.error,
            pid=os.getpid(),
            instance=self.boot,
            links=self.links.copy(),
            caen=board,
            acquisitions=acquisitions,
            busy=self.gate.locked(),
            task=next(iter(self.tasks.copy()), None),
            tasks=list(self.tasks.copy()),
            events=self.events,
        )

    def alert(self, key, reason, **fields):
        info = dict(at=now(), reason=reason, severity="critical", **fields)
        self.links[key] = dict(self.links[key], alert=info)
        self.note(f"ALARM · {key} · {reason} · check hardware / 核对现场")
        scan.revoke(self, "alarm")
        self.interrupt_capture()
        self.monitor.event(key, "protection", **info)

    def interrupt_capture(self):
        self.grant = None
        for task in self.tasks.copy().values():
            if getattr(task, "capture", False):
                task.set()
        board = self.board.device
        if board and board.state.get("active"):
            board.cancel.set()

    def check_capture(self):
        self.latch.check()
        from labflow.panels import current_observation

        outputs = set()
        for key, link in self.links.copy().items():
            if link.get("alert") or link.get("monitor", {}).get("alarm"):
                raise PermissionError("Review alarm on " + key)
            token = self.tasks.get(key)
            if getattr(token, "single_output", False):
                raise PermissionError("Wait for single output to finish: " + key)
            if isinstance(token, Output):
                outputs.add(token.id)
                if (
                    token.is_set()
                    or token.adjust_lock.locked()
                    or not current_observation(link)
                    or (link.get("output") or {}).get("phase") != "stable"
                ):
                    raise PermissionError("Wait for stable output: " + key)
        return outputs

    def profile(self, key):
        path, models, profiles, errors = catalog({key})
        if key not in profiles:
            raise ValueError("无此实物配置 " + key + " " + " ".join(errors)[:220])
        p = profiles[key]
        return p, models[p.instrument], str(path)

    def register(self, p, m, folder):
        if not m.actions:
            raise ValueError("仅登记，无控制驱动")
        key = p.id
        if key in self.handles:
            if self.links[key]["state"] == "unknown":
                raise RuntimeError("状态未知，请现场核对并断开重连")
            if self.handles[key][:3] != (p, m, folder):
                raise ValueError("连接配置已变化，请先断开")
            self.handles[key][3].check()
            return self.links[key]
        for other, entry in self.handles.items():
            old = entry[0]
            if old.connection.address == p.connection.address or (
                entry[1].role == m.role
                and (
                    (old.instrument == p.instrument and int(old.serial) == int(p.serial))
                    if m.role == "n14xx"
                    else old.serial == p.serial
                )
            ):
                raise RuntimeError("该地址或仪器已连接为 " + other)
        driver = m.role
        with ExitStack() as stack:
            dev = plugins.Session(stack, p, m, folder or plugins.installed(m.id)[0], self.board)
            info = dev.identity(p)
            if driver == "dt5740":
                stack.pop_all()
            self.handles[key] = (p, m, folder, dev, stack.pop_all())
            self.links[key] = dict(
                lease=uuid4().hex,
                id=key,
                instrument=p.instrument,
                emergency_stop=m.emergency_stop,
                fingerprint=assisted.digest(dict(profile=p.model_dump(), model=m.model_dump())),
                serial=p.serial,
                driver=driver,
                driver_sha256=dev.sha,
                driver_script=m.driver,
                identity=info,
                address=p.connection.address,
                root=folder,
                connected=True,
                verified_at=now(),
                state="ready",
            )
            if driver == "n14xx":
                link = self.links[key]
                link["verification"] = "hardware_verified" if n14xx.verified(link) else m.verification
        self.monitor.connect(key)
        self.note(key + " 已连接 · " + p.serial)
        return self.links[key]

    def detach(self, key):
        if key not in self.handles:
            raise ValueError("未连接")
        p, m, folder, dev, stack = self.handles[key]
        if m.role == "dt5740":
            self.board.close()
        else:
            stack.close()
        self.monitor.event(key, "disconnected")
        self.monitor.due.pop(self.links[key]["lease"], None)
        del self.handles[key]
        del self.links[key]
        self.note(key + " 已断开")
        return {"id": key, "connected": False}

    def caen(self, action, kw, confirm=None):
        if action == "disconnect":
            for k, link in self.links.copy().items():
                if link["driver"] == "dt5740":
                    self.detach(k)
            self.board.close()
            result = self.board.status()
        else:
            board = self.board.checked()
            if action == "start":
                expected = self.check_capture()
                # The backend must re-check after clearing its per-run cancel event.
                board.start_guard = self.latch

                def approve(plan):
                    return (
                        callable(confirm) and confirm(plan) is True and self.check_capture() == expected
                    )

                try:
                    result = self.board.module.command(board, action, kw, approve)
                finally:
                    board.start_guard = None
                try:
                    if self.check_capture() != expected:
                        raise RuntimeError("Output changed during acquisition start")
                except Exception:
                    board.stop()
                    raise
            else:
                result = self.board.module.command(board, action, kw, confirm)
        self.note("CAEN · " + action)
        return result

    def perform(self, key, action, params, base, confirm, output=None, grant=None):
        p, m, folder, dev, _ = self.handles[key]
        if folder and self.profile(key) != (p, m, folder):
            raise ValueError("配置变化，需断开并重连")
        if action not in m.actions:
            raise PermissionError("未声明该动作")
        if m.role == "dt5740" and action not in m.operations:
            if action == "status":
                return self.board.status()
            if action in ("configuration", "board"):
                return self.caen(action, {})
            raise PermissionError("请通过监督面板操作")
        if self.links[key]["state"] == "unknown":
            raise RuntimeError("状态未知，请检查设备，断开后重连")
        capture = action in ("capture", "capture_frame", "capture_events") or (
            action in m.operations
            and m.operations[action].policy
            and m.operations[action].policy.effect == "capture"
        )
        op = m.operations.get(action)
        single_output = not output and (
            action == "burst" or bool(op and op.policy and op.policy.effect == "output")
        )
        if capture:
            self.check_capture()
        if single_output and self.board.state.get("active"):
            raise PermissionError("Stop acquisition before single output")
        from labflow import detectors

        def review_bias():
            from ..mcp.bridge import request

            return request(
                "detector_review",
                ipc_timeout=5,
                key=key,
                serial=p.serial,
                lease=self.links[key]["lease"],
                root=str(folder),
                operation=action,
                params=params,
                scan_token=grant["token"] if grant else None,
            )

        bias = review_bias() if detectors.guarded(m.role, action) else None
        effective = detectors.restrict(p, bias["channels"]) if bias else p
        self.links[key] = dict(self.links[key], state="busy", operation=action)
        try:
            info = dev.identity(p)
            if info != self.links[key]["identity"]:
                raise OSError("Device identity changed, reconnect")
            if action == "identify":
                result = info
            elif action in m.queries:
                if params:
                    raise ValueError("Unexpected query parameters")
                result = dict(value=dev.module.query(dev.dev, m.queries[action]), measured_at=now())
            elif action == "monitor":
                if params:
                    raise ValueError("Unexpected monitor parameters")
                result = dev.observe(p, info, self.links[key])
            else:
                if info != self.links[key]["identity"] or (
                    m.role != "mhv4" and (not p.firmware or p.firmware != info["firmware"])
                ):
                    raise PermissionError("Pin exact instrument firmware before active operations")
                if (
                    m.role == "n14xx"
                    and action in m.operations
                    and action != "hv_off"
                    and not n14xx.verified(self.links[key])
                ):
                    raise PermissionError(
                        "Verify identity and four-channel monitoring at the panel first"
                    )
                if m.role in ("scope", "generator") and not re.search(r"FV:\s*v?\d", p.firmware, re.I):
                    raise PermissionError("Pin Tek firmware")
                if action in m.operations or action in REQUESTS:
                    if not folder or not Path(base).resolve().is_relative_to(
                        Path(folder) / "Experiments"
                    ):
                        raise PermissionError("Use a saved device and the current experiment directory")
                if action in m.operations:
                    if not grant and not scan.live(self):
                        self.grant = None
                    spec = m.operations[action].check(params)
                elif action in REQUESTS:
                    spec = REQUESTS[action].model_validate(params)
                else:
                    spec = params
                self.links[key] = dict(self.links[key], observation=None, panel_capture=None, last={})
                token = output or threading.Event()
                if output:
                    if (
                        self.links[key].get("alert")
                        or self.board.state.get("active")
                        or any(getattr(t, "capture", False) for t in self.tasks.copy().values())
                    ):
                        raise PermissionError(
                            "Resolve alarms and stop acquisition before enabling output"
                        )
                    if not self.links[key]["monitor"]["enabled"]:
                        raise PermissionError("Enable monitoring before maintained output")
                    output.ttl = m.monitor.ttl_s
                token.detector_review = bias
                token.single_output = single_output
                self.tasks[key] = token
                if single_output and any(
                    getattr(t, "capture", False) for t in self.tasks.copy().values()
                ):
                    raise PermissionError("Stop capture before single output")
                if capture:
                    token.capture = True
                    self.check_capture()

                def approve(plan):
                    if grant:
                        scan.authorize(self, grant, key, action, params, bias)
                        if (
                            action == "hv_enable"
                            and plan.get("before") != grant["bias"]["enable_settings"]
                        ):
                            raise PermissionError("HV settings changed after approval")
                        if plan.get("proposed") != params or plan.get("detector_review") != bias:
                            raise PermissionError("Action differs from scan proposal")
                    elif not callable(confirm) or confirm(plan) is not True:
                        return False
                    if bias and review_bias() != bias:
                        raise PermissionError("Detector wiring changed during review")
                    if capture:
                        self.check_capture()
                    if (output or single_output) and (
                        self.board.state.get("active")
                        or any(v.get("alert") for v in self.links.copy().values())
                    ):
                        raise PermissionError("Acquisition active or alarm during review")
                    if folder and self.profile(key) != (p, m, folder):
                        raise PermissionError("Device profile or limits changed during review")
                    if grant:
                        scan.authorize(self, grant, key, action, params, bias)
                        if output:
                            output.scan_grant = grant
                        scan.used(grant, action, params, output.id if output else None)
                    if action != "hv_off":
                        self.latch.check()
                    return True

                result = dev.run(effective, info, action, spec, base, approve, token)
                if output:
                    off = dict(id=output.id, phase="off", at=now(), reason=output.reason or "completed")
                    self.links[key] = dict(self.links[key], output=off, observation=None)
                    self.monitor.event(key, "output_off", output=off)
                    self.note(key + " · OFF verified / 已回读关断")
            if m.role == "n14xx":
                result = dict(
                    result,
                    **{
                        ("model_verification" if action in m.operations else "verification"): self.links[
                            key
                        ]["verification"]
                    },
                )
            self.links[key] = dict(
                self.links[key],
                state="ready",
                identity=info,
                verified_at=now(),
                last=result,
                panel_capture=capture_preview(action, result, info)
                if action in ("capture", "capture_frame", "capture_events") and action not in m.queries
                else self.links[key].get("panel_capture"),
            )
            if action == "monitor" and m.monitor and m.monitor.source == "settings":
                self.monitor.observe(key, result["settings"], result["at"], "manual")
            elif action not in ("identify", "monitor") and action not in m.queries:
                self.monitor.event(key, "task_finished", action=action)
            self.note(key + " · " + action + " 完成")
            return result
        except Exception as e:
            if output and output.end is not None:
                output.trip(type(e).__name__)
                self.monitor.event(
                    key, "output_failed", output_id=output.id, off_verified=output.off_verified
                )
                self.links[key] = dict(
                    self.links[key],
                    output=dict(
                        id=output.id,
                        phase="off" if output.off_verified else "unknown",
                        at=now(),
                        reason="fault",
                    ),
                    observation=None,
                )
            self.links[key] = dict(self.links[key], state="unknown", error=str(e)[:300])
            self.monitor.event(key, "task_failed", action=action, reason=type(e).__name__)
            self.note(key + " · 操作未完成，请核对现场")
            raise
        finally:
            if grant and output and self.grant is grant:
                scan.revoke(self, "output ended")
            self.tasks.pop(key, None)

    def dispatch(self, msg, confirm, output=None):
        op = msg.pop("op")
        if op == "emergency_stop":
            return self.latch.stop(self)
        if op == "local_review":
            if msg:
                raise PermissionError("Only the local operator dialog may authorize reset")
            return self.latch.request_local_review(self)
        if op == "supervisor_alive":
            import time

            g = scan.live(self)
            if (
                not g
                or msg.get("token") != g["token"]
                or time.monotonic() >= min(g["heartbeat"], g["deadline"], g["idle_deadline"])
            ):
                raise PermissionError("Scan supervision expired")
            g["heartbeat"] = time.monotonic() + 10
            return scan.progress(self)
        if op == "status":
            return self.snapshot()
        if op == "live":
            from .observe import summarize

            state = self.board.status()
            if not state.get("active"):
                return dict(available=False, reason="采集未运行")
            data = self.board.preview
            result = summarize(data, **msg)
            latest = self.board.status()
            if not latest.get("active") or latest.get("path") != state.get("path"):
                raise RuntimeError("采集已切换或结束")
            return dict(
                **result,
                path=state.get("path"),
                events=state.get("events"),
                observed_at=now(),
                window_rows=len(data),
            )
        if op == "revoke":
            if self.grant and msg.get("token") == self.grant["token"]:
                scan.revoke(self, "revoked")
                self.note("已撤销批量采集授权")
            return dict(revoked=True)
        if op == "preview":
            state = self.board.status()
            path = state.get("path")
            if not state.get("active") or msg.get("path", path) != path:
                raise RuntimeError("采集已停止或切换")
            with self.frame_guard:
                data = self.board.preview
                if data is not self.prev:
                    self.prev = data
                    self.frame += 1
                seq = self.frame
            reply = dict(sequence=seq, path=path)
            if msg.get("sequence") != seq:
                records = data[-64:]
                while records and len(asjson(records)) > 6000000:
                    records = records[len(records) // 2 + 1 :]
                reply["records"] = records
            latest = self.board.status()
            if not latest.get("active") or latest.get("path") != path:
                raise RuntimeError("采集已停止或切换")
            return reply
        if op == "caen" and msg.get("action") == "stop":
            self.note("CAEN · 请求停止")
            return self.board.stop()
        key = msg.get("key")
        if op in ("cancel", "release_output"):
            token = self.tasks.get(key)
            if op == "release_output":
                if not isinstance(token, Output) or token.id != msg.get("output_id"):
                    raise ValueError("Output no longer active or ID changed")
                token.release("requested")
                return dict(release_requested=True, output_id=token.id)
            if not token:
                raise ValueError("无此任务")
            if isinstance(token, Output):
                token.release("cancelled")
            else:
                token.set()
            return {"cancel_requested": True}
        action = msg.get("action")
        guarded = (
            op in ("grant", "budget_start", "budget_configure", "screenshot")
            or (op == "caen" and action in ("threshold", "start"))
            or (op == "call" and action not in ("hv_off", "identify", "monitor", "hv_settings"))
        )
        epoch = self.latch.epoch
        grant = None
        if guarded:
            self.latch.check(epoch)
            original = confirm

            def confirm(plan):
                self.latch.check(epoch)
                ok = callable(original) and original(plan) is True
                self.latch.check(epoch)
                return ok

            if msg.get("scan_token") is not None:
                grant = scan.live(self)
                if (
                    not grant
                    or grant["token"] != msg["scan_token"]
                    or op != "call"
                    or key != grant["bias"]["key"]
                    or action not in ("hv_enable", "hv_adjust", "hv_voltage")
                ):
                    raise PermissionError("Invalid scan grant")
            elif scan.live(self) and op not in ("budget_start", "budget_configure"):
                raise PermissionError("Revoke scan before unrelated actions")
        handle = self.handles.get(key)
        independent = (
            op in ("call", "readback", "screenshot", "accept_n14xx")
            and handle
            and handle[1].role != "dt5740"
        )
        if op in ("call", "readback", "screenshot", "accept_n14xx") and not handle:
            raise ValueError("Device not connected")
        if op == "call" and handle:
            if (
                guarded
                and handle[1].adapter == "plugin"
                and not handle[1].emergency_stop
                and action not in handle[1].queries
            ):
                raise PermissionError("Review emergency_stop capability before using this plugin")
            if grant:
                if not Path(msg["base"]).resolve().is_relative_to(Path(grant["folder"]) / "Raw"):
                    raise PermissionError("Scan belongs to a different experiment")
                scan.authorize(self, grant, key, action, msg["params"], grant["bias"]["review"])
            spec = handle[1].operations.get(msg["action"])
            if msg["action"] == "hv_adjust":
                token = self.tasks.get(key)
                if not (
                    independent
                    and spec
                    and spec.policy
                    and spec.policy.lifecycle == "adjust"
                    and isinstance(token, Output)
                    and not output
                ):
                    raise PermissionError("Requires a stable supervised bias session")
                return token.adjust(msg, spec.check(msg.get("params", {})), confirm, grant)
            maintained = bool(spec and spec.policy and spec.policy.lifecycle == "maintained")
            if maintained and not output:
                if not independent or not msg.get("lease"):
                    raise PermissionError("A leased device is required")
                return Output(self, key, msg.get("params", {})).start(dict(msg, op=op), confirm)
            if bool(output) != maintained:
                raise PermissionError("Changed lifecycle")
        # Only registry changes and the shared acquisition backend require the global gate.
        if not independent and not self.gate.acquire(blocking=False):
            raise RuntimeError("Device registry or DAQ busy")
        slot = None
        try:
            if key and (handle or key in self.handles):
                if isinstance(self.tasks.get(key), Output):
                    raise RuntimeError("Output active. Use release_output.")
                candidate = self.monitor.lock(key)
                if not candidate.acquire(timeout=3):
                    raise RuntimeError("Instrument busy")
                slot = candidate
                if handle is not self.handles.get(key):
                    raise RuntimeError("Device lease changed")
            if guarded:
                self.latch.check(epoch)
            if self.quitting:
                raise RuntimeError("服务正在退出")
            if op == "budget_start" or (op == "caen" and msg.get("action") == "start"):
                self.check_capture()
            if op in ("grant", "budget_start", "budget_configure"):
                from . import permit

                if op == "grant":
                    return permit.issue(self, msg, confirm)
                try:
                    msg["operation"] = "configure" if op == "budget_configure" else "start"
                    return permit.perform(self, msg)
                except Exception:
                    scan.revoke(self, "capture rejected")
                    raise
            if op == "accept_n14xx":
                key = msg["key"]
                if self.profile(key) != self.handles[key][:3]:
                    raise PermissionError("Profile changed")
                link = self.links[key]
                self.handles[key][3].check()
                n14xx.accept(link, msg)
                self.links[key] = dict(
                    link,
                    verification="hardware_verified",
                    last=dict(link["last"], verification="hardware_verified"),
                )
                self.note(key + " · N14xx 实机验收已记录")
                return dict(verification="hardware_verified")
            if op in ("readback", "screenshot"):
                from . import observe

                key = msg["key"]
                model = self.handles[key][1]
                if model.monitor and model.monitor.source == "unsupported":
                    raise ValueError("Readback unsupported")
                try:
                    result = (
                        observe.observe(self, msg)
                        if op == "readback"
                        else observe.screenshot(self, msg, confirm)
                    )
                    self.links[key] = dict(self.links[key], last=result, verified_at=now())
                    spec = self.handles[key][1].monitor
                    if op == "readback" and spec and spec.source == "settings":
                        self.monitor.observe(key, result["settings"], result["at"], "manual")
                    self.note(key + " · " + op)
                    return result
                except Exception as exc:
                    self.monitor.event(key, "read_failed", reason=type(exc).__name__)
                    self.note(key + " · " + str(exc)[:130])
                    if (
                        key in self.links
                        and not isinstance(exc, (ValueError, PermissionError))
                        and self.links[key]["driver"] != "dt5740"
                    ):
                        self.links[key] = dict(self.links[key], state="unknown")
                    raise
            if op == "shutdown":
                if self.links or self.board.state["connected"]:
                    raise RuntimeError("请先停止任务并断开仪器")
                self.quitting = True
                return dict(stopping=True)
            if op == "identify_endpoint":
                from types import SimpleNamespace

                from labflow.devices import Connection

                cfg = Connection.model_validate(msg["connection"])
                if any(h[0].connection.address == cfg.address for h in self.handles.values()):
                    raise ValueError("地址已连接，请查看设备状态")
                if cfg.type in ("serial", "tcp_socket"):
                    from labflow.workspace import root

                    if root() and root().is_dir():
                        _, models, profiles, _ = catalog()
                        if any(
                            models[p.instrument].role in MONITORS and p.connection.address == cfg.address
                            for p in profiles.values()
                        ):
                            raise ValueError("Use saved NIM profile, not SCPI")
                self.note("只读识别 · " + cfg.address)
                with ExitStack() as stack:
                    if cfg.type == "dig2":
                        return plugins.discovery("caen_dig2").probe_address(cfg)
                    if cfg.type == "caen_usb":
                        if self.board.state["connected"]:
                            raise ValueError("请先断开已有采集卡")
                        result = self.caen("connect", dict(usb=int(cfg.address)))
                        stack.callback(self.board.close)
                        return result["board"]
                    dev = transport(stack, SimpleNamespace(connection=cfg), "scpi")
                    reply = dev.query("*IDN?").strip()
                    if not reply.isprintable() or len(reply) > 512 or reply.count(",") < 3:
                        raise ValueError("身份回复不完整，请核对协议、端口和结束符")
                    manufacturer, model, serial, firmware = [part.strip() for part in reply.split(",", 3)]
                    return dict(manufacturer=manufacturer, model=model, serial=serial, firmware=firmware)
            if op == "enumerate":
                if self.board.state["connected"]:
                    raise RuntimeError("已连接，请先断开再枚举")
                return plugins.resolve("dt5740").enumerate_usb(msg["indices"])
            if op == "caen":
                return self.caen(msg.pop("action"), msg, confirm)
            key = msg["key"]
            if op == "connect":
                p, m, folder = self.profile(key)
                if msg.get("profile") != p.model_dump() or msg.get("model") != m.model_dump():
                    raise RuntimeError("设备或型号已变化，请刷新后重试")
                return self.register(p, m, folder)
            if op == "disconnect":
                if key == "@caen":
                    return self.caen("disconnect", {})
                return self.detach(key)
            if op == "legacy":
                driver = msg["driver"]
                if driver not in ("scope", "generator") or plugins.installed(driver)[1].role != driver:
                    raise ValueError("Unexpected legacy interface")
                cfg = tek._config(driver, msg.get("active", True))
                if key != "legacy_" + driver or msg["serial"] != cfg["serial"]:
                    raise PermissionError("配置不匹配")
                p = DeviceProfile(
                    id=key,
                    name=driver,
                    instrument=driver,
                    serial=cfg["serial"],
                    firmware=cfg["firmware"],
                    connection=dict(
                        type="visa_usb" if cfg["visa"].startswith("USB") else "visa_tcpip",
                        address=cfg["visa"],
                    ),
                )
                return self.register(p, plugins.installed(driver)[1], "")
            if op == "call":
                if key not in self.links:
                    raise ValueError("请先连接")
                if msg.get("serial") != self.links[key]["serial"] or (
                    msg.get("lease") and msg["lease"] != self.links[key]["lease"]
                ):
                    raise ValueError("绑定已失效")
                return self.perform(
                    key,
                    msg["action"],
                    msg.get("params", {}),
                    msg.get("base", "data"),
                    confirm,
                    output,
                    grant,
                )
            raise ValueError("unknown operation")
        finally:
            if slot:
                slot.release()
            if not independent:
                self.gate.release()


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        if (
            struct.unpack("3i", self.connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            != os.getuid()
        ):
            return
        self.connection.settimeout(95)

        def send(msg):
            self.wfile.write((asjson(msg) + "\n").encode())

        def approve(plan):
            send(dict(approve=plan))
            return self.rfile.readline(16) == b"yes\n"

        try:
            msg = json.loads(self.rfile.readline(8 * 1024 * 1024))
            result = self.server.hub.dispatch(msg, approve)
            send(dict(result=result))
        except Exception as e:
            try:
                send(dict(error=str(e)[:600]))
            except OSError:
                pass
        finally:
            if self.server.hub.quitting:
                self.server.shutdown()


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = False


def serve():
    path = Path(endpoint())
    with Path(str(path) + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path.unlink(missing_ok=True)
        with Server(str(path), Handler) as server:
            path.chmod(0o600)
            server.hub = Hub()
            server.hub.monitor.worker.start()
            try:
                server.serve_forever(0.12)
            finally:
                server.hub.monitor.stop.set()
                server.hub.monitor.worker.join()
                path.unlink(missing_ok=True)


if __name__ == "__main__":
    serve()
