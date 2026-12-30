"""Import recorded, single-channel HDF5 record matrices, without calibration or resampling."""

from pathlib import Path

import h5py
import numpy as np
from caen_autodaq.storage import Archive, rows, unique, verify

from .inputs import digest
from .waveform import recorded_period, sample_period


def _snapshot(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _matrix(src, dataset):
    if src.attrs.get("schema") == "caen-autodaq-1":
        raise ValueError("use native archives directly")
    if not isinstance(dataset, str) or not dataset.strip("/"):
        raise ValueError("explicit matrix path required")
    obj = src
    for key in dataset.strip("/").split("/"):
        if not isinstance(obj, h5py.Group) or not isinstance(obj.get(key, getlink=True), h5py.HardLink):
            raise ValueError("matrix must reside in this file")
        obj = obj[key]
        if obj.attrs.get("sim") or obj.attrs.get("simulation"):
            raise ValueError("requires measured data")
    if not isinstance(obj, h5py.Dataset) or obj.ndim != 2 or obj.shape[1] < 2:
        raise ValueError("expected [records, samples] matrix")
    if obj.is_virtual or obj.external:
        raise ValueError("matrix must be self-contained")
    dt = obj.dtype
    if (
        dt.kind not in "iuf"
        or h5py.check_enum_dtype(dt)
        or (dt.kind == "f" and dt.itemsize not in (4, 8))
    ):
        raise ValueError("expected integer, float32 or float64 samples")
    return obj


def import_series(
    path, base, *, dataset, channel, unit, dt_s=None, sample_rate_hz=None, start=0, limit=None
):
    """Seal the selected rows of one measured matrix in a fresh Archive and return its path."""
    if type(channel) is not int or not 0 <= channel <= np.iinfo(np.int64).max:
        raise ValueError("invalid channel")
    if (
        type(start) is not int
        or start < 0
        or (limit is not None and (type(limit) is not int or limit < 1))
    ):
        raise ValueError("expected nonnegative start and positive limit")
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("supply the stored amplitude unit")
    dt_s = sample_period(dt_s=dt_s, sample_rate_hz=sample_rate_hz)
    source = Path(path).expanduser().resolve(strict=True)
    before = _snapshot(source)
    with h5py.File(source, "r") as f:
        if f.attrs.get("sim") or f.attrs.get("simulation"):
            raise ValueError("requires measured data")
        ds = _matrix(f, dataset)
        n, width = ds.shape
        if start >= n:
            raise ValueError("start outside matrix")
        stop = n if limit is None else min(n, start + limit)
        for attrs in (ds.attrs, f.attrs):
            if attrs.get("channel", channel) != channel or attrs.get("unit", unit) != unit:
                raise ValueError("channel or unit conflicts with recorded metadata")
            dt_s = recorded_period(attrs, dt_s)
        meta = dict(
            format="HDF5 matrix",
            source=str(source),
            source_size=before[2],
            source_mtime_ns=before[3],
            source_sha256=digest(source),
            dataset=ds.name,
            source_dtype=ds.dtype.str,
            source_rows=n,
            source_samples=width,
            source_entry_start=start,
            source_entry_stop=stop,
            requested_rows=stop - start,
            trace_identity=f"HDF5 {ds.name} (unclassified)",
            channel=channel,
            unit=unit,
            dt_s=dt_s,
        )
        if "idn" in f.attrs:
            meta["idn"] = str(f.attrs["idn"])
        step = max(1, min(256, (8 << 20) // (width * ds.dtype.itemsize)))
        out = unique(base, "series") / "experiment.h5"
        with Archive(out, meta) as archive:
            for lo in range(start, stop, step):
                batch = ds[lo : min(lo + step, stop)]
                archive.append([dict(channel_id=channel, waveform=x) for x in batch])
            if _snapshot(source) != before:
                raise ValueError("matrix source changed during import")
    info = verify(out)
    if info["rows"] != stop - start or info["state"] != "closed":
        raise ValueError("incomplete series archive")
    return str(out)


def compare(archive, info):
    """Check the sealed series against the original array, including every sample."""
    m = info["metadata"]
    path = Path(m["source"])
    snap = _snapshot(path)
    if digest(path) != m["source_sha256"]:
        raise ValueError("matrix source SHA-256 mismatch")
    with h5py.File(path, "r") as original:
        ds = _matrix(original, m["dataset"])
        start, stop = m["source_entry_start"], m["source_entry_stop"]
        if not (
            ds.shape == (m["source_rows"], m["source_samples"])
            and ds.dtype.str == m["source_dtype"]
            and 0 <= start < stop <= len(ds)
            and stop - start == info["rows"] == m["requested_rows"]
            and info["traces"] == ["waveform"]
        ):
            raise ValueError("matrix origin or interval mismatch")
        for k in range(0, info["rows"], 64):
            batch = ds[start + k : min(stop, start + k + 64)]
            for i, (x, r) in enumerate(zip(batch, rows(archive, k, k + len(batch)), strict=True), k):
                if (
                    r["channel_id"] != m["channel"]
                    or "waveform" not in r
                    or r["waveform"].dtype != ds.dtype.newbyteorder("=")
                    or not np.array_equal(x, r["waveform"])
                ):
                    raise ValueError(f"matrix row mismatch at {start + i}")
    if snap != _snapshot(path):
        raise ValueError("matrix source changed during verification")
