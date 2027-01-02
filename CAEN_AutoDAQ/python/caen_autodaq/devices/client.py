"""Local Unix socket client. Never retry a hardware operation."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from labflow.workspace import output

from ..mcp.bridge import address
from ..storage import asjson


def endpoint():
    return str(Path(address()).with_name("devices.sock"))


def rpc(op, *, confirm=None, timeout=15, **fields):
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(timeout)
        c.connect(endpoint())
        c.sendall((asjson(dict(op=op, **fields)) + "\n").encode())
        with c.makefile("rb") as inp:
            while True:
                raw = inp.readline(32 * 1024 * 1024)
                if not raw:
                    raise ConnectionError("设备服务断开，操作状态未知，请核实")
                res = json.loads(raw)
                if "approve" in res:
                    ok = confirm is not None and confirm(res["approve"]) is True
                    c.sendall(b"yes\n" if ok else b"no\n")
                    continue
                if "error" in res:
                    raise RuntimeError(res["error"])
                return res["result"]


def status():
    try:
        current = rpc("status", timeout=1)
    except (FileNotFoundError, ConnectionRefusedError):
        current = {"running": False, "links": {}, "caen": {"connected": False, "active": False}}
    from labflow.operation_guard import pending

    try:
        unresolved = pending()
        if unresolved:
            current["unconfirmed"] = unresolved
            caen = [v for v in unresolved if v["family"] == "CAEN"]
            if caen:
                current["caen"]["unconfirmed"] = caen
                if not current["caen"]["active"]:
                    current["caen"].update(stage="unknown", error="上次操作结果未确认，请现场核对")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        current["guard_error"] = "无法读取待核对记录 · " + str(exc)
        current["caen"]["guard_error"] = current["guard_error"]
    return current


def ensure():
    state = status()
    if state["running"]:
        return state
    log = Path(endpoint()).with_name("devices.log")
    with log.open("ab") as stream:
        proc = subprocess.Popen(
            [sys.executable, "-m", "caen_autodaq.devices.server"],
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=stream,
            start_new_session=True,
            env={**os.environ, "LABFLOW_DESKTOP_OUTPUT": ""},
        )
    for _ in range(120):
        time.sleep(0.05)
        state = status()
        if state["running"]:
            return state
        if proc.poll() is not None:
            break
    raise RuntimeError("设备服务启动失败，请检查 " + str(log))


class RemoteSession:
    """Session-compatible CAEN facade. Window lifetime never owns the board."""

    def __init__(self, root="data", supervised=False):
        self.root = Path(output(root)).resolve()
        self.supervised = supervised
        self.preview = []
        self.seq = None
        self.frame_source = None
        self.frame_error = None
        self.expected = None
        self.worker = None
        self.cached = {}
        self.boot = None
        self.last = 0

    def status(self):
        try:
            state = status()
            if self.boot != state.get("instance"):
                self.expected = None
                self.boot = state.get("instance")
            self.cached = state["caen"]
            self.last = time.monotonic()
        except (OSError, RuntimeError, ValueError) as exc:
            self.cached = {
                **self.cached,
                "connected": False,
                "active": self.cached.get("active", False),
                "stage": "unknown",
                "error": str(exc),
                "needs_reconnect": True,
            }
        return self.cached

    @property
    def state(self):
        return self.status() if time.monotonic() - self.last > 0.12 else self.cached

    def frame(self):
        state = self.state
        if state.get("active") and state.get("path") and state.get("stage") != "unknown":
            import numpy as np

            if self.frame_source != state["path"]:
                self.preview = []
                self.seq = None
                self.frame_source = state["path"]

            try:
                data = rpc("preview", sequence=self.seq, path=self.frame_source, timeout=2)
                if data.get("path") != self.frame_source:
                    raise RuntimeError("设备服务版本过旧或采集已切换，请核对服务")
                self.frame_error = None
                if "records" in data:
                    self.seq = data["sequence"]
                    self.preview = [
                        {k: np.asarray(v) if isinstance(v, list) else v for k, v in row.items()}
                        for row in data["records"]
                    ]
            except (OSError, ValueError, RuntimeError) as exc:
                self.frame_error = str(exc)
                self.preview = []
        else:
            self.preview = []
        return self.preview

    def connect(self, usb=0):
        ensure()
        state = self.send("connect", usb=usb)
        self.expected = state["configuration"]
        return state

    def send(self, action, **kw):
        self.last = 0
        return rpc("caen", action=action, **kw)

    def close(self):
        return self.send("disconnect")

    def require(self):
        return self

    def info(self):
        return self.send("board")

    def refresh(self):
        state = self.send("configuration")
        self.expected = state["configuration"]
        return state

    def stop(self):
        return self.send("stop")

    def approver(self, action, serial):
        expected = self.expected
        return lambda plan: (
            self.supervised is True and plan == dict(action=action, serial=serial, configuration=expected)
        )

    def write(self, action, serial, **kw):
        if not self.supervised:
            raise PermissionError("需现场确认")
        if self.expected is None:
            raise PermissionError("请重新读取配置并确认")
        return self.send(
            action,
            serial=serial,
            root=str(self.root),
            expected=self.expected,
            confirm=self.approver(action, serial),
            **kw,
        )

    def threshold(self, group, value, serial):
        return self.write("threshold", serial, group=group, value=value)

    def start(self, seconds, serial, **kw):
        self.seq = None
        self.preview = []
        reply = self.write("start", serial, seconds=seconds, **kw)
        self.worker = RunWatch(self, reply["path"])
        return reply


class RunWatch:
    def __init__(self, session, path):
        self.session = session
        self.path = path

    def is_alive(self):
        state = self.session.status()
        if state.get("path") != self.path or state.get("stage") == "unknown":
            raise RuntimeError("采集会话发生变化，请核对设备")
        return state["active"]

    def join(self, timeout=None):
        if timeout is not None:
            time.sleep(timeout)
        else:
            while self.is_alive():
                time.sleep(0.12)


def tek_action(
    driver, action, base, params, confirm, cancel=None, key=None, serial=None, lease=None, scan_token=None
):
    """Use the existing lease or lazily attach an approved legacy VISA configuration."""
    import threading

    from labflow import tek

    if key is None:
        cfg = tek._config(driver, action != "identify")
        serial = cfg["serial"]
        state = ensure()
        key = next(
            (
                k
                for k, v in state["links"].items()
                if v["driver"] == driver and v["serial"] == serial and v["address"] == cfg["visa"]
            ),
            None,
        )
        if not key:
            key = "legacy_" + driver
            rpc("legacy", key=key, serial=serial, driver=driver, active=action != "identify")
    done = threading.Event()

    def watch():
        while not done.wait(0.08):
            try:
                stop = cancel() if callable(cancel) else cancel.is_set()
            except Exception:
                stop = True
            if stop:
                try:
                    rpc("cancel", key=key, timeout=2)
                except (OSError, RuntimeError):
                    continue
                return

    if cancel is not None:
        threading.Thread(target=watch, daemon=True).start()
    try:
        return rpc(
            "call",
            key=key,
            action=action,
            serial=serial,
            params=params,
            lease=lease,
            scan_token=scan_token,
            base=str(Path(base).resolve()),
            confirm=confirm,
            timeout=None,
        )
    finally:
        done.set()
