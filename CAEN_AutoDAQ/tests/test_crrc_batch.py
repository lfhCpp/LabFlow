"""Regression on recorded waveforms only. Clock values below test conversion, not device identity."""

import json
import os
from pathlib import Path

import h5py
import numpy as np
import pytest
from caen_autodaq.analysis import analyze, batch
from caen_autodaq.storage import rows
from labflow import Shaper, process


@pytest.fixture(scope="module")
def source():
    path = os.environ.get("AUTODAQ_REAL_H5")
    if not path:
        pytest.skip("requires historical CoMPASS import")
    return path


def test_batch_clock(source, tmp_path):
    params = dict(
        trace="samples",
        pre=512,
        limit=70,
        shaper=dict(kind="crrc", shaping_us=0.5, order=4),
        save_traces=True,
        base=tmp_path,
    )
    with pytest.raises(ValueError):
        analyze(source, **params)
    with pytest.raises(ValueError):
        analyze(source, **params, fs=50e6, sample_rate_hz=62.5e6)
    with pytest.raises(ValueError):
        analyze(source, **params, rise=16, sample_rate_hz=62.5e6)
    report = batch([str(tmp_path / "<missing>.h5"), source], **params, sample_rate_hz=62.5e6)
    result = report["results"][1]
    page = Path(report["report"]).read_text()
    assert "&lt;missing&gt;" in page and "<missing>" not in page and "处理失败 1 个" in page
    assert Path(result["report"]).parent.name in page and "62.5 MS/s" in page
    assert "相对峰宽" in Path(result["report"]).read_text()
    assert "error" not in result, result
    assert result["shaping"]["samples"]["rc"] == 31.25 and result["shaping"]["clock_source"] == "provided"
    with h5py.File(source, "r") as raw, h5py.File(result["data"], "r") as out:
        g = out["analysis"]
        wave = np.stack([v["samples"] for v in rows(raw, 0, 70)])
        expected = process(wave, Shaper.parse(params["shaper"], sample_rate_hz=62.5e6), pre=512)
        np.testing.assert_allclose(g["pc_crrc"][:], expected["shaped"], rtol=1e-12, atol=1e-12)
        np.testing.assert_array_equal(g["height"][:], expected["height"])
        assert "pc_trapezoid" not in g
        assert json.loads(g.attrs["summary"])["noise"]["unit"] == "Hz"
    assert Path(result["report"]).is_file()


def test_scalar_and_legacy(source, tmp_path):
    with pytest.raises(ValueError):
        analyze(source, trace="energy", base=tmp_path, shaper={"kind": "crrc"})
    legacy = analyze(source, base=tmp_path, trace="samples", limit=75, save_traces=True)
    assert legacy["shaping"]["clock_source"] == "unknown"
    with h5py.File(legacy["data"]) as out:
        assert "analysis/pc_trapezoid" in out and "analysis/pc_crrc" not in out


def test_display_history(source):
    from labflow.preview import Preview

    display = Preview()
    method = Shaper.from_us(dt_s=2e-9, shaping_us=0.5)
    with h5py.File(source) as f:
        block = rows(f, 0, 20)
        more = rows(f, 20, 39)
    args = (0, "samples", 512, 1, method)
    assert display.add(source, 10, block, *args)
    assert not display.add(source, 10, block, *args)
    assert display.add(source, 12, more, *args)
    snapshot = display.snapshot(source, 250)
    traces = np.stack([r["samples"] for r in block + more if r["channel_id"] == 0])
    expected = process(traces, method, pre=512)
    assert snapshot["spectrum"]["entries"] == len(traces)
    assert snapshot["shaper_us"]["shaping_us"] == pytest.approx(0.5)
    np.testing.assert_array_equal(
        snapshot["spectrum"]["counts"], np.histogram(expected["height"], bins=160)[0]
    )
    cropped = snapshot["waveform"]
    start = cropped["start"]
    np.testing.assert_allclose(cropped["shaped"], expected["shaped"][-1, start : start + 250])
    np.testing.assert_array_equal(cropped["raw"], traces[-1, start : start + 250])
    assert not display.snapshot("different")["available"]
    assert "waveform" not in display.snapshot(source)
    with pytest.raises(ValueError):
        display.snapshot(source, 8193)
    assert display.add(source, 13, more, *args[:-1], Shaper(kind="trapezoid"))
    assert len(display.heights) == sum(r["channel_id"] == 0 for r in more)
    display.reset()
    assert not display.snapshot(source)["available"]


def test_stored_repetition(source):
    from labflow.readiness import describe
    from labflow.sampling import paired_samples

    info = describe(source)["traces"]["samples"]["sampling"]
    with h5py.File(source) as f:
        samples = [r["samples"] for r in rows(f, 0, 12)]
    assert info == paired_samples(samples)
    assert info["tested"] == 12 and info["repeated"] == 12 and info["warning"]
    assert not paired_samples([x[::2] for x in samples])["warning"]
