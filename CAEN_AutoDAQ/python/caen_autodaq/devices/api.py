"""Public operation names shared by the desktop, CLI and MCP."""

import os

from labflow.assisted import digest
from labflow.devices import catalog
from labflow.instruments import REQUESTS

from ..mcp.bridge import request
from .client import ensure, rpc, status


def preview_upload(instrument, params):
    from labflow.instruments import Upload
    from labflow.wave_records import prepare_waveform
    from labflow.workspace import root

    from .plugins import installed

    if not root():
        raise ValueError("Select workspace")
    path, model = installed(instrument)
    if model.driver != "visa_bench" or "upload_waveform" not in model.actions:
        raise ValueError("Unknown AWG")
    _, plan = prepare_waveform(Upload.model_validate(params), instrument, path)
    return dict(plan, hardware_access=False)


def models():
    return {
        k: dict(
            name=m.name,
            adapter=m.adapter,
            interface=m.role,
            driver=m.driver,
            emergency_stop=m.emergency_stop or "undeclared",
            monitoring=m.monitor.model_dump() if m.monitor else None,
            actions=m.actions,
            verification=m.verification,
        )
        for k, m in catalog()[1].items()
    }


def inventory(keys=None):
    state = status()
    try:
        path, models, profiles, errors = catalog(keys)
    except ValueError as exc:
        path = None
        profiles = {}
        errors = [str(exc)]
    result = {}
    for key, p in profiles.items():
        m = models[p.instrument]
        link = state["links"].get(key)
        result[key] = dict(
            verification=link.get("verification", m.verification)
            if link
            and link["instrument"] == m.id
            and link["root"] == str(path)
            and link["state"] == "ready"
            and link["fingerprint"] == digest(dict(profile=p.model_dump(), model=m.model_dump()))
            else m.verification,
            profile=p.model_dump(),
            driver=m.role,
            operations=list(m.operations),
            driver_script=m.driver,
            monitoring=m.monitor.model_dump() if m.monitor else None,
            actions=m.actions,
            queries=m.queries,
            link=link,
        )
    return dict(root=str(path) if path else None, devices=result, errors=errors, service=state)


def describe(key):
    data = inventory({key})
    if key not in data["devices"]:
        raise ValueError("找不到设备 " + key + " " + " ".join(data["errors"]))
    return data["devices"][key]


def connection_plan(key):
    _, models, profiles, errors = catalog({key})
    if key not in profiles:
        raise ValueError("未找到设备 " + key + " " + " ".join(errors))
    p = profiles[key]
    if not models[p.instrument].actions:
        raise ValueError("仅登记，无控制驱动")
    return dict(profile=p.model_dump(), model=models[p.instrument].model_dump())


def link(key, connect, plan=None):
    if connect:
        plan = plan or connection_plan(key)

        state = ensure()
        if state.get("protocol", 0) < 24:
            raise RuntimeError("Restart idle service for emergency stop (protocol 24)")
        if (
            any(
                op.get("policy", {}).get("lifecycle") == "maintained"
                for op in plan["model"].get("operations", {}).values()
            )
            and state.get("protocol", 0) < 21
        ):
            raise RuntimeError("Restart idle service for monitored outputs (protocol 21)")
        if plan["model"].get("operations") and state.get("protocol", 0) < 20:
            raise RuntimeError("Restart idle device service for supervised controls (protocol 20)")
        if plan["model"].get("monitor") and state.get("protocol", 0) < 18:
            raise RuntimeError("Restart idle device service for monitoring")
        if state.get("protocol", 0) < 16 and (
            plan["model"]["adapter"] == "plugin"
            or any(a in REQUESTS for a in plan["model"]["capabilities"])
        ):
            raise RuntimeError("Restart idle device service for unified drivers")
        return rpc("connect", key=key, timeout=45, **plan)
    return rpc("disconnect", key=key, timeout=45)


def call(key, action, params=None):
    data = describe(key)
    if not data["link"]:
        raise ValueError("请先连接设备")
    if action not in data["actions"]:
        raise ValueError("动作未声明")
    params = {} if params is None else params
    if (
        (action in data["operations"])
        or data["driver"] != "scpi"
        and action
        in (
            *REQUESTS,
            "start",
            "stop",
            "burst",
            "configure",
            "capture",
        )
    ):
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


def release_output(device: str, output_id: str):
    """Only request early termination of the exact output already approved for shutdown."""
    from labflow.workspace import root

    link = status()["links"].get(device)
    if not link or link["root"] != str(root()) or (link.get("output") or {}).get("id") != output_id:
        raise PermissionError("Workspace or monitored output changed")
    return rpc("release_output", key=device, output_id=output_id, timeout=2)


def emergency_stop():
    try:
        return rpc("emergency_stop", timeout=3)
    except (ConnectionRefusedError, FileNotFoundError):
        ensure()
        return rpc("emergency_stop", timeout=3)
