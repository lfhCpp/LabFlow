"""Volatile run lease. Acquisition with optional, bounded threshold changes."""

import time
from pathlib import Path
from uuid import uuid4

from labflow.topology import Record, read_json
from pydantic import Field, model_validator

from . import scan
from .scan import Scan


class ThresholdRange(Record):
    group: int = Field(ge=0, le=3)
    minimum: int = Field(ge=0, le=4095)
    maximum: int = Field(ge=0, le=4095)
    writes: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def ordered(self):
        if self.minimum > self.maximum:
            raise ValueError("Invalid threshold range")
        return self

    def check(self, params):
        if (
            set(params) != {"group", "threshold"}
            or type(params["group"]) is not int
            or params["group"] != self.group
            or type(params["threshold"]) is not int
            or not self.minimum <= params["threshold"] <= self.maximum
        ):
            raise PermissionError("Outside approved threshold range")


class Limits(Record):
    scan: Scan | None = Field(default=None, exclude_if=lambda x: x is None)

    @model_validator(mode="after")
    def joint(self):
        if self.scan and (self.threshold or self.scan.output_s > self.minutes * 60):
            raise ValueError("Use fixed acquisition settings within the authorized duration")
        return self

    threshold: ThresholdRange | None = None
    raw_mib: int | None = Field(default=None, ge=1, le=1000000)
    minutes: int = Field(ge=1, le=120)
    seconds: int = Field(ge=1, le=3600)
    targets: int = Field(ge=1, le=10000000)
    starts: int = Field(ge=1, le=100)

    def check(self, params, remaining, seconds_left):
        if set(params) - {"seconds", "target_events", "idle_timeout_s"}:
            raise ValueError("不支持的批量参数")
        duration = params.get("seconds")
        events = params.get("target_events")
        if type(duration) is not int or not 1 <= duration <= min(self.seconds, seconds_left):
            raise PermissionError("单次时长或授权剩余时间不足")
        if type(events) is not int or not 1 <= events <= remaining:
            raise PermissionError("需要明确的目标事件数且不能超过剩余额度")


def issue(hub, msg, confirm):
    from ..experiments import _preflight

    epoch = hub.latch.epoch
    hub.latch.check()
    if hub.grant:
        raise PermissionError("Revoke previous grant first")
    limits = Limits.model_validate(msg["limits"])
    key = msg["key"]
    link = hub.links[key]
    folder = Path(msg["folder"]).resolve()
    if (
        link["driver"] != "dt5740"
        or link["lease"] != msg["lease"]
        or not folder.is_relative_to(Path(link["root"]) / "Experiments")
    ):
        raise ValueError("仪器或实验路径变化")
    r = read_json(folder / "run.json")
    if r["id"] != msg["run_id"] or r["state"] != "running":
        raise ValueError("记录已失效")
    if hub.board.state["active"]:
        raise ValueError("请先停止采集")
    from labflow.operation_guard import require_clear

    s = hub.board.refresh()
    require_clear("CAEN", s["board"]["serial"])
    _preflight(s["board"], s["configuration"])
    if limits.threshold:
        board = s["board"]
        name = f"g{limits.threshold.group}_threshold"
        if (
            board["firmware"] != "non-DPP"
            or board["firmware_rc"] != 0
            or type(s["configuration"].get(name)) is not int
        ):
            raise PermissionError("Group threshold readback unavailable")
    detail = dict(
        run=r["id"],
        key=key,
        serial=s["board"]["serial"],
        lease=link["lease"],
        limits=limits.model_dump(),
        configuration=s["configuration"],
        folder=str(folder),
    )
    if limits.scan:
        if hub.handles[key][1].emergency_stop != "stop_capture":
            raise PermissionError("DAQ stop contract required")
        detail["bias"] = scan.prepare(hub, folder, limits.scan, msg["bias"])
    if not confirm or not confirm(detail):
        raise PermissionError("未确认授权")
    hub.latch.check(epoch)
    grant = dict(
        **detail,
        token=uuid4().hex,
        deadline=time.monotonic() + limits.minutes * 60,
        remaining=limits.targets,
        starts=limits.starts,
        writes=limits.threshold.writes if limits.threshold else 0,
        bytes_left=limits.raw_mib * 1048576 if limits.raw_mib else None,
        path=None,
    )
    if limits.scan:
        if detail["bias"] != scan.prepare(hub, folder, limits.scan, msg["bias"]):
            raise PermissionError("Binding changed")
        grant.update(
            point=-1,
            target_v=None,
            output_id=None,
            preset=False,
            heartbeat=time.monotonic() + 10,
            idle_deadline=time.monotonic() + limits.scan.idle_s,
        )
        scan.audit(grant, "approved", approval=detail)
    with hub.latch.lock:
        hub.latch.check(epoch)
        hub.grant = grant
    hub.note("Approved run limits · " + key)
    return dict(token=grant["token"], limits=detail["limits"])


def perform(hub, msg):
    g = hub.grant
    if not g or msg["token"] != g["token"] or msg["run_id"] != g["run"]:
        raise PermissionError("批量采集授权失效")
    link = hub.links.get(g["key"], {})
    folder = Path(g["folder"])
    r = read_json(folder / "run.json")
    if (
        r["id"] != g["run"]
        or r["state"] != "running"
        or link.get("lease") != g["lease"]
        or time.monotonic() >= g["deadline"]
        or link.get("state") != "ready"
    ):
        raise PermissionError("已暂停、次数用尽或连接变化")
    if hub.profile(g["key"]) != hub.handles[g["key"]][:3]:
        raise PermissionError("配置文件已变更")
    s = hub.board.status()
    if (
        s["active"]
        or s.get("error")
        or s.get("needs_reconnect")
        or s["configuration"] != g["configuration"]
    ):
        raise PermissionError("请重新核对板卡")
    params = msg["params"]
    limits = Limits.model_validate(g["limits"])
    if g["path"] is not None:
        if s.get("path") != g["path"]:
            raise PermissionError("Acquisition changed")
        if g["bytes_left"] is not None:
            g["bytes_left"] -= s["bytes"]
        g["path"] = None
    if msg.get("operation") == "configure":
        if not limits.threshold or not g["writes"]:
            raise PermissionError("No threshold approval")
        limits.threshold.check(params)
        g["writes"] -= 1
        expected = dict(g["configuration"])
        expected[f"g{params['group']}_threshold"] = params["threshold"]
        result = hub.caen(
            "threshold",
            dict(
                group=params["group"],
                value=params["threshold"],
                serial=g["serial"],
                root=str(folder / "Raw"),
                expected=g["configuration"],
            ),
            lambda detail: (
                hub.grant is g
                and detail["action"] == "threshold"
                and detail["serial"] == g["serial"]
                and detail["configuration"] == g["configuration"]
                and time.monotonic() < g["deadline"]
            ),
        )
        if result["configuration"] != expected:
            raise RuntimeError("Unexpected configuration readback. Check hardware.")
        g["configuration"] = expected
        hub.monitor.event(g["key"], "threshold_verified", **params)
        return result
    if not g["starts"] or (g["bytes_left"] is not None and g["bytes_left"] <= 0):
        raise PermissionError("Start or raw data budget exhausted")
    limits.check(params, g["remaining"], g["deadline"] - time.monotonic())
    if limits.scan:
        scan.check_capture(hub, g, params["seconds"])
    g["starts"] -= 1
    g["remaining"] -= params["target_events"]
    kw = dict(
        **params,
        expected=g["configuration"],
        serial=g["serial"],
        root=str(folder / "Raw"),
        topology=read_json(folder / "Metadata" / "context.json"),
    )
    if g["bytes_left"] is not None:
        kw["max_raw_bytes"] = g["bytes_left"]
    if limits.scan:
        kw["topology"]["bias_point"] = dict(
            output_id=g["output_id"],
            step=g["point"],
            target_v=g["target_v"],
            readback=hub.links[g["bias"]["key"]]["output"],
        )
        scan.audit(g, "capture_requested", params=params)
    result = hub.caen(
        "start",
        kw,
        lambda detail: (
            hub.grant is g
            and (not limits.scan or scan.check_capture(hub, g, params["seconds"]) is None)
            and detail["serial"] == g["serial"]
            and detail["configuration"] == g["configuration"]
            and time.monotonic() + params["seconds"] < g["deadline"]
        ),
    )
    if limits.scan:
        scan.audit(g, "capture_started", path=result["path"])
        g["idle_deadline"] = time.monotonic() + limits.scan.idle_s
    g["path"] = result["path"]
    return result
