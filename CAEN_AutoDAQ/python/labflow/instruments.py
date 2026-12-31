"""Portable instrument capabilities and strict requests. No device access."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Exact supported product families. Never guess a command dialect from the transport.
DIG2 = {
    "dt2740": (64, 16, 125),
    "vx2740": (64, 16, 125),
    "dt2745": (64, 16, 125),
    "vx2745": (64, 16, 125),
    "dt2730": (32, 14, 500),
    "vx2730": (32, 14, 500),
}
VISA = {
    "ds1000z": (("RIGOL TECHNOLOGIES",), r"DS1(?:054|074|104)Z(?:-S| Plus|-S Plus)?"),
    "dg1000z": (("RIGOL TECHNOLOGIES",), r"DG10(?:22|32|62)Z"),
    "infiniivision3000t": (("KEYSIGHT TECHNOLOGIES",), r"(?:DSOX|MSOX)3(?:02|03|05|10)[24]T"),
}
ADAPTERS = {
    "ds1000z": "visa_scope",
    "infiniivision3000t": "visa_scope",
    "dg1000z": "visa_awg",
    **dict.fromkeys(DIG2, "caen_dig2"),
}


def match_visa(vendor, model):
    return next(
        (
            k
            for k, (vendors, pattern) in VISA.items()
            if vendor.strip().upper() in vendors and re.fullmatch(pattern, model)
        ),
        None,
    )


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Frame(Request):
    channels: list[int] = Field(min_length=1, max_length=4)
    fresh: bool = True
    timeout_s: float = Field(default=10, ge=1, le=120)

    @model_validator(mode="after")
    def validate_channels(self):
        if len(set(self.channels)) != len(self.channels) or any(not 1 <= x <= 4 for x in self.channels):
            raise ValueError("Choose unique analog inputs 1–4")
        return self


class Upload(Request):
    path: str = Field(min_length=1, max_length=2048)
    trace: str = Field(default="volts", min_length=1, max_length=128, pattern=r"^[\w .-]+$")
    row: int = Field(default=0, ge=0)
    channel: int = Field(default=1, ge=1, le=2)
    scaling: Literal["normalized", "peak", "span"] = "normalized"
    sample_rate_hz: float | None = Field(default=None, gt=0, le=1e12)
    time_column: str = Field(default="seconds", min_length=1, max_length=128)
    start: int = Field(default=0, ge=0)
    points: int | None = Field(default=None, ge=8, le=1000000)


class Events(Request):
    events: int = Field(default=100, ge=1, le=1000000)
    timeout_s: float = Field(default=30, ge=1, le=3600)
    software_trigger: bool = False


REQUESTS = {"capture_frame": Frame, "upload_waveform": Upload, "capture_events": Events}
