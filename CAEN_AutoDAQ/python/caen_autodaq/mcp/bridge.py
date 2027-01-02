"""Same-user Linux Unix domain socket. The UI decides on every sensitive request."""

import json
import os
import socket
import struct
from pathlib import Path

from ..storage import asjson


def address():
    folder = Path(os.getenv("XDG_RUNTIME_DIR") or Path.home() / ".local/state") / "caen-autodaq"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise PermissionError("private IPC directory required")
    return str(folder / "session.sock")


def request(action, *, ipc_timeout=95, **kw):
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(ipc_timeout)
        try:
            c.connect(address())
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            raise RuntimeError("请先打开 Linux AutoDAQ GUI，设备未连接") from exc
        if os.getenv("LABFLOW_SESSION_AGENT"):
            kw["_agent_session"] = [
                os.environ["LABFLOW_SESSION_AGENT"],
                os.environ["LABFLOW_SESSION_EXPERIMENT"],
                os.environ["LABFLOW_SESSION_ID"],
            ]
        c.sendall((asjson(dict(action=action, **kw)) + "\n").encode())
        reply = json.loads(c.makefile("rb").readline(4 * 1024 * 1024))
        if "failure" in reply:
            raise RuntimeError(reply["failure"])
        return reply


class Bridge:
    def __init__(self):
        import fcntl

        path = address()
        self.lock = open(path + ".lock", "a")
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        Path(path).unlink(missing_ok=True)
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(path)
        self.server.listen(4)
        self.server.setblocking(False)
        self.prompt = False

    def poll(self, dispatch):
        if self.prompt:
            return
        try:
            c, _ = self.server.accept()
        except BlockingIOError:
            return
        with c:
            c.settimeout(0.15)
            self.prompt = True
            try:
                try:
                    uid = struct.unpack("3i", c.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
                    if uid != os.getuid():
                        raise PermissionError("different local user")
                    msg = json.loads(c.makefile("rb").readline(256000))
                    result = dispatch(msg)
                except Exception as exc:
                    result = {"failure": str(exc)}
                c.sendall((asjson(result) + "\n").encode())
            except OSError:
                pass
            finally:
                self.prompt = False

    def close(self):
        self.server.close()
        Path(address()).unlink(missing_ok=True)
        self.lock.close()
