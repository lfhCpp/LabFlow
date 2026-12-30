"""Offscreen Linux GUI regression on a closed, measured CoMPASS archive only."""

import json
import os
import time
from pathlib import Path

import h5py
import numpy as np
import pytest


def test_shaping_clock(monkeypatch):
    """Unit conversions and clock conflicts only. Do not attach a clock to a recorded file."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from caen_autodaq.gui import W
    from caen_autodaq.gui.workbench import Shaping

    app = W.QApplication.instance() or W.QApplication([])
    control = Shaping()
    control.kind.setCurrentIndex(1)
    app.processEvents()
    assert control.units == "us" and control.rc_us.value() == 0.5
    assert control.spec()["cr_us"] == 0.5 and control.spec()["pz_us"] is None
    with pytest.raises(ValueError, match="采样率"):
        control.value()
    control.rate.setText("62.5")
    assert control.value().rc == pytest.approx(31.25)
    assert control.value().cr == pytest.approx(31.25)
    assert "31.25" in control.equivalent.text()
    control.rc_us.setValue(0.4)
    assert control.value().cr == pytest.approx(25)
    control.cr_us.setValue(0.8)
    control.pz_us.setValue(2)
    assert control.value().cr == pytest.approx(50)
    assert control.value().pz == pytest.approx(125)
    control.set_source_clock({"dt_s": 20e-9})
    assert control.rate.text() == "" and control.value().rc == pytest.approx(20)
    control.rate.setText("62.5")
    with pytest.raises(ValueError, match="不一致"):
        control.value()
    control.mode.setCurrentIndex(1)
    assert control.value().rc == 16 and control.value().pz is None
    control.kind.setCurrentIndex(0)
    assert control.value().rise == 32 and control.value().flat == 12
    control.close()


def test_workbench(tmp_path, monkeypatch):
    path = os.getenv("AUTODAQ_REAL_H5")
    if not path:
        pytest.skip("set AUTODAQ_REAL_H5 to an imported CoMPASS archive (>=4096 rows)")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    path = str(Path(path).resolve())
    monkeypatch.chdir(tmp_path)
    from caen_autodaq.gui import W, Window
    from labflow import process

    app = W.QApplication.instance() or W.QApplication([])
    window = Window(path)
    window.show()

    def wait():
        deadline = time.monotonic() + 90
        assert window.job
        while window.job and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert window.job is None, window.log.toPlainText()
        app.processEvents()

    try:
        app.processEvents()
        assert window.dispatch(dict(action="notice", text="<b>start</b>"))["displayed"]
        assert "<b>start</b>" in window.log.toPlainText()
        assert not window.session.state["connected"]
        window.shaping.kind.setCurrentIndex(1)
        assert window.raw.listDataItems() and not window.shaped.listDataItems()
        assert "采样率" in window.foot.text()
        window.shaping.mode.setCurrentIndex(1)
        window.shaping.order.setValue(3)
        window.shaping.pz.setValue(128)
        data = window.raw.listDataItems()[0].getData()[1]
        expected = process(data, window.shaping.value(), pre=window.pre.value())
        np.testing.assert_allclose(window.shaped.listDataItems()[0].getData()[1], expected["shaped"])
        wave = window.waveform
        window.tabs.setCurrentWidget(wave)
        assert wave.shaping.units == "us" and wave.shaping.rc_us.value() == 0.5
        wave.start()
        wait()
        assert not wave.open.isEnabled() and "采样率" in wave.details.text()
        # Reproduce the analysis convention in readTree.C, never edit the raw archive.
        wave.shaping.rate.setText("500")
        wave.row.setValue(13)
        wave.pre.setValue(512)
        wave.start()
        wait()
        assert wave.open.isEnabled() and "0.5 μs" in wave.details.text()
        assert "250" in wave.shaping.equivalent.text()
        assert wave.raw.listDataItems()[0].getData()[0][1] == pytest.approx(0.002)
        if os.getenv("AUTODAQ_US_PNG"):
            window.log.clear()
            app.processEvents()
            assert window.grab().save(os.environ["AUTODAQ_US_PNG"])
        wave.shaping.rate.clear()
        wave.row.setValue(0)
        wave.pre.setValue(window.pre.value())
        wave.shaping.mode.setCurrentIndex(1)
        wave.shaping.order.setValue(3)
        wave.shaping.pz.setValue(128)
        wave.start()
        wait()
        assert wave.open.isEnabled(), window.log.toPlainText()
        with h5py.File(Path(wave.folder) / "waveform.h5") as f:
            np.testing.assert_allclose(f["analysis/shaped"][:], expected["shaped"])
        if os.getenv("AUTODAQ_GUI_PNG"):
            window.log.clear()
            assert window.grab().save(os.environ["AUTODAQ_GUI_PNG"])
        study = window.study
        window.tabs.setCurrentWidget(study)
        p = json.loads(study.editor.toPlainText())
        p.update(train_rows=1400, gap_rows=128, validation_rows=2568, target=500, min_roi_entries=50)
        study.editor.setPlainText(json.dumps(p, ensure_ascii=False, indent=2))
        assert study.launch.isEnabled()
        study.start()
        study.cancel()
        wait()
        assert study.status.text() == "已取消"
        study.start()
        wait()
        assert study.open.isEnabled(), window.log.toPlainText()
        assert Path(study.report).is_file()
        assert "preflight" in study.log.toPlainText()
        if study.next_run.isEnabled():
            first = study.parent_study
            study.next_run.click()
            wait()
            assert study.open.isEnabled(), study.log.toPlainText()
            from labflow.replication import verify_link

            assert verify_link(Path(study.report).parent, first)["parent_verified"]
        study.editor.setPlainText(json.dumps(dict(protocol=p, training=dict(kind="archive", path=path))))
        assert study.launch.isEnabled() and not study.source.isEnabled()
        study.launch.click()
        wait()
        assert study.open.isEnabled(), study.log.toPlainText()
        assert (Path(study.report).parent.parent / "outcome.json").is_file()
        original = os.getenv("AUTODAQ_REAL_STUDY")
        if original:
            study.load_study(original)
            wait()
            assert study.pulse.isEnabled() and study.open.isEnabled(), study.log.toPlainText()
            if os.getenv("AUTODAQ_STUDY_PNG"):
                window.log.clear()
                app.processEvents()
                assert window.grab().save(os.environ["AUTODAQ_STUDY_PNG"])
            study.pulse.click()
            wait()
            assert "前沿可测" in study.status.text(), study.log.toPlainText()
            assert Path(window.report_path).is_file() and study.report != window.report_path
            with (
                h5py.File(Path(window.report_path).parent / "pulses.h5") as f,
                h5py.File(Path(original) / "events.h5") as e,
            ):
                ok = e["validation/reason"][:] == b"accepted"
                np.testing.assert_array_equal(f["event_id"][:], e["validation/event_id"][:][ok])
                np.testing.assert_allclose(f["rise"][:], f["t90"][:] - f["t10"][:])
                assert np.isfinite(f["profile/mean"][:]).all()
        assert not window.session.state["connected"]
    finally:
        window.close()
