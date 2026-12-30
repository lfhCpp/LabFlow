"""Volatile run lease. Only repeated acquisitions of an unchanged configuration."""

import time
from pathlib import Path
from uuid import uuid4

from labflow.topology import Record, read_json
from pydantic import Field


class Limits(Record):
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
    detail = dict(
        run=r["id"],
        key=key,
        serial=s["board"]["serial"],
        lease=link["lease"],
        limits=limits.model_dump(),
        configuration=s["configuration"],
        folder=str(folder),
    )
    if not confirm or not confirm(detail):
        raise PermissionError("未确认授权")
    hub.grant = dict(
        **detail,
        token=uuid4().hex,
        deadline=time.monotonic() + limits.minutes * 60,
        remaining=limits.targets,
        starts=limits.starts,
    )
    hub.note("已批准固定配置采集 · " + key)
    return dict(token=hub.grant["token"], limits=detail["limits"])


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
        or not g["starts"]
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
    Limits.model_validate(g["limits"]).check(params, g["remaining"], g["deadline"] - time.monotonic())
    g["starts"] -= 1
    g["remaining"] -= params["target_events"]
    kw = dict(
        **params,
        expected=g["configuration"],
        serial=g["serial"],
        root=str(folder / "Raw"),
        topology=read_json(folder / "Metadata" / "context.json"),
    )
    return hub.caen(
        "start",
        kw,
        lambda detail: (
            hub.grant is g
            and detail["serial"] == g["serial"]
            and detail["configuration"] == g["configuration"]
            and time.monotonic() + params["seconds"] < g["deadline"]
        ),
    )
