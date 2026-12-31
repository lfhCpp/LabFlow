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

from ..experiments import Session
from ..storage import asjson, now
from . import n14xx, plugins
from .client import endpoint
from .monitors import readback
from .transports import identity, transport


class Hub:
    def __init__(self):
        self.board = Session()
        self.links = {}
        self.handles = {}
        self.grant = None
        self.gate = threading.Lock()
        self.task = None
        self.quitting = False
        self.events = []
        self.boot = uuid4().hex
        self.prev = None
        self.frame = 0
        self.frame_guard = threading.Lock()

    def note(self, text):
        self.events = (self.events + [dict(time=now(), message=text)])[-20:]

    def snapshot(self):
        return dict(
            running=True,
            protocol=15,
            pid=os.getpid(),
            instance=self.boot,
            links=self.links.copy(),
            caen=self.board.status(),
            busy=self.gate.locked(),
            task=self.task[0] if self.task else None,
            events=self.events,
        )

    def profile(self, key):
        path, models, profiles, errors = catalog()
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
            return self.links[key]
        for other, entry in self.handles.items():
            old = entry[0]
            if old.connection.address == p.connection.address or (
                entry[1].adapter == m.adapter
                and (
                    (old.instrument == p.instrument and int(old.serial) == int(p.serial))
                    if m.adapter == "n14xx"
                    else old.serial == p.serial
                )
            ):
                raise RuntimeError("该地址或仪器已连接为 " + other)
        driver = m.adapter
        with ExitStack() as stack:
            if driver == "dt5740":
                usb = int(p.connection.address)
                s = self.board.status()
                existing = s["connected"]
                if not existing:
                    s = self.board.connect(usb)
                    stack.callback(self.board.close)
                if s["usb"] != usb or str(s["board"]["serial"]) != p.serial:
                    raise ValueError("CAEN USB 或序列号不符")
                info = s["board"]
                if p.model and info.get("model") != p.model:
                    raise ValueError("CAEN 型号不符")
                if p.firmware and info.get("firmware") != p.firmware:
                    raise ValueError("CAEN 固件不符")
                dev = None
                stack.pop_all()
            else:
                dev = (
                    plugins.Session(stack, p, m, folder)
                    if driver in ("plugin", "caen_dig2", "visa_scope", "visa_awg")
                    else transport(stack, p, driver)
                )
                try:
                    info = identity(dev, p, driver, m.idn)
                except Exception as exc:
                    raise ValueError("身份核对失败 · " + str(exc)) from exc
            self.handles[key] = (p, m, folder, dev, stack.pop_all())
            self.links[key] = dict(
                lease=uuid4().hex,
                id=key,
                instrument=p.instrument,
                fingerprint=assisted.digest(dict(profile=p.model_dump(), model=m.model_dump())),
                serial=p.serial,
                driver=driver,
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
        self.note(key + " 已连接 · " + p.serial)
        return self.links[key]

    def detach(self, key):
        if key not in self.handles:
            raise ValueError("未连接")
        p, m, folder, dev, stack = self.handles[key]
        if m.adapter == "dt5740":
            self.board.close()
        else:
            stack.close()
        del self.handles[key]
        del self.links[key]
        self.note(key + " 已断开")
        return {"id": key, "connected": False}

    def caen(self, action, kw, confirm=None):
        b = self.board
        if action == "connect":
            usb = kw["usb"]
            s = b.status()
            if s["connected"] and s["usb"] == usb:
                return s
            result = b.connect(usb)
        elif action == "disconnect":
            for k, link in self.links.copy().items():
                if link["driver"] == "dt5740":
                    self.detach(k)
            b.close()
            result = b.status()
        elif action == "redecode":
            from ..experiments.replay import redecode

            b.root = Path(kw["root"]).resolve()
            return redecode(b, kw["path"])
        elif action == "configuration":
            return b.refresh()
        elif action == "board":
            return b.require().info()
        elif action in ("threshold", "start"):
            if kw.pop("expected", None) != b.status().get("configuration"):
                raise RuntimeError("配置已变化，请重新确认")
            if not confirm or not confirm(
                dict(
                    action=action,
                    serial=b.state["board"]["serial"],
                    configuration=b.state["configuration"],
                )
            ):
                raise PermissionError("缺少确认或设备配置已变化")
            b.root = Path(kw.pop("root")).resolve()
            b.supervised = True
            try:
                result = (b.start if action == "start" else b.threshold)(**kw)
            finally:
                b.supervised = False
        else:
            raise ValueError("未知操作")
        self.note("CAEN · " + action)
        return result

    def perform(self, key, action, params, base, confirm):
        p, m, folder, dev, _ = self.handles[key]
        if folder and self.profile(key) != (p, m, folder):
            raise ValueError("配置变化，需断开并重连")
        if action not in m.actions:
            raise PermissionError("未声明该动作")
        if m.adapter == "dt5740":
            if action == "status":
                return self.board.status()
            if action in ("configuration", "board"):
                return self.caen(action, {})
            raise PermissionError("请通过监督面板操作")
        if self.links[key]["state"] == "unknown":
            raise RuntimeError("状态未知，请检查设备，断开后重连")
        self.links[key] = dict(self.links[key], state="busy", operation=action)
        try:
            info = identity(dev, p, m.adapter, m.idn)
            if m.adapter == "n14xx" and info != self.links[key]["identity"]:
                raise OSError("N14xx identity changed, reconnect")
            if action == "identify":
                result = info
            elif m.adapter == "plugin" or (action in REQUESTS and m.adapter != "scpi"):
                if (
                    info != self.links[key]["identity"]
                    or not p.firmware
                    or p.firmware != info["firmware"]
                ):
                    raise PermissionError("Pin exact instrument firmware before active operations")
                if m.adapter in ("scope", "generator") and not re.search(r"FV:\s*v?\d", p.firmware, re.I):
                    raise PermissionError("Pin Tek firmware")
                if not folder or not Path(base).resolve().is_relative_to(Path(folder) / "Experiments"):
                    raise PermissionError("Use a saved device and the current experiment directory")
                spec = (
                    m.operations[action].check(params)
                    if m.adapter == "plugin"
                    else REQUESTS[action].model_validate(params)
                )
                token = threading.Event()
                self.task = (key, token)
                checked = dict(info, family=info.get("family", "Tektronix"))
                if isinstance(dev, plugins.Session):
                    result = dev.run(p, checked, action, spec, base, confirm, token)
                else:
                    result = plugins.bundled(m.adapter).run_reviewed(
                        dev, p, checked, action, spec, base, confirm, token, folder
                    )
            elif m.adapter in MONITORS and action == "monitor":
                if params:
                    raise ValueError("Unexpected monitor parameters")
                result = readback(dev, p, m.adapter, info)
            elif m.adapter == "scpi":
                if params:
                    raise ValueError("只支持无参数查询")
                reply = dev.query(m.queries[action]).strip()
                if not reply or len(reply) > 8192:
                    raise ValueError("无效回复")
                result = dict(value=reply, measured_at=now())
            else:
                if not re.search(r"FV:\s*v?\d", p.firmware, re.I):
                    raise PermissionError("请先核对并固定固件")
                if action not in ("burst", "capture"):
                    raise ValueError("不支持")
                token = threading.Event()
                self.task = (key, token)
                cfg = dict(serial=p.serial, firmware=p.firmware, visa=p.connection.address)
                fn = tek.capture_scope if action == "capture" else tek.generator_step
                with tek.managed(m.adapter, dev, cfg):
                    result = fn(base=base, confirm=confirm, cancel=token, **params)
            if m.adapter == "n14xx":
                result = dict(result, verification=self.links[key]["verification"])
            self.links[key] = dict(
                self.links[key], state="ready", identity=info, verified_at=now(), last=result
            )
            self.note(key + " · " + action + " 完成")
            return result
        except Exception as e:
            self.links[key] = dict(self.links[key], state="unknown", error=str(e)[:300])
            self.note(key + " · 操作未完成，请核对现场")
            raise
        finally:
            self.task = None

    def dispatch(self, msg, confirm):
        op = msg.pop("op")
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
                self.grant = None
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
        if op == "cancel":
            task = self.task
            if not task or task[0] != msg["key"]:
                raise ValueError("无此任务")
            task[1].set()
            return {"cancel_requested": True}
        if not self.gate.acquire(blocking=False):
            raise RuntimeError("设备服务正执行操作，请稍后查询状态")
        try:
            if self.quitting:
                raise RuntimeError("服务正在退出")
            if op in ("grant", "budget_start"):
                from . import permit

                if op == "grant":
                    return permit.issue(self, msg, confirm)
                try:
                    return permit.perform(self, msg)
                except Exception:
                    self.grant = None
                    raise
            if op == "accept_n14xx":
                key = msg["key"]
                if self.profile(key) != self.handles[key][:3]:
                    raise PermissionError("Profile changed")
                link = self.links[key]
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
                try:
                    result = (
                        observe.observe(self, msg)
                        if op == "readback"
                        else observe.screenshot(self, msg, confirm)
                    )
                    self.links[key] = dict(self.links[key], last=result, verified_at=now())
                    self.note(key + " · " + op)
                    return result
                except Exception as exc:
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
                            models[p.instrument].adapter in MONITORS
                            and p.connection.address == cfg.address
                            for p in profiles.values()
                        ):
                            raise ValueError("Use saved NIM profile, not SCPI")
                self.note("只读识别 · " + cfg.address)
                with ExitStack() as stack:
                    if cfg.type == "dig2":
                        from caen_felib import device

                        with device.connect("dig2://" + cfg.address) as board:
                            return plugins.bundled("caen_dig2").probe(board)
                    if cfg.type == "caen_usb":
                        if self.board.state["connected"]:
                            raise ValueError("请先断开已有采集卡")
                        result = self.board.connect(int(cfg.address))
                        stack.callback(self.board.close)
                        return result["board"]
                    dev = transport(stack, SimpleNamespace(connection=cfg), "scpi")
                    reply = dev.query("*IDN?").strip()
                    if not reply.isprintable() or len(reply) > 512 or reply.count(",") < 3:
                        raise ValueError("身份回复不完整，请核对协议、端口和结束符")
                    manufacturer, model, serial, firmware = [part.strip() for part in reply.split(",", 3)]
                    return dict(manufacturer=manufacturer, model=model, serial=serial, firmware=firmware)
            if op == "enumerate":
                from ..experiments import enumerate_usb

                if self.board.state["connected"]:
                    raise RuntimeError("已连接，请先断开再枚举")
                return enumerate_usb(msg["indices"])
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
                from labflow.topology import LIBRARY

                driver = msg["driver"]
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
                return self.register(p, LIBRARY[driver], "")
            if op == "call":
                if key not in self.links:
                    raise ValueError("请先连接")
                if msg.get("serial") != self.links[key]["serial"] or (
                    msg.get("lease") and msg["lease"] != self.links[key]["lease"]
                ):
                    raise ValueError("绑定已失效")
                return self.perform(
                    key, msg["action"], msg.get("params", {}), msg.get("base", "data"), confirm
                )
            raise ValueError("unknown operation")
        finally:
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
            try:
                server.serve_forever(0.12)
            finally:
                path.unlink(missing_ok=True)


if __name__ == "__main__":
    serve()
