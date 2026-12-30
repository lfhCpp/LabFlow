"""Public operation names shared by the desktop, CLI and MCP."""

import os

from labflow.devices import catalog

from ..mcp.bridge import request
from .client import ensure, rpc, status


def inventory():
    state = status()
    try:
        path, models, profiles, errors = catalog()
    except ValueError as exc:
        path = None
        profiles = {}
        errors = [str(exc)]
    result = {}
    for key, p in profiles.items():
        m = models[p.instrument]
        link = state["links"].get(key)
        result[key] = dict(
            profile=p.model_dump(), driver=m.adapter, actions=m.actions, queries=m.queries, link=link
        )
    return dict(root=str(path) if path else None, devices=result, errors=errors, service=state)


def describe(key):
    data = inventory()
    if key not in data["devices"]:
        raise ValueError("找不到设备 " + key + " " + " ".join(data["errors"]))
    return data["devices"][key]


def connection_plan(key):
    _, models, profiles, errors = catalog()
    if key not in profiles:
        raise ValueError("未找到设备 " + key + " " + " ".join(errors))
    p = profiles[key]
    if not models[p.instrument].actions:
        raise ValueError("仅登记，无控制驱动")
    return dict(profile=p.model_dump(), model=models[p.instrument].model_dump())


def link(key, connect, plan=None):
    if connect:
        plan = plan or connection_plan(key)
        from labflow.topology import MONITORS

        state = ensure()
        if plan["model"]["adapter"] in MONITORS and state.get("protocol", 0) < 13:
            raise RuntimeError("Restart idle device service for NIM support")
        return rpc("connect", key=key, timeout=45, **plan)
    return rpc("disconnect", key=key, timeout=45)


def call(key, action, params=None):
    data = describe(key)
    if not data["link"]:
        raise ValueError("请先连接设备")
    if action not in data["actions"]:
        raise ValueError("动作未声明")
    params = {} if params is None else params
    if data["driver"] != "scpi" and action in ("start", "stop", "configure", "burst", "capture"):
        if os.environ.get("AUTODAQ_PERMISSION") != "supervised":
            raise PermissionError("需要监督模式")
        return request("device_command", key=key, operation=action, params=params)
    if params:
        raise ValueError("读取操作不接受附加参数")
    return rpc(
        "call",
        key=key,
        action=action,
        serial=data["profile"]["serial"],
        lease=data["link"]["lease"],
        timeout=45,
    )


def identify_endpoint(cfg):
    ensure()
    return rpc("identify_endpoint", connection=cfg.model_dump(), timeout=45)
