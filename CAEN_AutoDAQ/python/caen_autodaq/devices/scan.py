"""One bounded HV session and one DT5740 acquisition lease. No scan scheduler."""

import time
from decimal import Decimal
from pathlib import Path

from labflow.tek import _log
from labflow.topology import Key, Record, read_json
from pydantic import Field, model_validator


class Scan(Record):
    node: Key
    channel: int = Field(ge=0, le=3)
    current_ua: float = Field(gt=0)
    stable_s: int = Field(ge=1, le=120)
    output_s: int = Field(ge=2, le=3600)
    idle_s: int = Field(default=120, ge=10, le=600)
    points: list[float] | None = Field(default=None, min_length=1, max_length=100)
    first_v: float | None = Field(default=None, gt=0)
    min_v: float | None = Field(default=None, gt=0)
    max_v: float | None = Field(default=None, gt=0)
    max_step_v: float | None = Field(default=None, gt=0)
    max_points: int | None = Field(default=None, ge=1, le=100)

    @model_validator(mode="after")
    def valid(self):
        bounds = (self.first_v, self.min_v, self.max_v, self.max_step_v, self.max_points)
        if self.stable_s >= self.output_s:
            raise ValueError("Insufficient output duration")
        if self.points:
            if (
                any(x is not None for x in bounds)
                or min(self.points) <= 0
                or any(a == b for a, b in zip(self.points, self.points[1:], strict=False))
            ):
                raise ValueError("Use an exact sequence or a bounded range")
        elif None in bounds or not self.min_v <= self.first_v <= self.max_v:
            raise ValueError("Supply first_v, min_v, max_v, max_step_v and max_points")
        return self

    @property
    def start_v(self):
        return self.points[0] if self.points else self.first_v

    @property
    def count(self):
        return len(self.points) if self.points else self.max_points

    def enable(self):
        return dict(
            channel=self.channel,
            voltage_v=self.start_v,
            current_ua=self.current_ua,
            stable_s=self.stable_s,
            seconds=self.output_s,
        )

    def check(self, action, args, index, last):
        if args.get("channel") != self.channel:
            raise PermissionError("Wrong scan channel")
        if (
            action == "hv_voltage"
            and index == -1
            and args == dict(channel=self.channel, value=self.start_v)
        ):
            return
        if action == "hv_enable" and index == -1 and args == self.enable():
            return
        if action == "hv_adjust" and index >= 0 and index + 1 < self.count and args.get("step") == index:
            value = args["voltage_v"]
            if self.points:
                if value == self.points[index + 1]:
                    return
            elif self.min_v <= value <= self.max_v and 0 < abs(
                Decimal(str(value)) - Decimal(str(last))
            ) <= Decimal(str(self.max_step_v)):
                return
        raise PermissionError("Outside scan authorization. Stop and request new local approval.")


def binding(canvas, spec):
    from labflow import detectors

    node = canvas.graph.node(spec.node)
    key = canvas.link_id(node)
    link = canvas.host.service_state["links"].get(key)
    model = canvas.graph.catalog[node.kind]
    if (
        not link
        or node.kind in canvas.host.disabled
        or model.emergency_stop != "ramp_off"
        or not {"hv_enable", "hv_adjust", "hv_voltage"} <= set(canvas.actions(node))
        or sum(canvas.link_id(n) == key for n in canvas.graph.nodes) != 1
    ):
        raise PermissionError("Bind one supported monitored HV supply")
    params = spec.enable()
    model.operations["hv_enable"].check(params)
    channels = detectors.constraints(canvas.graph, node.id, "hv_enable", params)
    for value in spec.points or (spec.min_v, spec.max_v):
        preset = dict(channel=spec.channel, value=value)
        model.operations["hv_voltage"].check(preset)
        detectors.constraints(canvas.graph, node.id, "hv_voltage", preset)
    return dict(
        key=key,
        lease=link["lease"],
        serial=link["serial"],
        review=dict(node=node.id, revision=canvas.revision(), channels=channels),
    )


def prepare(hub, folder, spec, bound):
    key = bound["key"]
    p, m, root, device, _ = hub.handles[key]
    link = hub.links[key]
    if (
        not folder.is_relative_to(Path(root) / "Experiments")
        or hub.tasks
        or m.emergency_stop != "ramp_off"
        or not link["monitor"]["enabled"]
        or link["state"] != "ready"
        or (link["lease"], link["serial"]) != (bound["lease"], bound["serial"])
        or bound["review"]["node"] != spec.node
        or hub.profile(key) != (p, m, root)
    ):
        raise PermissionError("Check supervised channel, monitoring and root")
    from labflow.detectors import restrict

    effective = restrict(p, bound["review"]["channels"])
    limit = effective.bias_limits[str(spec.channel)]
    if max(spec.points or [spec.max_v]) > limit.voltage_v or spec.current_ua > limit.current_ua:
        raise PermissionError("Scan exceeds approved channel limits")
    # Read twice (before and after the human review), never write here.
    from labflow.detectors import check_readback
    from labflow.operation_guard import require_clear

    slot = hub.monitor.lock(key)
    if not slot.acquire(timeout=2):
        raise PermissionError("HV device busy")
    try:
        info = device.identity(p)
        if info != link["identity"] or hub.tasks or hub.links[key]["lease"] != bound["lease"]:
            raise PermissionError("HV session changed")
        require_clear(info.get("family", "plugin-" + p.instrument), str(p.serial))
        snapshot = device.module.action_snapshot(device.dev, effective, info, "hv_enable", spec.enable())
        if m.role == "n14xx":
            from . import n14xx

            if not n14xx.verified(link):
                raise PermissionError("Verify four-channel CAEN monitoring first")
        desired = device.module.scan_settings(effective, dict(snapshot), spec.start_v)
        check_readback("hv_enable", spec.enable(), bound["review"]["channels"], desired)
        start = 0
        for target in spec.points or (spec.first_v, spec.min_v, spec.max_v):
            device.module.adjustment_plan(effective, desired, start, target, spec.output_s, spec.stable_s)
            start = target
        return dict(
            **bound,
            model=m.id,
            profile_limits=limit.model_dump(),
            preset=snapshot,
            enable_settings=desired,
        )
    finally:
        slot.release()


def live(hub):
    g = hub.grant
    return g if g and g.get("bias") else None


def revoke(hub, reason):
    g = live(hub)
    hub.grant = None
    if g:
        task = hub.tasks.get(g["bias"]["key"])
        if task:
            from .outputs import Output

            if isinstance(task, Output):
                task.release(reason)
            else:
                task.set()
        hub.interrupt_capture()
        hub.note("Scan ended · " + reason)


def validate(hub, g):
    hub.latch.check()
    if not g or live(hub) is not g:
        raise PermissionError("No active scan")
    t = time.monotonic()
    if t >= g["deadline"] or t >= g["heartbeat"] or t >= g["idle_deadline"]:
        raise PermissionError("Scan authorization expired")
    for key, lease in ((g["key"], g["lease"]), (g["bias"]["key"], g["bias"]["lease"])):
        if hub.links.get(key, {}).get("lease") != lease or hub.profile(key) != hub.handles[key][:3]:
            raise PermissionError("Scan connection or limits changed")
    run = read_json(Path(g["folder"]) / "run.json")
    if run["id"] != g["run"] or run["state"] != "running":
        raise PermissionError("Scan run changed")


def watch(hub):
    g = live(hub)
    if not g:
        return
    t = time.monotonic()
    link = hub.links.get(g["bias"]["key"], {})
    row = link.get("output") or {}
    if hub.board.state.get("active") or row.get("phase") == "settling":
        g["idle_deadline"] = t + g["limits"]["scan"]["idle_s"]
    if (
        hub.latch.active
        or t >= min(g["deadline"], g["heartbeat"], g["idle_deadline"])
        or any(v.get("alert") or v.get("monitor", {}).get("alarm") for v in hub.links.copy().values())
        or (
            g.get("path")
            and not hub.board.state.get("active")
            and (not g["starts"] or not g["remaining"])
        )
        or hub.board.state.get("error")
        or hub.board.state.get("needs_reconnect")
        or link.get("lease") != g["bias"]["lease"]
        or link.get("state") == "unknown"
        or hub.links.get(g["key"], {}).get("lease") != g["lease"]
        or (
            g["output_id"]
            and row.get("id") == g["output_id"]
            and row.get("phase") in ("stopping", "unknown", "off")
        )
    ):
        revoke(hub, "watchdog")


def authorize(hub, g, key, action, args, review):
    validate(hub, g)
    b = g["bias"]
    if b["key"] != key or review != b["review"] or hub.board.state.get("active"):
        raise PermissionError("Scan binding or run changed")
    spec = Scan.model_validate(g["limits"]["scan"])
    spec.check(action, args, g["point"], g["target_v"])
    if action == "hv_adjust" and args["output_id"] != g["output_id"]:
        raise PermissionError("Stale output")
    if action == "hv_voltage" and g["preset"]:
        raise PermissionError("Preset already used")
    return spec


def used(g, action, args, output_id=None):
    if action == "hv_voltage":
        g["preset"] = True
    else:
        g["point"] += 1
        g["target_v"] = args["voltage_v"]
        g["output_id"] = output_id
    g["idle_deadline"] = time.monotonic() + g["limits"]["scan"]["idle_s"]
    audit(g, action, params=args)


def audit(g, action, **fields):
    _log(
        Path(g["folder"]) / "scan.jsonl",
        action,
        run=g["run"],
        point=g["point"],
        output_id=g["output_id"],
        target_v=g["target_v"],
        **fields,
    )


def check_capture(hub, g, seconds):
    validate(hub, g)
    row = hub.links[g["bias"]["key"]].get("output") or {}
    token = hub.tasks.get(g["bias"]["key"])
    if (
        not g["output_id"]
        or row.get("id") != g["output_id"]
        or row.get("step") != g["point"]
        or row.get("phase") != "stable"
        or row.get("target_v") != g["target_v"]
        or not token
        or not token.end
        or time.monotonic() + seconds >= token.end
    ):
        raise PermissionError("Wait for verified scan point and check remaining output time")
    hub.check_capture()


def progress(hub):
    g = live(hub)
    if not g:
        return None
    return dict(
        run=g["run"],
        point=g["point"],
        target_v=g["target_v"],
        output_id=g["output_id"],
        starts=g["starts"],
        targets=g["remaining"],
        remaining_s=max(0, int(g["deadline"] - time.monotonic())),
    )
