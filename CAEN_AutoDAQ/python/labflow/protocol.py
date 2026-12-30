"""Declarative, non-executable research protocol. No implicit instrument writes."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .waveform import Shaper, microseconds, physical_label, rate_hz, recorded_period, sample_period


class Protocol(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    name: str = Field(min_length=1, max_length=120)
    trace: str = Field(min_length=1, max_length=80)
    channel: int = Field(default=0, ge=0)
    board: int | None = None
    probe: int | None = None
    flags_zero: bool = False
    sign: Literal[-1, 1] = 1
    pre: int = Field(ge=32)
    dt_s: float | None = Field(default=None, gt=0)
    unit: str = Field(default="input units", max_length=32)
    rails: list[float] | None = None
    train_rows: int = Field(ge=100, le=1000000)
    gap_rows: int = Field(default=0, ge=0)
    validation_rows: int = Field(ge=100, le=1000000)
    target: int = Field(ge=100)
    thresholds: list[float] = Field(
        default_factory=lambda: [4.0, 5.0, 6.0, 7.0, 8.0], min_length=1, max_length=64
    )
    baseline_crossing_cap: float = Field(default=0.01, ge=0, lt=1)
    min_pulse_retention: float = Field(default=0.95, gt=0, le=1)
    pileup_fraction: float = Field(default=0.16, gt=0, le=1)
    pileup_separation: int = Field(default=64, ge=1)
    max_rms_ratio: float = Field(default=3.0, gt=1)
    roi: list[float]
    bins: int = Field(default=48, ge=16, le=1024)
    min_roi_entries: int = Field(default=100, ge=40)
    blocks: int = Field(default=8, ge=4, le=32)
    reference: dict
    candidates: list[dict] = Field(min_length=1, max_length=64)

    @model_validator(mode="before")
    @classmethod
    def normalize_rate(cls, data):
        # Keep a single canonical timebase in saved protocols and preserve old manifests.
        if isinstance(data, dict) and "sample_rate_hz" in data:
            data = dict(data)
            data["dt_s"] = sample_period(dt_s=data.get("dt_s"), sample_rate_hz=data.pop("sample_rate_hz"))
        return data

    @model_validator(mode="after")
    def validate_plan(self):
        for interval in (self.roi, self.rails):
            if interval is not None and (len(interval) != 2 or interval[0] >= interval[1]):
                raise ValueError("expected increasing bounds")
        if self.thresholds != sorted(set(self.thresholds)) or self.thresholds[0] <= 0:
            raise ValueError("threshold multipliers must increase")
        if self.target > self.validation_rows:
            raise ValueError("target exceeds row budget")
        if self.min_roi_entries > min(self.train_rows, self.target):
            raise ValueError("infeasible ROI statistics")
        if self.roi[0] <= 0:
            raise ValueError("positive ROI required")
        if self.dt_s is None and self.uses_microseconds:
            keys = []
            for spec in self.specs:
                physical = microseconds(spec)
                keys.append(tuple(physical.items()) if physical else Shaper.parse(spec))
        else:
            keys = self.filters
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate filters")
        return self

    @property
    def specs(self):
        return [self.reference, *self.candidates]

    @property
    def uses_microseconds(self):
        return any(microseconds(s) is not None for s in self.specs)

    @property
    def method_labels(self):
        return [
            physical_label(v) if (v := microseconds(s)) else Shaper.parse(s).label for s in self.specs
        ]

    def resolve(self, metadata):
        dt = recorded_period(metadata, self.dt_s)
        if not self.uses_microseconds:
            return self
        if dt is None:
            raise ValueError("μs 成形需要记录的时基或协议中的 sample_rate_hz / dt_s")
        return Protocol.model_validate(dict(self.model_dump(), dt_s=dt))

    @property
    def filters(self):
        return [Shaper.parse(s, dt_s=self.dt_s) for s in self.specs]

    def timebase(self):
        if not self.uses_microseconds:
            return {}
        return {
            "timing": dict(
                dt_s=self.dt_s,
                sample_rate_hz=rate_hz(self.dt_s),
                filters_us=[microseconds(s) for s in self.specs],
            )
        }
