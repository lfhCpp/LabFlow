"""Time-constant conversions and regression on original measured samples only."""

import json
import os
from pathlib import Path

import h5py
import numpy as np
import pytest
from labflow import Shaper, crpz_rc, sample_period
from labflow.inputs import measure, read_trace
from labflow.protocol import Protocol
from labflow.waveform import recorded_period


@pytest.mark.parametrize("rate,points", [(50e6, 25), (62.5e6, 31.25), (500e6, 250)])
def test_physical_defaults(rate, points):
    s = Shaper.parse({"kind": "crrc"}, sample_rate_hz=rate)
    assert s.cr == s.rc == points and s.order == 4 and s.pz is None
    assert s.spec_us()["shaping_us"] == 0.5 and "0.5 μs" in s.label
    assert s == Shaper.from_us(dt_s=1 / rate)
    assert s == Shaper.parse(s.spec())
    separate = Shaper.from_us(sample_rate_hz=rate, cr_us=1.0, pz_us=4.0)
    assert (separate.cr, separate.rc, separate.pz) == (2 * points, points, 8 * points)


def test_avoid_silent_timebase_guesses():
    with pytest.raises(ValueError, match="采样率"):
        Shaper.parse({"kind": "crrc", "shaping_us": 0.5})
    with pytest.raises(ValueError, match="fields"):
        Shaper.parse({"kind": "crrc", "cr": 32, "shaping_us": 0.5}, sample_rate_hz=50e6)
    with pytest.raises(ValueError, match="conflicts"):
        sample_period(dt_s=16e-9, sample_rate_hz=50e6)
    with pytest.raises(ValueError, match="mismatch"):
        recorded_period({"sample_rate_hz": 62.5e6}, 20e-9)
    for bad in [0, -1, False, float("nan"), float("inf"), "0.5"]:
        with pytest.raises(ValueError):
            Shaper.from_us(shaping_us=bad, sample_rate_hz=50e6)
        with pytest.raises(ValueError):
            sample_period(sample_rate_hz=bad)


def test_deferred_clock_and_duplicate():
    spec = json.loads((Path(__file__).parents[1] / "configs/lu-0.5us.json").read_text())
    explicit = Protocol.model_validate(spec)
    assert explicit.timebase()["timing"]["sample_rate_hz"] == 500e6
    spec.pop("sample_rate_hz")
    plan = Protocol.model_validate(spec)
    assert "0.5 μs" in plan.method_labels[1]
    with pytest.raises(ValueError, match="sample_rate_hz"):
        plan.resolve({})
    assert plan.resolve({"sample_rate_hz": 500e6}) == explicit
    assert plan.resolve({"dt_s": 16e-9}).filters[1].rc == 31.25
    spec["candidates"].append(dict(kind="crrc", cr=25, rc=25))
    with pytest.raises(ValueError, match="duplicate"):
        Protocol.model_validate(spec).resolve({"dt_s": 20e-9})


def test_measured_stages_and_provenance(tmp_path):
    source = os.getenv("AUTODAQ_REAL_H5")
    if not source:
        pytest.skip("needs the measured CoMPASS file")
    x, meta = read_trace(source, trace="samples", row=13)
    assert meta["sample_rate_hz"] is None
    with pytest.raises(ValueError, match="采样率"):
        measure(source, trace="samples", row=13, pre=512, base=tmp_path)
    z = x - x[:512].mean()
    # Compare equivalent DSP parameterizations, without claiming a measured clock.
    a = crpz_rc(z, sample_rate_hz=62.5e6, stages=True)
    b = crpz_rc(z, cr=0.5, rc=0.5, dt=0.016, stages=True)
    for left, right in zip(a, b, strict=True):
        np.testing.assert_allclose(left, right, atol=1e-10)
    with pytest.raises(ValueError, match="mix"):
        crpz_rc(z, rc=25, cr=25, shaping_us=0.5)
    # Check the historical readTree.C analysis convention separately from archive metadata.
    out = measure(source, trace="samples", row=13, pre=512, base=tmp_path, sample_rate_hz=500e6)
    assert out["timebase_source"] == "provided"
    assert out["shaper_us"]["shaping_us"] == 0.5 and out["shaper"]["rc"] == 250
    with h5py.File(Path(out["output"]) / "waveform.h5") as f:
        assert json.loads(f.attrs["metadata"])["sample_rate_hz"] == 500e6
        np.testing.assert_allclose(f["analysis/shaped"][:], crpz_rc(z, cr=250, rc=250))
