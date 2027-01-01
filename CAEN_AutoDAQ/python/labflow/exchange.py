"""Agent-independent records and read-only handoff. No instrument I/O or planning."""

import hashlib
import json
from pathlib import Path

from .evidence import local, sha
from .topology import Instrument, read_json
from .workspace import now


def version(record):
    return hashlib.sha256(
        json.dumps(
            record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def line(value, limit):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or len(value.splitlines()) != 1
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError(f"需要一行非空文本，最多 {limit} 字")
    return value


def proposal(goal, plan, conditions):
    if not goal.strip() or not plan.strip():
        raise ValueError("请提交目标与步骤")
    steps = [s for s in plan.splitlines() if s.strip()]
    if len(steps) > 60 or any(len(s) > 250 for s in steps):
        raise ValueError("最多 60 步，每步不超过 250 字")
    fields = {} if conditions is None else conditions
    if not isinstance(fields, dict) or len(fields) > 24:
        raise ValueError("最多 24 个条件")
    for k, v in fields.items():
        line(k, 64)
        line(v, 500)
    if sum(len(k) + len(v) for k, v in fields.items()) > 2000:
        raise ValueError("条件合计最多 2000 字")
    return dict(version=2, source="agent", fields=fields, checks=[], hardware_authorized=False)


def context(root, record):
    path = local(root, "Metadata/context.json")
    if sha(path) != record["context_sha256"]:
        raise ValueError("运行快照已改变")
    return read_json(path)


def recorded(record):
    if record:
        try:
            return context(Path(record["directory"]), record).get("planning")
        except (KeyError, ValueError, OSError):
            return None


def checkpoint(space, uid, expected, summary, pending):
    run = space.run
    if not run or uid != run["id"] or version(run) != expected:
        raise ValueError("运行记录已变化，请重新读取 agent_handoff")
    line(summary, 500)
    if not isinstance(pending, list) or len(pending) > 20:
        raise ValueError("最多 20 条待办")
    item = dict(at=now(), summary=summary, pending=[line(p, 250) for p in pending])
    current = space.update(uid, "交接 · " + summary, checkpoint=item)
    return dict(run_id=uid, version=version(current), checkpoint=item)


def files(root):
    return {
        k: str(root / k)
        for k in ("run.json", "Metadata/context.json", "Raw", "Analysis", "Figures", "Report", "Logs")
    }


def load_run(directory):
    """Portable disk view, including copied folders. Never infer live activity from files."""
    root = Path(directory).resolve()
    run = read_json(local(root, "run.json"))
    snap = context(root, run)
    return dict(
        schema="labflow.record.v1",
        live=False,
        record=run,
        files=files(root),
        layout=snap["layout"],
        bindings=snap.get("bindings", {}),
        revision=snap["revision"],
        planning=snap.get("planning"),
        context_verified=True,
    )


def handoff(snapshot, state):
    experiment = state["experiment"]
    active = state["run"]
    record = active or experiment.get("last_run")
    graph = snapshot["layout"]
    models = {}
    for n in graph["nodes"]:
        key = n["kind"]
        raw = snapshot["library"].get(key)
        if raw and key not in models:
            m = Instrument.model_validate(raw)
            models[key] = dict(
                definition_sha256=version(m.model_dump()),
                adapter=m.adapter,
                interface=m.role,
                driver=m.driver,
                actions=m.actions,
                revision=m.revision,
                ports=raw["ports"],
                parameters=raw["parameters"],
                unknowns=m.unknowns,
            )
    svc = snapshot.get("device_service", {})
    verified = None
    if record:
        try:
            context(Path(record["directory"]), record)
            verified = True
        except (OSError, ValueError, KeyError):
            verified = False
    return dict(
        schema="labflow.handoff.v1",
        observed=now(),
        revision=snapshot["revision"],
        experiment={k: v for k, v in experiment.items() if k not in ("last_run", "thread", "pending")},
        root=snapshot["workspace"]["root"],
        layout=graph,
        drivers=models,
        bindings=snapshot["bindings"],
        warnings=snapshot["warnings"],
        missing_parameters=snapshot["missing_parameters"],
        wiring_review=state["wiring_review"],
        active_run_id=active["id"] if active else None,
        record=record,
        version=version(active) if active else None,
        context_verified=verified,
        planning=state["planning"],
        files=files(Path(record["directory"])) if record else {},
        run_scope="desktop" if active else "history" if record else "none",
        service=dict(
            error=state["service_error"],
            links={
                key: {k: v for k, v in link.items() if k != "lease"}
                for key, link in svc.get("links", {}).items()
            },
            **{k: svc.get(k) for k in ("running", "protocol", "instance", "task", "busy", "caen")},
        ),
        unconfirmed=state["unconfirmed"],
        analysis=state["analysis"],
        analyses=state["analyses"],
        acceptance=state["acceptance"],
        raw_inventory=state["raw_inventory"] if active else (record or {}).get("raw_inventory"),
        hardware_authorized=False,
    )


def driver_contract(instrument=None, device=None):
    """Validate documents without installing them, resolving a connection or issuing any command."""
    from caen_autodaq.devices.observe import capabilities

    from .devices import DeviceProfile
    from .panels import Panel
    from .topology import ACTIONS

    out = dict(
        schema="labflow.driver.v1",
        installed=False,
        connected=False,
        wiring_guide="docs/drivers-v1/WIRING.md",
        catalog_guide="docs/drivers-v1/CATALOG.md",
        delivery_guide="docs/drivers-v1/DELIVERY.md",
        delivery="Report core gaps first, then reads, controls, limits, approvals, readback and test evidence. Schema validation does not test the driver.",
    )
    if instrument is None:
        if device is not None:
            raise ValueError("请同时提供型号定义")
        return dict(
            out,
            instrument=Instrument.model_json_schema(),
            device=DeviceProfile.model_json_schema(),
            actions=ACTIONS,
            panel=Panel.model_json_schema(),
            monitoring_guide="docs/drivers-v1/MONITORING.md",
            monitoring="Optional monitor object. No implicit polling. Only audited side-effect-free reads are permitted.",
            sustained_guide="docs/drivers-v1/SUSTAINED.md",
            action_guide="docs/drivers-v1/ACTIONS.md",
            analysis_guide="docs/drivers-v1/ANALYSIS.md",
            panel_guide="docs/drivers-v1/PANELS.md",
            plugin=dict(
                path="Drivers/<driver>.py",
                interface="Optional shared panel, transport and standard actions. Omit for custom operations.",
                hooks=[
                    "identity(dev,p)",
                    "settings(dev,p,info)",
                    "execute(dev,p,action,params,folder,cancel)",
                ],
                approval="local trust then supervised operations",
                guide="docs/drivers-v1/PLUGINS.md",
            ),
            query_adapter="scpi",
        )
    m = Instrument.model_validate(instrument)
    if not m.id or not m.sources or not all(m.sources):
        raise ValueError("需要型号 id 和来源 sources")
    if len(m.model_dump_json().encode()) > 128000:
        raise ValueError("型号文件过大")
    if m.role not in (None, "scpi", "software", "mcp", *ACTIONS):
        raise ValueError("未实现的适配器")
    if m.n14xx and m.n14xx.verification != m.verification:
        raise ValueError("Manual verification requires the reviewed factory definition")
    if set(m.capabilities) - set(m.actions):
        raise ValueError("型号声明了适配器不支持的动作")
    if device is not None:
        d = DeviceProfile.model_validate(device)
        if d.instrument != m.id:
            raise ValueError("实物与型号不匹配")
        if not m.actions:
            raise ValueError("此定义没有实物控制动作")
        if len(d.model_dump_json().encode()) > 16384:
            raise ValueError("实物配置文件过大")
        d.validate_driver(m.role)
        out["device_file"] = "Devices/" + d.id + ".device.json"
    return dict(
        out,
        instrument_file="Instruments/" + m.id + ".instrument.json",
        definition_sha256=version(m.model_dump()),
        capabilities=capabilities(m),
    )
