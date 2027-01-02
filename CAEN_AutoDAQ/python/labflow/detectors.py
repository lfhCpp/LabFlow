"""Passive detector instances and channel-specific bias constraints. No I/O with devices."""

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .topology import LIBRARY, Key, Name, Note, Record, read_json
from .workspace import save

KINDS = frozenset({"detector_gas", "detector_semiconductor", "detector_scintillator"})
SAFETY = ("polarity", "max_voltage_v", "max_current_ua", "ramp_up_v_s", "ramp_down_v_s", "stable_s")
HV_ROLES = ("n14xx", "mhv4")
FIELDS = {
    "hv_voltage": "max_voltage_v",
    "hv_limit": "max_voltage_v",
    "hv_current": "max_current_ua",
    "hv_ramp_up": "ramp_up_v_s",
    "hv_ramp_down": "ramp_down_v_s",
}


class Instance(Record):
    version: Literal[1] = 1
    kind: Key
    name: Name
    values: dict[Key, float | int | str | bool] = Field(default_factory=dict, max_length=64)
    note: Note = ""

    @model_validator(mode="after")
    def validate_instance(self):
        if self.kind not in KINDS:
            raise ValueError("Unknown detector family")
        fields = {p.key: p for p in LIBRARY[self.kind].parameters}
        for k, v in self.values.items():
            if k not in fields:
                raise ValueError("Unknown detector field " + k)
            fields[k].check(v)
            if k in SAFETY[1:] and v <= 0:
                raise ValueError(k + " must be positive")
        if self.values.get("working_v", 0) > self.values.get("max_voltage_v", float("inf")):
            raise ValueError("工作电压超过上限 / Working bias exceeds limit")
        return self


def location(root, name):
    if not root:
        raise ValueError("Select experiment root")
    if (
        not name
        or name.strip() != name
        or any(c in name for c in "/\\\0")
        or name in (".", "..")
        or len(name) > 64
    ):
        raise ValueError("Invalid instance name")
    folder = Path(root) / "Detectors"
    path = folder / (name + ".json")
    if folder.is_symlink() or path.is_symlink():
        raise ValueError("Symlinks are not supported")
    return path


def store(root, instance, replace=False):
    path = location(root, instance.name)
    path.parent.mkdir(exist_ok=True)
    if path.exists() and not replace:
        raise FileExistsError(path)
    save(path, instance.model_dump())


def load(root, name, kind=None):
    path = location(root, name)
    if not path.is_file() or path.stat().st_size > 131072:
        raise ValueError("Invalid detector instance file")
    try:
        obj = Instance.model_validate(read_json(path))
    except ValueError:
        raise ValueError("Invalid detector instance") from None
    if kind and obj.kind != kind:
        raise ValueError("探测器类型不匹配 / Detector family mismatch")
    return obj


def presets(root, name="", query="", offset=0, limit=12):
    if not root:
        raise ValueError("Select workspace")
    if name:
        obj = load(root, name)
        return dict(
            scope="preset_only",
            instance=obj.model_dump(),
            units={p.key: p.unit for p in LIBRARY[obj.kind].parameters if p.unit},
        )
    if not 1 <= limit <= 50 or offset < 0 or len(query) > 128:
        raise ValueError("Invalid detector page")
    folder = Path(root) / "Detectors"
    if folder.is_symlink():
        raise ValueError("Unexpected detector library symlink")
    names = sorted(
        p.stem
        for p in folder.glob("*.json")
        if not p.is_symlink()
        and p.is_file()
        and len(p.stem) <= 64
        and query.casefold() in p.stem.casefold()
    )
    end = offset + limit
    return dict(
        scope="preset_only",
        names=names[offset:end],
        total=len(names),
        next_offset=end if end < len(names) else None,
    )


def requirements(node):
    data = Instance(kind=node.kind, name=node.name, values=node.values, note=node.note)
    missing = [k for k in SAFETY if k not in data.values]
    if missing:
        raise PermissionError(node.name + " · 缺少保护参数 / Missing limits: " + ", ".join(missing))
    return {k: data.values[k] for k in SAFETY}


def connections(graph, uid, channel):
    return [
        c
        for c in graph.cables
        if (uid, "HV" + str(channel)) in ((c.source, c.output), (c.target, c.input))
    ]


def channel_guard(graph, uid, ch):
    wires = connections(graph, uid, ch)
    if len(wires) != 1:
        raise PermissionError(f"HV{ch} · 需唯一直接接线 / One direct detector connection required")
    wire = wires[0]
    node = graph.node(wire.target)
    if (
        wire.source != uid
        or wire.input != "HV"
        or wire.excluded
        or node.kind not in KINDS
        or wire.id in graph.warnings
        or graph.catalog[node.kind] != LIBRARY[node.kind]
    ):
        raise PermissionError(f"HV{ch} · 探测器接线或定义待核对 / Verify detector wiring and definition")
    return dict(
        id=node.id,
        name=node.name,
        kind=node.kind,
        subtype=node.values.get("subtype"),
        **requirements(node),
    )


def summary(graph):
    result = {}
    for n in graph.nodes:
        if n.kind not in KINDS and n.kind != "detector":
            continue
        links = [
            dict(source=w.source, port=w.output, excluded=w.excluded)
            for w in graph.cables
            if w.target == n.id and w.input == "HV"
        ]
        try:
            requirements(n)
            error = None
        except (PermissionError, ValueError) as e:
            error = str(e)[:300]
        result[n.id] = dict(
            hv=links,
            missing_limits=[k for k in SAFETY if k not in n.values],
            legacy=n.kind == "detector",
            parameter_error=error,
            units={f.key: f.unit for f in graph.catalog[n.kind].parameters if f.unit},
        )
    return result


def guarded(role, action):
    return role in HV_ROLES and action.startswith("hv_") and action not in ("hv_off", "hv_settings")


def constraints(graph, uid, action, params, *, automatic=True):
    # Preserve manual, supervised operation on benches with no detector.
    if not any(n.kind in KINDS or n.kind == "detector" for n in graph.nodes):
        if action == "hv_adjust" or (automatic and action in ("hv_hold", "hv_enable")):
            raise PermissionError("自动加压需直接连接探测器 / Automatic bias requires a wired detector")
        return {}
    if action == "hv_ramp":
        channels = [ch for ch in range(4) if connections(graph, uid, ch)]
        if not channels:
            raise PermissionError("No wired detector on this supply")
    else:
        channels = [params["channel"]]
    limits = {str(ch): channel_guard(graph, uid, ch) for ch in channels}
    for lim in limits.values():
        if action == "hv_adjust":
            ok = 0 < params["voltage_v"] <= lim["max_voltage_v"]
        elif action in FIELDS:
            ok = params["value"] <= lim[FIELDS[action]]
        elif action == "hv_ramp":
            ok = params["speed"] <= min(lim["ramp_up_v_s"], lim["ramp_down_v_s"])
        elif action in ("hv_hold", "hv_enable"):
            ok = (
                params["voltage_v"] <= lim["max_voltage_v"]
                and params["current_ua"] <= lim["max_current_ua"]
                and params.get("stable_s", params["seconds"]) >= lim["stable_s"]
                and (action != "hv_enable" or params["seconds"] > params["stable_s"])
            )
        else:
            raise PermissionError("Unsupported detector bias action")
        if not ok:
            raise PermissionError(
                lim["name"] + " · 超出电压、电流、速率或稳定时间限制 / Detector limit violation"
            )
    return limits


def restrict(profile, limits):
    narrowed = dict(profile.bias_limits)
    for ch, lim in limits.items():
        original = narrowed.get(ch)
        if not original or original.polarity != lim["polarity"]:
            raise PermissionError("核对设备限值和极性 / Check channel profile and polarity")
        narrowed[ch] = original.model_copy(
            update=dict(
                voltage_v=min(original.voltage_v, lim["max_voltage_v"]),
                current_ua=min(original.current_ua, lim["max_current_ua"]),
            )
        )
    return profile.model_copy(update=dict(bias_limits=narrowed))


def check_readback(action, params, limits, before):
    if not limits or action not in ("hv_enable", "hv_hold"):
        return
    lim = limits[str(params["channel"])]
    if "RUP" in before:
        up, down, polarity, v, i = (before[k] for k in ("RUP", "RDW", "POL", "VSET", "ISET"))
    else:
        up = down = before["speed"]
        polarity, v, i = before["polarity"], before["preset_v"], before["current_ua"]
        if before["limit_v"] > lim["max_voltage_v"]:
            raise PermissionError("MHV-4 voltage limit exceeds detector rating")
    if not (
        0 < up <= lim["ramp_up_v_s"]
        and 0 < down <= lim["ramp_down_v_s"]
        and polarity == lim["polarity"]
        and 0 < v <= lim["max_voltage_v"]
        and 0 < i <= lim["max_current_ua"]
        and v == params["voltage_v"]
        and i == params["current_ua"]
    ):
        raise PermissionError(
            "探测器保护回读不符 / Check detector bias, current, polarity and both ramps"
        )
