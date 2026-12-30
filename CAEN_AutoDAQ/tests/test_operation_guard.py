"""Only exercise the durable local file protocol, without instruments or measurement data."""

import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from labflow.operation_guard import acknowledge, location, pending, protect, require_clear


def test_exclusive_and_confirmed(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    with protect("document", "review", "file test", tmp_path) as finish:
        assert not pending()
        with pytest.raises(PermissionError):
            require_clear("document", "review")
        with pytest.raises(PermissionError):
            with protect("document", "review", "file test", tmp_path):
                pytest.fail("duplicate operation")
        finish()
    require_clear("document", "review")
    assert not list(location().iterdir())


def test_abrupt_exit(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    code = """import os,signal
from labflow.operation_guard import protect
with protect("document","report","test",os.getcwd()):
    os.kill(os.getpid(),signal.SIGKILL)
"""
    proc = subprocess.run([sys.executable, "-c", code], timeout=20)
    assert proc.returncode == -signal.SIGKILL
    (item,) = pending()
    with pytest.raises(ValueError):
        acknowledge(item, "wrong", "test")
    with pytest.raises(RuntimeError):
        acknowledge(dict(item, sha256=""), "report", "test")
    assert pending() == [item]
    note = acknowledge(item, "report", "仅验证文件锁")
    assert json.loads(Path(note).read_text())["record"] == item and not pending()
    with pytest.raises(RuntimeError):
        acknowledge(item, "report", "test")
    assert not list(location().glob("Pending-*"))


def test_unconfirmed_exception(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(InterruptedError):
        with protect("document", "report", "test", tmp_path):
            raise InterruptedError
    assert pending()[0]["serial"] == "report"


def test_guard_review_desktop(tmp_path, monkeypatch):
    from caen_autodaq.gui import C, W, Window

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = W.QApplication.instance() or W.QApplication([])
    win = Window()
    with protect("document", "report", "test", tmp_path):
        pass
    win.tick()
    state = win.dispatch(dict(action="task_state"))
    assert state["unconfirmed"] == pending() and state["service_error"]
    assert "待核对" in win.link.text()
    with pytest.raises(RuntimeError):
        win.finishable()

    def cancel():
        app.activeModalWidget().reject()

    C.QTimer.singleShot(50, cancel)
    win.canvas.tasks.review_devices()
    assert pending()

    def approve():
        dialog = app.activeModalWidget()
        dialog.findChild(W.QLineEdit).setText("report")
        dialog.findChild(W.QPlainTextEdit).setPlainText("仅文件锁测试")
        dialog.accept()

    C.QTimer.singleShot(60, approve)
    win.canvas.tasks.review_devices()
    win.tick()
    assert not win.service_error and not pending()
    win.finishable()
    assert win.close()
