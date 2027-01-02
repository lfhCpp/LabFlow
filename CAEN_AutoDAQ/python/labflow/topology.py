"""A wiring declaration. No driver imports or executable plugin fields."""

import hashlib
import json
import math
import re
import stat
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

Name = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[^\x00-\x1f<>]+$")]
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Note = Annotated[str, Field(max_length=500)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True)


class Port(Record):
    name: Name
    direction: Literal["in", "out"]
    signal: Literal["analog", "charge", "trigger", "clock", "power", "other", "data"] = "analog"
    note: Note = ""


class Parameter(Record):
    key: Key
    label: Name
    type: Literal["number", "integer", "choice", "boolean", "text"]
    unit: Note = ""
    choices: list[Name] = Field(default_factory=list, max_length=64)
    minimum: float | None = None
    maximum: float | None = None
    required: bool = False

    @model_validator(mode="after")
    def valid(self):
        if self.type == "choice" and not self.choices:
            raise ValueError("缺少选项")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("范围倒置")
        return self

    def check(self, v):
        if self.type in ("number", "integer"):
            if (
                type(v) not in (float, int)
                or not math.isfinite(v)
                or (self.type == "integer" and type(v) is not int)
            ):
                raise ValueError(self.label + " 需要数字")
            if (self.minimum is not None and v < self.minimum) or (
                self.maximum is not None and v > self.maximum
            ):
                raise ValueError(self.label + " 超出范围")
        elif self.type == "boolean":
            if type(v) is not bool:
                raise ValueError(self.label)
        elif (
            not isinstance(v, str)
            or not v.strip()
            or len(v) > 500
            or (self.type == "choice" and v not in self.choices)
        ):
            raise ValueError(self.label)


class IdentityMatch(Record):
    manufacturer: Name
    model: Name


N14_MODELS = ("n1410", "n1419", "n1470", "n1471", "n1471h")


class N14Spec(Record):
    channels: Literal[4]
    max_voltage_v: int = Field(gt=0)
    max_current_ua: int = Field(gt=0)
    vset_resolution_mv: int = Field(gt=0)
    verification: Literal["manual_verified", "family_pending"]


class ActionPolicy(Record):
    lifecycle: Literal["single", "maintained", "adjust"] = Field(
        default="single", exclude_if=lambda x: x == "single"
    )
    effect: Literal["read", "capture", "configure", "output"]
    settling_s: float | None = Field(default=None, ge=0, le=300)
    readback: Literal["snapshot", "verify", "unavailable"]
    recovery: Literal["retain", "restore", "off", "manual"]
    retry: Literal["never"] = "never"
    conditions: Name | Note

    @model_validator(mode="after")
    def valid(self):
        if self.lifecycle in ("maintained", "adjust") and (self.effect != "output" or self.settling_s):
            raise ValueError("Maintained outputs need output policy and live stability checks")
        if not self.conditions or (self.effect in ("configure", "output") and self.readback != "verify"):
            raise ValueError("Changing operations require explicit conditions and verification")
        if self.recovery == "off" and self.readback != "verify":
            raise ValueError("Off requires verified cleanup")
        if self.effect == "output" and self.recovery != "off":
            raise ValueError("Output requires verified off cleanup")
        return self


class Operation(Record):
    policy: ActionPolicy | None = Field(default=None, exclude_if=lambda v: v is None)
    label: Name
    parameters: list[Parameter] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def unique(self):
        if len({p.key for p in self.parameters}) != len(self.parameters):
            raise ValueError("Duplicate operation parameter")
        if self.policy and self.policy.lifecycle == "maintained":
            args = {p.key: p for p in self.parameters}
            for key in ("seconds", "stable_s"):
                x = args.get(key)
                if (
                    not x
                    or not x.required
                    or x.type != "integer"
                    or x.unit != "s"
                    or x.minimum is None
                    or x.minimum < 1
                    or x.maximum is None
                    or x.maximum > 3600
                ):
                    raise ValueError("Require bounded duration and stability in seconds")
        if self.policy and self.policy.effect in ("configure", "output"):
            for p in self.parameters:
                if p.type == "text" and self.policy.lifecycle == "adjust" and p.key == "output_id":
                    continue
                if p.type == "text" or (
                    p.type in ("number", "integer")
                    and (not p.unit or p.minimum is None or p.maximum is None)
                ):
                    raise ValueError("Use bounded, unit-labelled parameters for changes")
        return self

    def check(self, params):
        if not isinstance(params, dict) or params.keys() - {p.key for p in self.parameters}:
            raise ValueError("Unexpected operation parameters")
        for p in self.parameters:
            if p.required or p.key in params:
                p.check(params.get(p.key))
        if (
            self.policy
            and self.policy.lifecycle == "maintained"
            and params["seconds"] <= params["stable_s"]
        ):
            raise ValueError("Output duration must exceed stability interval")
        return params


# Decode old canvas snapshots and the one-file SCPI shorthand.
LEGACY_INTERFACES = {
    "scope": "visa_bench",
    "generator": "visa_bench",
    "dt5740": "caen_dt5740",
    "visa_scope": "visa_bench",
    "visa_awg": "visa_bench",
    "caen_dig2": "caen_dig2",
    "n14xx": "caen_n14xx",
    "mhv4": "mesytec_mhv4",
    "n1081b": "caen_n1081b",
    "scpi": "scpi",
}


class Monitor(Record):
    """Explicitly reviewed background read contract. No commands or executable expressions."""

    version: Literal[1] = 1
    source: Literal["settings", "telemetry", "acquisition", "unsupported", "manual"]
    interval_s: float | None = Field(default=None, ge=1, le=300)
    ttl_s: float | None = Field(default=None, ge=2, le=900)
    fields: list[Name] = Field(default_factory=list, max_length=64)
    channel_fields: list[Name] = Field(default_factory=list, max_length=64)
    units: dict[Name, Name] = Field(default_factory=dict, max_length=64)
    meaning: dict[Name, Literal["measured", "setting", "status", "raw", "counter"]] = Field(
        default_factory=dict, max_length=64
    )
    alarm_nonzero: Name | None = None
    note: Note = ""

    @model_validator(mode="after")
    def valid(self):
        names = self.fields + self.channel_fields
        if self.source in ("unsupported", "manual"):
            if names or self.meaning or self.units or self.interval_s or self.ttl_s or self.alarm_nonzero:
                raise ValueError("Inactive monitor cannot declare polling")
            return self
        if not self.interval_s or not self.ttl_s or self.ttl_s < 2 * self.interval_s:
            raise ValueError("Specify interval and TTL >= twice the interval")
        if (
            not names
            or len(set(names)) != len(names)
            or set(names) & {"channels", "channel"}
            or self.units.keys() - set(names)
            or self.meaning.keys() != set(names)
            or any(self.meaning[k] == "raw" for k in self.units)
        ):
            raise ValueError("Specify unique monitor fields and known units")
        if self.alarm_nonzero and self.alarm_nonzero not in self.fields:
            raise ValueError("Unknown alarm field")
        return self


class Instrument(Record):
    emergency_stop: Literal["none", "cancel_task", "stop_capture", "output_off", "ramp_off"] | None = (
        Field(default=None, exclude_if=lambda v: v is None)
    )
    port_groups: dict[Key, list[Name]] = Field(
        default_factory=dict, max_length=128, exclude_if=lambda x: not x
    )

    search_terms: list[Name] = Field(default_factory=list, max_length=16, exclude_if=lambda x: not x)
    monitor: Monitor | None = Field(default=None, exclude_if=lambda v: v is None)
    interface: Key | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="before")
    @classmethod
    def legacy(cls, raw):
        if isinstance(raw, dict):
            interface = raw.get("adapter")
            if isinstance(interface, str) and interface in LEGACY_INTERFACES and "driver" not in raw:
                return dict(
                    raw, adapter="plugin", interface=interface, driver=LEGACY_INTERFACES[interface]
                )
        return raw

    @property
    def role(self):
        return self.interface or self.adapter

    driver: Key | None = Field(default=None, exclude_if=lambda v: v is None)
    operations: dict[Key, Operation] = Field(
        default_factory=dict, max_length=32, exclude_if=lambda v: not v
    )

    n14xx: N14Spec | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def verification(self):
        if self.n14xx:
            return self.n14xx.verification if self == LIBRARY.get(self.id) else "family_pending"
        return None

    idn: IdentityMatch | None = None
    queries: dict[Key, Name] = Field(default_factory=dict, max_length=32)
    version: Literal[1] = 1
    id: Key | None = None
    revision: int = Field(default=1, ge=1)
    adapter: Key | None = None
    capabilities: list[Key] = Field(default_factory=list, max_length=32)
    parameters: list[Parameter] = Field(default_factory=list, max_length=64)
    sources: list[Name | Note] = Field(default_factory=list, max_length=32)
    unknowns: list[Note] = Field(default_factory=list, max_length=32)

    @property
    def actions(self):
        if self.role == "plugin":
            return ["identify", *self.operations]
        if self.role == "scpi":
            return ["identify", *self.queries]
        return [v for v in self.capabilities if v in ACTIONS.get(self.role, [])] + list(self.operations)

    name: Name
    ports: list[Port] = Field(max_length=128)
    note: Note = ""

    @model_validator(mode="after")
    def unique(self):
        import re

        if (
            self.monitor
            and self.monitor.source == "unsupported"
            and (self.operations or "monitor" in self.actions)
        ):
            raise ValueError("Readback required for monitored or reviewed operations")
        if self.monitor and self.monitor.interval_s:
            if (
                self.adapter != "plugin"
                or self.role == "scpi"
                or (self.role == "dt5740") != (self.monitor.source == "acquisition")
            ):
                raise ValueError("Auto monitoring needs a reviewed driver and compatible source")
            if self.monitor.source == "acquisition" and (
                self.monitor.channel_fields
                or set(self.monitor.fields)
                - {"events", "rows", "stage", "seconds", "mean_rate", "event_unit"}
            ):
                raise ValueError("Invalid acquisition fields")
        if self.emergency_stop in ("output_off", "ramp_off") and not (
            self.role == "generator"
            and "burst" in self.actions
            or any(
                op.policy and op.policy.effect == "output" and op.policy.recovery == "off"
                for op in self.operations.values()
            )
        ):
            raise ValueError("Missing supervised output cleanup contract")
        if self.emergency_stop == "ramp_off" and (
            self.role not in ("n14xx", "mhv4") or "hv_off" not in self.actions
        ):
            raise ValueError("Missing HV shutdown")
        if self.emergency_stop == "stop_capture" and (
            self.role not in ("dt5740", "caen_dig2")
            or not {"stop", "capture_events"}.intersection(self.actions)
        ):
            raise ValueError("Missing acquisition stop")
        for key, op in self.operations.items():
            if op.policy and op.policy.lifecycle == "adjust":
                enable = self.operations.get("hv_enable")
                if (
                    key != "hv_adjust"
                    or self.role not in ("n14xx", "mhv4")
                    or not enable
                    or not enable.policy
                    or enable.policy.lifecycle != "maintained"
                    or {a.key: a.type for a in op.parameters if a.required}
                    != dict(channel="integer", voltage_v="number", output_id="text", step="integer")
                    or len(op.parameters) != 4
                ):
                    raise ValueError(
                        "Adjustment requires a maintained HV owner and exact step parameters"
                    )
        if any(op.policy and op.policy.lifecycle == "maintained" for op in self.operations.values()):
            if (
                not self.monitor
                or not self.monitor.interval_s
                or self.monitor.source not in ("settings", "telemetry")
            ):
                raise ValueError("Maintained output requires automatic monitoring")
        if self.adapter == "plugin":
            if self.interface is not None and self.interface not in LEGACY_INTERFACES:
                raise ValueError("Unknown UI interface")
            if self.interface == "scpi" and self.operations:
                raise ValueError("Reserved acquisition or read-only interface")
            if self.interface in ("n14xx", "mhv4", "dt5740", "n1081b") and any(
                not op.policy or op.policy.readback != "verify" for op in self.operations.values()
            ):
                raise ValueError("Explicit verified operations required")
            reserved = {
                "connect",
                "disconnect",
                "identify",
                "status",
                "monitor",
                *(k for ops in ACTIONS.values() for k in ops),
            }
            if (
                not self.driver
                or self.operations.keys() & reserved
                or set(self.capabilities) - set(self.actions)
            ):
                raise ValueError("Missing plugin driver or reserved operation")
        elif self.driver or self.operations or self.interface:
            raise ValueError("Use adapter plugin for a script")
        if self.role == "n14xx":
            if self.id not in N14_MODELS or not self.n14xx:
                raise ValueError("N14xx needs a supported model and specifications")
        elif self.n14xx:
            raise ValueError("N14xx specifications require the family driver")
        if self.idn and self.role != "scpi":
            raise ValueError("idn 仅适用于 SCPI")
        for key, cmd in self.queries.items():
            if (
                self.role != "scpi"
                or key in ("identify", "status", "connect", "disconnect")
                or not re.fullmatch(r":?[A-Za-z][A-Za-z0-9]*(?::[A-Za-z][A-Za-z0-9]*)*\?", cmd)
            ):
                raise ValueError("仅允许单条无参数 SCPI 查询")
        if len({p.key for p in self.parameters}) != len(self.parameters):
            raise ValueError("参数重复")
        if self.capabilities and not self.adapter:
            raise ValueError("动作需要适配器")
        for pins in self.port_groups.values():
            if not pins or len(pins) != len(set(pins)) or set(pins) - {p.name for p in self.ports}:
                raise ValueError("Port group needs unique, existing port names")
        if len({p.name for p in self.ports}) != len(self.ports):
            raise ValueError("端口名重复")
        return self


MONITORS = ("n14xx", "mhv4", "n1081b")
ACTIONS = {
    "plugin": ["identify"],
    **{k: ["identify", "monitor"] for k in MONITORS},
    "dt5740": ["status", "board", "configuration", "start", "stop", "configure"],
    "scope": ["identify", "capture", "capture_frame"],
    "visa_scope": ["identify", "capture_frame"],
    "visa_awg": ["identify", "upload_waveform"],
    "caen_dig2": ["identify", "capture_events"],
    "generator": ["identify", "burst", "upload_waveform"],
}


def pairs(items):
    result = {}
    for k, v in items:
        if k in result:
            raise ValueError("重复字段 " + k)
        result[k] = v
    return result


def read_json(path):
    if path.stat().st_size > 4_000_000:
        raise ValueError("文件过大")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs)


def definition_path(folder, key):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
        raise ValueError("Invalid instrument ID")
    return folder / (key + ".instrument.json")


def file_stamp(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_size > 128000:
        raise ValueError("需要小于 128 KB 的普通文件")
    return s.st_dev, s.st_ino, s.st_ctime_ns, s.st_mtime_ns, s.st_size


def load_definition(path, stamp=None):
    # Live device checks always validate the current file, independent of the index.
    stamp = stamp or file_stamp(path)
    raw = read_json(path)
    model = Instrument.model_validate(raw)
    if raw.get("adapter") == "plugin" and not model.emergency_stop:
        raise ValueError("Missing emergency_stop capability. Declare none if unsupported.")
    if file_stamp(path) != stamp:
        raise ValueError("Definition changed during read")
    if not model.id or path.name != model.id + ".instrument.json":
        raise ValueError("文件名与 id 不匹配")
    if not model.sources or not all(model.sources):
        raise ValueError("缺少来源 sources")
    return model


# Localized interface names for discovery only. Never infer an action or trust from text.
_INTERFACE_NAMES = {
    "scope": "oscilloscope 示波器",
    "visa_scope": "oscilloscope 示波器",
    "generator": "signal generator 信号发生器",
    "visa_awg": "signal generator 信号发生器",
    "dt5740": "digitizer 采集卡",
    "caen_dig2": "digitizer 采集卡",
    "n14xx": "high voltage 高压电源",
    "mhv4": "high voltage 高压电源",
}


def keywords(m):
    terms = [
        m.id,
        m.name,
        m.driver,
        m.role,
        _INTERFACE_NAMES.get(m.role),
        *m.search_terms,
        *m.actions,
        *m.capabilities,
        *(op.label for op in m.operations.values()),
    ]
    if m.idn:
        terms.extend([m.idn.manufacturer, m.idn.model])
    return " ".join(t for t in terms if t).casefold()


@lru_cache(maxsize=4096)
def _indexed(path, stamp):
    model = load_definition(path, stamp)
    return model, keywords(model)


def index_entries(folder, errors):
    for path in sorted(folder.glob("*.instrument.json")):
        try:
            entry = _indexed(path.absolute(), file_stamp(path))
        except Exception as exc:
            errors.append(path.name + " · " + str(exc)[:160])
        else:
            if entry[0] != LEGACY_DETECTOR:
                yield entry


def scan(folder, *, force=False):
    if force:
        _indexed.cache_clear()
    errors = []
    models = {m.id: m.model_copy(deep=True) for m, _ in index_entries(folder, errors)}
    return models, errors


def search_models(folder, query="", offset=0, limit=12):
    if (
        type(offset) is not int
        or offset < 0
        or type(limit) is not int
        or not 1 <= limit <= 50
        or len(query) > 128
    ):
        raise ValueError("Use offset >= 0, limit 1..50, query <= 128 characters")
    terms = query.casefold().split()
    errors, items = [], []
    total = 0
    for m, text in index_entries(folder, errors):
        if not all(term in text for term in terms):
            continue
        if offset <= total < offset + limit:
            items.append(
                dict(id=m.id, name=m.name, interface=m.role, actions=len(m.actions), revision=m.revision)
            )
        total += 1
    return dict(
        items=items,
        total=total,
        next_offset=offset + limit if total > offset + limit else None,
        errors=errors[:3],
        error_count=len(errors),
    )


SEEDS = Path(__file__).with_name("Instruments")
LEGACY_DETECTOR = Instrument.model_validate(read_json(SEEDS.parent / "legacy_detector.json"))
LIBRARY, _errors = scan(SEEDS)
if _errors:
    raise ValueError(_errors)


class Context(Record):
    goal: Note = ""
    valid_event: Note = ""
    limits: Note = ""
    stop: Note = ""


class Node(Record):
    values: dict[Key, float | int | str | bool] = Field(default_factory=dict)

    id: Key
    kind: Key
    name: Name
    x: float = Field(ge=-50000, le=50000)
    y: float = Field(ge=-50000, le=50000)
    note: Note = ""


class DeviceGroup(Record):
    id: Key
    name: Name
    members: list[Key] = Field(min_length=2, max_length=128)
    collapsed: bool = True


class Relation(Record):
    id: Key
    type: Literal["synchronized", "monitor_only", "manual", "note"]
    members: list[Key] = Field(min_length=1, max_length=128)
    name: Name
    note: Note = ""
    clock: Literal["unknown", "common", "independent"] = "unknown"
    trigger: Literal["unknown", "common", "independent"] = "unknown"
    source: Literal["declared"] = "declared"

    @model_validator(mode="after")
    def check(self):
        if self.type == "synchronized":
            if len(self.members) < 2:
                raise ValueError("Select at least two nodes for synchronization")
        elif self.clock != "unknown" or self.trigger != "unknown":
            raise ValueError("Only a sync declaration can specify clock and trigger")
        return self


class Cable(Record):
    bundle: Key | None = Field(default=None, exclude_if=lambda x: x is None)
    logical: Name | None = Field(default=None, exclude_if=lambda x: x is None)
    excluded: bool = Field(default=False, exclude_if=lambda x: not x)
    id: Key
    source: Key
    output: Name
    target: Key
    input: Name
    name: Note = ""
    note: Note = ""


class Layout(Record):
    context: Context = Field(default_factory=Context)
    definitions: dict[Key, Instrument] = Field(default_factory=dict, max_length=128)

    version: Literal[1] = 1
    name: Name = "未命名实验"
    custom: dict[Key, Instrument] = Field(default_factory=dict, max_length=64)
    nodes: list[Node] = Field(default_factory=list, max_length=128)
    cables: list[Cable] = Field(default_factory=list, max_length=4096)
    groups: list[DeviceGroup] = Field(default_factory=list, max_length=64, exclude_if=lambda x: not x)
    relations: list[Relation] = Field(default_factory=list, max_length=256, exclude_if=lambda x: not x)

    @property
    def bundles(self):
        result = {}
        for w in self.cables:
            if w.bundle:
                result.setdefault(w.bundle, []).append(w)
        return result

    @property
    def catalog(self):
        return {"detector": LEGACY_DETECTOR} | LIBRARY | self.custom | self.definitions

    def node(self, key):
        for n in self.nodes:
            if n.id == key:
                return n
        raise ValueError("找不到节点 " + str(key))

    def port(self, key, label):
        for p in self.catalog[self.node(key).kind].ports:
            if p.name == label:
                return p
        raise ValueError("找不到端口 " + str(label))

    @model_validator(mode="after")
    def validate_graph(self):
        if self.custom.keys() & LIBRARY.keys():
            raise ValueError("不能覆盖内置设备")
        nodes = {n.id for n in self.nodes}
        occupied = set()
        for item in self.groups + self.relations:
            members = set(item.members)
            if len(members) != len(item.members) or members - nodes:
                raise ValueError("Invalid or repeated member")
            if isinstance(item, DeviceGroup):
                if occupied & members:
                    raise ValueError("A node can only belong to one visual group")
                occupied.update(members)
        bundles = self.bundles
        if any(len({(w.source, w.target) for w in rows}) != 1 for rows in bundles.values()):
            raise ValueError("A bundle must connect a single pair of nodes")
        ids = [item.id for item in self.nodes + self.cables + self.groups + self.relations] + list(
            bundles
        )
        if len(ids) != len(set(ids)):
            raise ValueError("重复 ID")
        if any(n.kind not in self.catalog for n in self.nodes):
            raise ValueError("未知仪器")
        for key, model in self.definitions.items():
            if model.id != key:
                raise ValueError("仪器快照 id 不匹配")
        for n in self.nodes:
            fields = {p.key: p for p in self.catalog[n.kind].parameters}
            for k, v in n.values.items():
                if k not in fields:
                    raise ValueError("未知参数 " + k)
                fields[k].check(v)
        ports = {n.id: {p.name for p in self.catalog[n.kind].ports} for n in self.nodes}
        for w in self.cables:
            if w.output not in ports.get(w.source, ()) or w.input not in ports.get(w.target, ()):
                raise ValueError(f"Unknown endpoint: {w.source}.{w.output} → {w.target}.{w.input}")
        if len(self.model_dump_json().encode()) > 1_500_000:
            raise ValueError("项目过大")
        return self

    @property
    def warnings(self):
        issues = {}
        used = {}
        ports = {(n.id, p.name): p for n in self.nodes for p in self.catalog[n.kind].ports}
        for w in self.cables:
            a, b = ports[w.source, w.output], ports[w.target, w.input]
            warn = []
            if w.source == w.target:
                warn.append("同一设备回接")
            if (a.direction, b.direction) != ("out", "in"):
                warn.append("端口方向与输出到输入不符")
            if self.node(w.target).kind == "mpr16" and w.input == "BIAS":
                warn.append("MPR-16 偏压上限 ±400 V，请核对探测器限值与极性")
            if a.signal != b.signal:
                warn.append(f"信号类型不匹配 {a.signal} → {b.signal}")
            for end in ((w.source, w.output), (w.target, w.input)):
                used.setdefault(end, []).append(w.id)
            if warn:
                issues[w.id] = warn
        for (uid, port), ids in used.items():
            if len(ids) > 1:
                for key in set(ids):
                    issues.setdefault(key, []).append(f"{uid}.{port} 多线占用")
        return issues

    @property
    def revision(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    def edit(self, op, *, installed=None, **values):
        data = self.model_dump()
        uid = uuid4().hex[:12]
        if op == "add":
            kind = values["kind"]
            if installed is not None and kind not in self.custom and kind not in self.definitions:
                if kind not in installed:
                    raise ValueError("仪器未安装")
                data["definitions"][kind] = installed[kind].model_dump()
            if kind not in self.catalog and kind not in data["definitions"]:
                raise ValueError("请先导入仪器")
            values.setdefault(
                "name",
                data["definitions"][kind]["name"]
                if kind in data["definitions"]
                else self.catalog[kind].name,
            )
            data["nodes"].append(dict(values, id=uid))
        elif op == "context":
            data["context"] = values
        elif op == "parameters":
            uid = values["id"]
            self.node(uid)
            next(n for n in data["nodes"] if n["id"] == uid)["values"] = values["values"]
        elif op == "bundle":
            from .wiring import replace_bundle

            uid = replace_bundle(self, data, uid, **values)
        elif op in ("group", "relation"):
            items = data.setdefault(op + "s", [])
            if "id" in values:
                uid = values.pop("id")
                old = next((v for v in items if v["id"] == uid), None)
                if old is None:
                    raise ValueError("Unknown group or relation")
                old.update(values)
            else:
                items.append(dict(values, id=uid))
        elif op == "wire":
            if "bundle" in values:
                raise ValueError("Use bundle for multi-channel connections")
            data["cables"].append(dict(values, id=uid))
        elif op == "import":
            data["custom"][uid] = values
        elif op == "title":
            data["name"] = values["name"]
        elif op in ("update", "remove"):
            uid = values.pop("id")
            if op == "remove" and uid in self.bundles:
                data["cables"] = [w for w in data["cables"] if w.get("bundle") != uid]
                return Layout.model_validate(data), uid
            for group in ("nodes", "cables", "groups", "relations"):
                obj = next((x for x in data.get(group, []) if x["id"] == uid), None)
                if obj is None:
                    continue
                if op == "remove":
                    data[group].remove(obj)
                    if group == "nodes":
                        data["cables"] = [
                            w for w in data["cables"] if uid not in (w["source"], w["target"])
                        ]
                        for kind in ("groups", "relations"):
                            for row in data.get(kind, []):
                                row["members"] = [k for k in row["members"] if k != uid]
                            data[kind] = [
                                row
                                for row in data.get(kind, [])
                                if len(row["members"])
                                >= (2 if kind == "groups" or row.get("type") == "synchronized" else 1)
                            ]
                else:
                    if set(values) - (
                        {"name", "note", "logical", "excluded"}
                        if group == "cables"
                        else {"name", "note", "x", "y"}
                    ):
                        raise ValueError("只可修改名称、备注或位置")
                    obj.update(values)
                break
            else:
                raise ValueError("未知对象")
        else:
            raise ValueError("不支持的操作")
        return Layout.model_validate(data), uid

    def snapshot(self):
        connected = {k for w in self.cables for k in (w.source, w.target)}
        return dict(
            layout=self.model_dump(),
            warnings=self.warnings,
            revision=self.revision,
            library={k: self.catalog[k].model_dump() for k in sorted({n.kind for n in self.nodes})},
            unconnected=[n.id for n in self.nodes if n.id not in connected],
            physical_wiring_verified=False,
        )
