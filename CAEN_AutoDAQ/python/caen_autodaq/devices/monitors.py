"""Read-only NIM protocols. Commands are fixed here, never supplied by a model file."""

import json
import os
import re
import socket
import stat
import time
from pathlib import Path

from ..storage import now
from . import n14xx


def usb_identity(p):
    from serial.tools.list_ports import comports

    path = Path(p.connection.address).resolve(strict=True)
    if not any(Path(d.device) == path and d.serial_number == p.serial for d in comports()):
        raise PermissionError("MHV-4 USB serial mismatch")
    return dict(model=p.model, serial=p.serial, verification="USB serial only / 仅核对 USB 序列号")


def identity(dev, p, driver):
    if driver == "n14xx":
        return n14xx.identity(dev, p)
    if driver == "mhv4":
        return usb_identity(p)
    if driver == "n1081b":
        return dict(
            version=dev("get_version", "version"),
            address=p.connection.address,
            declared_serial=p.serial,
            verification="Operator label only / 铭牌未自动核验",
        )
    raise ValueError("Unknown driver")


def readback(dev, p, driver, info):
    if driver == "n14xx":
        return n14xx.readback(dev, p, info)
    elif driver == "mhv4":
        settings = dict(
            channels=[
                dict(
                    channel=i,
                    voltage_raw=dev("RU", i),
                    current_raw=dev("RI", i),
                    polarity_raw=dev("RP", i),
                )
                for i in range(4)
            ]
        )
    elif driver == "n1081b":
        settings = dict(
            functions=dev("get_all_sections_function", "get_fn"),
            sections={a: dev("get_function_config", "get_config", i) for i, a in enumerate("ABCD")},
        )
    else:
        raise ValueError("Unknown monitor")
    return dict(at=now(), identity=info, settings=settings)


def mhv_reader(port, term, timeout):
    def read(cmd, ch):
        if cmd not in ("RU", "RI", "RP") or type(ch) is not int or not 0 <= ch < 4:
            raise ValueError("Invalid MHV-4 query")
        request = f"{cmd} {ch}".encode("ascii")
        wire = request + term.encode("ascii")
        if port.write(wire) != len(wire):
            raise OSError("Short MHV-4 write")
        deadline = time.monotonic() + timeout
        line = bytearray()
        echoed = False
        for _ in range(1024):
            port.timeout = max(0, deadline - time.monotonic())
            byte = port.read(1)
            if not byte:
                raise TimeoutError("MHV-4: check echo and line ending")
            if byte not in (b"\r", b"\n"):
                line.extend(byte)
                continue
            value = bytes(line).strip()
            line.clear()
            if not value:
                continue
            if not echoed:
                if not value.endswith(request):
                    raise OSError("Unexpected MHV-4 echo")
                echoed = True
                continue
            reply = value.decode("ascii")
            if not reply.isprintable() or re.search(r"err|invalid|unknown|\?", reply, re.I):
                raise OSError("Invalid MHV-4 response")
            return reply
        raise OSError("Oversize MHV-4 reply")

    return read


def logic_reader(stack, cfg):
    from websockets.sync.client import connect

    ip = cfg.address.split(":")[0]
    # A local file per address keeps passwords out of profiles, MCP and logs.
    path = Path.home() / "LabFlow" / "Credentials" / (ip + ".password")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "r") as f:
        mode = os.fstat(f.fileno())
        if not stat.S_ISREG(mode.st_mode) or mode.st_uid != os.getuid() or mode.st_mode & 0o077:
            raise PermissionError("Require private password file (chmod 600)")
        pwd = f.read(257).rstrip("\r\n")
    if not pwd or len(pwd) > 255 or not pwd.isprintable():
        raise ValueError("Invalid password file")
    timeout = cfg.timeout_ms / 1000
    sock = stack.enter_context(socket.create_connection((ip, 8080), timeout))
    ws = stack.enter_context(
        connect(
            "ws://" + cfg.address + "/",
            sock=sock,
            proxy=None,
            open_timeout=timeout,
            close_timeout=1,
            max_size=65536,
            compression=None,
        )
    )

    if ws.socket.getpeername()[0] != ip:
        raise PermissionError("Unexpected WebSocket peer")

    def exchange(payload):
        ws.send(json.dumps(payload))
        raw = ws.recv(timeout=timeout)
        if not isinstance(raw, str) or len(raw) > 8192:
            raise OSError("Invalid N1081B message")
        data = json.loads(raw)
        if not isinstance(data, dict) or not data or data.get("Result") is False or "error" in data:
            raise OSError("N1081B request failed")
        return data

    if exchange(dict(command="login", callback="login", pwd=pwd)).get("Result") is not True:
        raise PermissionError("N1081B login failed")

    def read(command, callback, section=None):
        if command not in ("get_version", "get_all_sections_function", "get_function_config"):
            raise ValueError("Unsupported N1081B request")
        msg = dict(command=command, callback=callback)
        if section is not None:
            msg["params"] = dict(section=section)
        return exchange(msg)

    return read
