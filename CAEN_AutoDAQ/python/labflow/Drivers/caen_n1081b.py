"""N1081B WebSocket protocol. Commands are fixed here, never supplied by a model file."""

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

    def select(section, fn):
        if section not in range(4) or fn not in (
            "wire",
            "and",
            "or",
            "veto",
            "majority",
            "scaler",
            "counter",
            "rate_meter",
            "coincidence_gate",
        ):
            raise ValueError("Unsupported function")
        return exchange(
            dict(
                command="select_section_function",
                callback="set_fn",
                params=dict(section=section, function=fn),
            )
        )

    read.select = select
    return read


def connect(stack, p):
    return logic_reader(stack, p.connection)


def identity(dev, p):
    import hashlib

    version = dev("get_version", "version")
    fingerprint = hashlib.sha256(json.dumps(version, sort_keys=True).encode()).hexdigest()
    if p.firmware and p.firmware != fingerprint:
        raise PermissionError("Version reply changed")
    return dict(
        firmware=fingerprint,
        version=version,
        address=p.connection.address,
        declared_serial=p.serial,
        verification="Operator label only / 铭牌未自动核验",
    )


def settings(dev, p, info):
    return dict(
        functions=dev("get_all_sections_function", "get_fn"),
        sections={a: dev("get_function_config", "get_config", i) for i, a in enumerate("ABCD")},
    )


def action_snapshot(dev, p, info, action, params):
    reply = dev("get_all_sections_function", "get_fn")
    rows = reply.get("sections", reply.get("functions"))
    if not isinstance(rows, list) or len(rows) != 4:
        raise OSError("Unverified function map. Check firmware and section order.")
    values = {}
    for i, row in enumerate(rows):
        if isinstance(row, str):
            values[str(i)] = row
        elif (
            isinstance(row, dict)
            and type(row.get("section")) is int
            and row["section"] in range(4)
            and isinstance(row.get("function"), str)
        ):
            values[str(row["section"])] = row["function"]
    if len(values) != 4:
        raise OSError("No unique A-D function mapping")
    return values


def execute(dev, p, action, params, folder, cancel):
    if action != "logic_function" or cancel.is_set():
        raise PermissionError("No approved selection")
    dev.select(params["section"], params["function"])
    return params


def verify(action, params, before, observed):
    return observed == dict(before, **{str(params["section"]): params["function"]})
