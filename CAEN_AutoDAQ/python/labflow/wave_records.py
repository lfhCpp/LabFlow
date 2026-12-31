"""Timebase and trace contract shared by LabFlow HDF5 producers and AWG import."""

import hashlib
import math
from pathlib import Path

import numpy as np

from .inputs import read_trace

FORMAT = "labflow.waveform.v1"


def waveform_meta(info, *, dt_s, origin, trace, units, description, **extra):
    if not math.isfinite(dt_s) or dt_s <= 0 or not math.isfinite(origin) or trace not in units:
        raise ValueError("Invalid time axis or trace")
    return dict(
        info,
        waveform_schema=FORMAT,
        dt_s=dt_s,
        sample_rate_hz=1 / dt_s,
        x_origin_s=origin,
        trace=trace,
        unit=units[trace],
        trace_units=units,
        trace_identity=description,
        **extra,
    )


def encode(samples, scaling, fullscale):
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim != 1 or len(x) < 8 or not np.isfinite(x).all() or x.min() == x.max():
        raise ValueError("Need at least eight finite, nonconstant real samples")
    if scaling == "peak":
        x = x / np.max(np.abs(x))
    elif scaling == "span":
        x = 2 * ((x - x.min()) / np.ptp(x)) - 1
    elif scaling != "normalized" or np.max(np.abs(x)) > 1:
        raise ValueError("Normalized samples must be in [-1,1]. Select peak or span explicitly.")
    if not np.isfinite(x).all():
        raise ValueError("Invalid normalization")
    return np.rint((x + 1) * (fullscale / 2)).astype(np.uint16)


def prepare_waveform(request, model, root):
    path = Path(request.path).expanduser().resolve(strict=True)
    if (
        not path.is_file()
        or not path.is_relative_to(Path(root).resolve())
        or path.suffix.lower() not in (".csv", ".h5", ".hdf5")
    ):
        raise ValueError("Choose CSV or HDF5 under the experiment root")
    if path.suffix.lower() == ".csv" and path.stat().st_size > 64000000:
        raise ValueError("CSV exceeds 64 MB")
    data, meta = read_trace(
        path,
        trace=request.trace,
        row=request.row,
        time_column=request.time_column,
        sample_rate_hz=request.sample_rate_hz,
    )
    if data.dtype.kind not in "iuf" or not meta["dt_s"]:
        raise ValueError("Real samples and an explicit timebase required")
    n = request.points or len(data) - request.start
    rigol = model == "dg1000z"
    if n < 8 or n > (16384 if rigol else 1000000) or request.start + n > len(data):
        raise ValueError("Invalid waveform window or instrument capacity")
    x = data[request.start : request.start + n]
    codes = encode(x, request.scaling, 16383 if rigol else 16382)
    return codes, dict(
        source=str(path),
        source_sha256=meta["sha256"],
        trace=request.trace,
        row=request.row,
        start=request.start,
        points=n,
        channel=request.channel,
        scaling=request.scaling,
        timebase_source=meta["timebase_source"],
        source_unit=meta["unit"],
        source_min=float(x.min()),
        source_max=float(x.max()),
        dt_s=meta["dt_s"],
        nominal_repeat_hz=1 / (n * meta["dt_s"]),
        codes_sha256=hashlib.sha256(codes.astype(">u2").tobytes()).hexdigest(),
    )
