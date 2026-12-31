"""Portable inert panel artwork and read-only bindings. No Qt or driver imports."""

import math
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .topology import Key, Name, Record, read_json

Coord = Annotated[float, Field(ge=0, le=1)]


class Region(Record):
    rect: list[Coord] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def bounds(self):
        x, y, w, h = self.rect
        if not w or not h or x + w > 1 or y + h > 1:
            raise ValueError("Display outside panel")
        return self


class Display(Region):
    source: Literal["channel", "settings", "acquisition", "capture"] = "channel"
    channel: int | None = Field(default=None, ge=0, le=4095)
    field: Name
    unit: Name | None = None
    polarity: Key | None = None
    mode: Literal["number", "text", "count", "flag"] = "number"

    @model_validator(mode="after")
    def coherent(self):
        if (self.source == "channel") != (self.channel is not None):
            raise ValueError("Use channel only for channel readbacks")
        if self.mode != "number" and (self.unit or self.polarity):
            raise ValueError("Units and polarity require a numerical readback")
        if self.field.endswith("_raw") and (not self.unit or self.mode != "number"):
            raise ValueError("Raw readbacks need a unit")
        return self


class Panel(Record):
    waveform: Region | None = None
    format: Literal["labflow.panel.v1"]
    instrument: Key
    side: Literal["front", "back"]
    file: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}\.(png|webp|jpeg|jpg)$")
    points: dict[Name, Annotated[list[Coord], Field(min_length=2, max_length=2)]] = Field(max_length=128)
    displays: list[Display] = Field(default_factory=list, max_length=128)
    max_age_s: int = Field(default=30, ge=1, le=300)
    sources: list[Annotated[str, Field(min_length=1, max_length=1024)]] = Field(
        min_length=1, max_length=16
    )

    @model_validator(mode="after")
    def unique(self):
        if len(set(map(tuple, self.points.values()))) != len(self.points):
            raise ValueError("Duplicate panel hotspots")
        return self


def read_panel(path, kind, side, ports=None):
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ValueError("Panel links are not allowed")
    data = read_json(path)
    if (
        "format" not in data
        and set(data) == {"file", "points"}
        and re.fullmatch(r"[a-f0-9]{64}\.(?:jpg|jpeg|png|webp)", data["file"])
    ):
        data.update(format="labflow.panel.v1", instrument=kind, side=side, sources=["Local"])
    spec = Panel.model_validate(data)
    if (
        spec.instrument != kind
        or spec.side != side
        or (ports is not None and spec.points.keys() - set(ports))
    ):
        raise ValueError("Panel model, side or port mismatch")
    return spec


def display_value(row, binding):
    value = row.get(binding.field)
    if binding.mode == "count":
        return str(len(value)) if isinstance(value, (dict, list)) else None
    if type(value) not in (str, int, float):
        return None
    raw = str(value).strip()
    if not raw or len(raw) > 64:
        return None
    if binding.mode == "text":
        return raw if raw.isprintable() and len(raw) <= 30 else None
    if binding.mode == "flag":
        return {"0": "OFF", "1": "ON", "OFF": "OFF", "ON": "ON"}.get(raw.upper())
    suffix = re.escape(binding.unit or "")
    if not binding.field.endswith("_raw"):
        suffix = "(?:" + suffix + ")?"
    match = re.fullmatch(
        r"([+-]?)([0-9]{1,16}(?:\.[0-9]{1,18})?(?:[Ee][+-]?[0-9]{1,3})?)\s*" + suffix, raw
    )
    if not match:
        return None
    sign, magnitude = match.groups()
    if binding.polarity:
        pol = str(row.get(binding.polarity, "")).strip()
        if pol in ("+", "-"):
            if sign and sign != pol:
                return None
            sign = pol
        if not sign:
            return None
    if not math.isfinite(float(magnitude)):
        return None
    if len(magnitude) > 10 or "e" in magnitude.lower():
        magnitude = format(float(magnitude), ".6g")
    return sign + magnitude + (" " + binding.unit if binding.unit else "")


def current_observation(link):
    if not link or link.get("state") != "ready":
        return None
    obs = link.get("observation")
    if not obs or obs.get("identity") != link.get("identity"):
        return None
    try:
        age = (datetime.now(UTC) - datetime.fromisoformat(obs["at"])).total_seconds()
        if 0 <= age <= link["monitor"]["ttl_s"]:
            return obs
    except (ValueError, KeyError, TypeError, OverflowError):
        pass
    return None


def sample(link, spec, *, capture=False):
    if not link or link.get("instrument") != spec.instrument:
        return "", {}
    if link.get("state") == "busy":
        return "busy", {}
    if link.get("state") != "ready":
        return "", {}
    if not capture and link.get("monitor", {}).get("reason") == "unsupported":
        return "unsupported", {}
    data = (link.get("panel_capture") if capture else link.get("observation") or link.get("last")) or {}
    ttl = spec.max_age_s
    if not capture and link.get("observation"):
        ttl = min(ttl, link.get("monitor", {}).get("ttl_s") or ttl)
    try:
        if not link.get("identity") or data.get("identity") != link["identity"]:
            return "", {}
        stamp = datetime.fromisoformat(data["at"])
        age = (datetime.now(UTC) - stamp).total_seconds()
        if not 0 <= age <= ttl:
            return "stale", {}
        return stamp.astimezone().strftime("%H:%M:%S"), data
    except (KeyError, TypeError, ValueError, OverflowError):
        return "", {}


def readings(link, spec):
    blank = ["—"] * len(spec.displays)
    state, data = sample(link, spec)
    capture_state, captured = sample(link, spec, capture=True)
    if captured:
        data = dict(data, capture=captured["capture"], envelope=captured.get("envelope"))
        if not state or state == "stale":
            state = capture_state
    if not data:
        return state or capture_state, blank
    try:
        settings = data.get("settings", {})
        channels = {}
        if any(b.source == "channel" for b in spec.displays):
            rows = settings["channels"]
            channels = {r["channel"]: r for r in rows if type(r.get("channel")) is int}
            if len(channels) != len(rows):
                return "invalid", blank
        values = []
        for b in spec.displays:
            if b.source == "channel":
                row = channels.get(b.channel, {})
            else:
                row = data.get(b.source, {})
            values.append(display_value(row, b) or "—")
        if data.get("envelope") and spec.waveform:
            return state, values
        if values and all(v == "—" for v in values):
            return "invalid", blank
        if any(
            v == "—"
            for b, v in zip(spec.displays, values, strict=True)
            if b.source in data or b.source == "channel"
        ):
            return "partial", values
        return state, values
    except (AttributeError, KeyError, TypeError, ValueError):
        return "invalid", blank


def seed_panels(root, previous):
    library = Path(__file__).with_name("Panels")
    known = set(previous.get("seeded_panels", []))
    for src in sorted(library.glob("*/*.json")):
        key = src.relative_to(library).as_posix()
        if key in known:
            continue
        folder = root / "Panels" / src.parent.name
        if folder.parent.is_symlink() or folder.is_symlink():
            raise ValueError("Invalid panel folder")
        folder.mkdir(parents=True, exist_ok=True)
        art = read_panel(src, src.parent.name, src.stem).file
        if not (folder / src.name).exists() and not (folder / art).exists():
            for name in (art, src.name):
                with (folder / name).open("xb") as target:
                    target.write((src.parent / name).read_bytes())
        known.add(key)
    return sorted(known)
