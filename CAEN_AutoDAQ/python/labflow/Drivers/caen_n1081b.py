"""Read-only NIM protocols. Commands are fixed here, never supplied by a model file."""

import json
import os
import socket
import stat
from pathlib import Path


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


def connect(stack, p):
    return logic_reader(stack, p.connection)


def identity(dev, p):
    return dict(
        version=dev("get_version", "version"),
        address=p.connection.address,
        declared_serial=p.serial,
        verification="Operator label only / 铭牌未自动核验",
    )


def settings(dev, p, info):
    return dict(
        functions=dev("get_all_sections_function", "get_fn"),
        sections={a: dev("get_function_config", "get_config", i) for i, a in enumerate("ABCD")},
    )
