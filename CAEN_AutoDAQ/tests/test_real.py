"""No generated samples. Point the environment at historical data to run file tests."""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import h5py
import numpy as np
import pytest
from caen_autodaq.analysis import analyze, crosstalk
from caen_autodaq.experiments import Session
from caen_autodaq.signal_processing import correct, filter_trace, trapezoid
from caen_autodaq.storage import import_root, inspect, rows, verify


@pytest.fixture(scope="module")
def source():
    path = os.getenv("AUTODAQ_REAL_H5")
    if not path:
        pytest.skip("set AUTODAQ_REAL_H5 to imported single-channel CoMPASS HDF5")
    return path


def test_sdk():
    native = pytest.importorskip("_caen_hw")
    versions = native.versions()
    assert versions["CAENDigitizer"] and versions["CAENComm"]


def test_disconnected():
    s = Session()
    assert not s.status()["connected"]
    with pytest.raises(RuntimeError, match="未连接"):
        s.require()


def test_import_recover(tmp_path):
    import uproot

    path = os.getenv("AUTODAQ_REAL_ROOT")
    if not path:
        pytest.skip("set AUTODAQ_REAL_ROOT to a CoMPASS Data_R file")
    dest = import_root(path, tmp_path, 257)
    with uproot.open(path) as root, h5py.File(dest) as f:
        data = root["Data_R"].arrays(entry_stop=257, library="np")
        restored = rows(f)
        assert len(restored) == 257
        for i, r in enumerate(restored):
            np.testing.assert_array_equal(r["samples"], np.asarray(data["Samples"][i]))
            assert (r["timestamp"], r["energy"], r["probe"]) == (
                data["Timestamp"][i],
                data["Energy"][i],
                data["Probe"][i],
            )
        assert "raw_adc" not in f["waveforms"]
    copy = tmp_path / "recovered.h5"
    verify(dest, copy)
    assert verify(copy)["rows"] == 257
    with h5py.File(copy) as f:
        np.testing.assert_array_equal(rows(f, 256)[0]["samples"], restored[-1]["samples"])


def test_shaping(source):
    from labflow import crpz_rc

    with h5py.File(source) as f:
        x = rows(f, 0, 1)[0]["samples"]
    a = correct(x, 128)
    assert abs(a[:128].mean()) < 1e-10
    for tau in (0, 240):
        ref = a if not tau else a + (1 - np.exp(-1 / tau)) * np.r_[0, np.cumsum(a[:-1])]
        kernel = np.r_[np.ones(32), np.zeros(12), -np.ones(32)] / 32
        np.testing.assert_allclose(
            trapezoid(a, 32, 12, tau), np.convolve(ref, kernel)[: len(a)], atol=1e-7
        )
    for method in ["moving", "savgol", "crrc", "gaussian", "matched"]:
        assert np.isfinite(filter_trace(a, method, 11, a)).all()
    np.testing.assert_array_equal(filter_trace(a, "crrc", 11), crpz_rc(a, cr=11, rc=11, order=1))


def test_report(source, tmp_path):
    out = analyze(source, base=tmp_path, trace="samples", roi=(3100, 4200), bins=64, flags_zero=True)
    assert Path(out["report"]).is_file()
    assert "enc_e_rms" not in out["noise"]
    with h5py.File(out["data"]) as f:
        assert len(f["analysis/height"]) == out["rows"]
        assert f["analysis/spectra/counts"][:].sum() == out["pc"]["entries"]
        peak = out["pc"]["peaks"][0]
        assert peak["resolution_pct"] == pytest.approx(100 * peak["fwhm"] / peak["centroid"])


def test_reject_unverified(source, tmp_path):
    with pytest.raises(ValueError, match="synchronized"):
        crosstalk(source, [0, 1], base=tmp_path)
    assert inspect(source)["traces"] == ["samples"]
    with pytest.raises(ValueError, match="missing trace"):
        analyze(source, base=tmp_path, trace="raw_adc")


def test_recorded(source, tmp_path):
    out = analyze(source, base=tmp_path, trace="energy", roi=(3650, 4800), bins=56, flags_zero=True)
    assert out["recorded"]["peaks"] and "pc" not in out
    with h5py.File(out["data"]) as f:
        assert "pc_trapezoid" not in f["analysis"]


def test_grid(source, tmp_path):
    from caen_autodaq.optimization import scan

    cfg = json.loads((Path(__file__).resolve().parents[1] / "configs/scan.json").read_text())
    out = scan(source, base=tmp_path, **cfg)
    assert out["valid"] > 0 and out["validation"]["n"] > 0
    with h5py.File(source) as f:
        eligible = (f["events/flags"][:] == 0) & (f["events/channel_id"][:] == 0)
        assert out["winner"]["n"] + out["validation"]["n"] == int(eligible.sum())


def test_stdio_and_gui(source, tmp_path, monkeypatch):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from caen_autodaq.gui import W, Window

    app = W.QApplication.instance() or W.QApplication([])
    w = Window(source)
    w.show()
    app.processEvents()
    assert w.bridge and w.raw.listDataItems() and w.shaped.listDataItems()
    w.row.setValue(5)
    assert w.trace.currentText() == "samples"

    async def run():
        env = dict(os.environ, AUTODAQ_PERMISSION="read-only")
        p = StdioServerParameters(
            command=sys.executable, args=["-m", "caen_autodaq", "mcp"], env=env, cwd=tmp_path
        )
        async with stdio_client(p) as (rx, tx), ClientSession(rx, tx) as client:
            await client.initialize()
            names = [t.name for t in (await client.list_tools()).tools]
            assert len(names) == len(set(names)) and {
                "start_acquisition",
                "stop_acquisition",
                "get_acquisition_status",
                "start_study",
                "study_status",
                "cancel_study",
                "waveform_measurement",
                "audit_study",
                "instrument_profiles",
                "inspect_campaign",
                "replicate_study",
                "review_pulses",
                "start_offline_campaign",
                "analyze_noise",
                "generate_report",
            } <= set(names)
            assert (await client.call_tool("start_acquisition", {"seconds": 1})).isError
            info = await client.call_tool("read_events", {"path": source, "count": 2})
            preview = json.loads(info.content[0].text)["events"]
            assert len(preview) == 2 and "samples" not in preview[0] and "timestamp" in preview[0]
            assert json.loads(info.content[0].text)["rows"] == inspect(source)["rows"]
            task = asyncio.create_task(client.call_tool("get_acquisition_status", {}))
            end = time.monotonic() + 8
            while not task.done() and time.monotonic() < end:
                app.processEvents()
                await asyncio.sleep(0.02)
            assert task.done()
            assert not json.loads(task.result().content[0].text)["connected"]
            assert not w.session.status()["active"]
            cfg = json.loads((Path(__file__).parents[1] / "configs/lu-study.json").read_text())
            cfg.update(
                train_rows=1600, validation_rows=2200, gap_rows=128, target=1000, min_roi_entries=40
            )

            async def tool(name, **params):
                reply = await client.call_tool(name, params)
                assert not reply.isError, reply.content
                return json.loads(reply.content[0].text)

            pulse = await tool(
                "waveform_measurement",
                path=source,
                trace="samples",
                pre=512,
                row=13,
                sample_rate_hz=500e6,
            )
            assert pulse["shaper_us"]["shaping_us"] == 0.5 and pulse["shaper"]["rc"] == 250
            job = await tool("start_study", path=source, protocol=cfg)
            deadline = time.monotonic() + 80
            while time.monotonic() < deadline:
                app.processEvents()
                await asyncio.sleep(0.07)
                job = await tool("study_status", job_id=job["job_id"])
                if job["state"] not in ("queued", "running"):
                    break
            assert job["state"] in ("completed", "inconclusive"), job
            assert job["result"]["valid"] == 1000
            for _ in range(8):
                app.processEvents()
                await asyncio.sleep(0.05)
            log = w.log.toPlainText()
            assert log.count("开始离线实验") == 1 and log.count("实验结束") == 1
            assert "筛选与成形" not in log
            assert (await tool("audit_study", folder=job["result"]["folder"]))["ok"]
            assert not w.session.status()["connected"]

    try:
        asyncio.run(run())
    finally:
        w.close()
