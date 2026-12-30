"""Lossless re-layout of real archived CoMPASS rows. Never synthesize a detector trace."""

import hashlib
import os

import h5py
import numpy as np
import pytest
from caen_autodaq.storage import rows, verify
from labflow.inputs import read_trace
from labflow.series import import_series


@pytest.fixture(scope="module")
def measured():
    path = os.getenv("AUTODAQ_REAL_H5")
    if not path:
        pytest.skip("requires AUTODAQ_REAL_H5 pointing to recorded CoMPASS waveforms")
    with h5py.File(path, "r") as f:
        data = rows(f, 0, 260, {"samples", "channel_id"})
    ch = data[0]["channel_id"]
    traces = [r["samples"] for r in data if r["channel_id"] == ch and "samples" in r]
    if len(traces) < 4:
        pytest.skip("requires at least four recorded traces on one channel")
    return ch, np.stack(traces)


@pytest.mark.parametrize("dtype", [None, ">f4", "<f8"])
def test_roundtrip(tmp_path, measured, dtype):
    channel, x = measured
    if dtype:
        cast = x.astype(dtype)
        np.testing.assert_array_equal(cast.astype(x.dtype), x)
        x = cast
    path = tmp_path / "matrix.h5"
    with h5py.File(path, "x") as f:
        f["records/samples"] = x
        f.attrs["channel"] = channel
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    out = import_series(
        path,
        tmp_path,
        dataset="records/samples",
        channel=channel,
        unit="stored samples",
        start=1,
        limit=len(x) - 2,
    )
    assert hashlib.sha256(path.read_bytes()).hexdigest() == sha
    info = verify(out, check_source=True)
    assert info["source_verified"]
    assert info["integrity"] == "datasets-sha256-1" and info["state"] == "closed"
    assert info["rows"] == len(x) - 2 and info["traces"] == ["waveform"]
    meta = info["metadata"]
    assert meta["source_sha256"] == sha and meta["dataset"] == "/records/samples"
    assert meta["source_dtype"] == x.dtype.str and meta["dt_s"] is None
    assert (meta["source_entry_start"], meta["source_entry_stop"]) == (1, len(x) - 1)
    with h5py.File(out, "r") as f:
        archive = rows(f)
        assert all(r["channel_id"] == channel for r in archive)
        values = np.stack([r["waveform"] for r in archive])
        assert values.dtype == x.dtype.newbyteorder("=")
        np.testing.assert_array_equal(values, x[1:-1])
    first, m = read_trace(out, trace="waveform", channel=channel)
    assert m["unit"] == "stored samples" and m["dt_s"] is None
    np.testing.assert_array_equal(first, x[1])
    with h5py.File(path, "r+") as f:
        f.attrs["unit"] = "stored samples"
    with pytest.raises(ValueError, match="SHA-256"):
        verify(out, check_source=True)


def test_invalid_selection(tmp_path, measured):
    channel, x = measured
    path = tmp_path / "matrix.h5"
    with h5py.File(path, "x") as f:
        f["matrix"] = x
        f["single"] = x[0]
    for params in (
        {"dataset": "single"},
        {"dataset": "absent"},
        {"start": len(x)},
        {"limit": 0},
        {"unit": ""},
    ):
        options = dict(dataset="matrix", channel=channel, unit="stored samples")
        with pytest.raises(ValueError):
            import_series(path, tmp_path, **(options | params))
    assert not list(tmp_path.glob("series_*"))
