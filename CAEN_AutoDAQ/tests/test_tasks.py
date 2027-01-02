import os
from pathlib import Path
from uuid import uuid4

import h5py
import jsonschema
import pytest
from caen_autodaq.devices.observe import summarize
from caen_autodaq.devices.permit import Limits
from labflow.desktop_chat import marker, url
from labflow.journal import Journal
from labflow.topology import Layout, read_json
from labflow.workspace import Workspace, save


def test_budget():
    caps = Limits(minutes=5, seconds=15, targets=100, starts=3)
    caps.check(dict(seconds=2, target_events=100), 100, 3)
    for bad in (
        dict(seconds=10, target_events=101),
        dict(seconds=16, target_events=50),
        dict(seconds=1, target_events=True),
        dict(seconds=2),
        dict(seconds=1, target_events=10, threshold=3),
    ):
        with pytest.raises((PermissionError, ValueError)):
            caps.check(bad, 100, 300)
    with pytest.raises(PermissionError):
        caps.check(dict(seconds=10, target_events=2), 100, 5)


def test_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    s = Workspace()
    s.select(tmp_path / "lab")
    g = Layout(name="联调记录")
    file = tmp_path / "graph.json"
    save(file, g.model_dump())
    j = s.journal
    folder = j.ensure(s, g.model_dump(), file)
    assert marker(j.meta["id"]) in url(folder, j.meta)
    key = str(uuid4())
    j.bind(key)
    assert url(folder, j.meta) == "codex://threads/" + key
    j.append("MEMORY.md", "仅离线检查")
    r = s.start(dict(layout=g.model_dump()), "检查目录", "打开\n记录")
    assert s.update(r["id"], "完成检查", step=0, step_status="completed")["progress"] == 50
    s.update(r["id"], "暂停", state="paused")
    with pytest.raises(ValueError):
        s.update(r["id"], "推进", progress=88)
    s.update(r["id"], "停止", state="cancelled")
    jsonschema.validate(s.last, read_json(Path(__file__).parents[1] / "docs/run.schema.json"))
    j2 = Journal()
    j2.find(s.path, file)
    assert j2.meta["thread"] == key and j2.latest["state"] == "cancelled"
    assert "仅离线检查" in j2.snapshot(True)["MEMORY.md"]
    j3 = Journal()
    assert j3.ensure(s, g.model_dump(), tmp_path / "other.json") != folder
    with pytest.raises(ValueError):
        j3.bind(key)


def test_archived_probe_statistics():
    if not os.getenv("AUTODAQ_REAL_H5"):
        pytest.skip("需要只读实测归档")
    with h5py.File(os.environ["AUTODAQ_REAL_H5"]) as f:
        wf = f["waveforms/samples"]
        rows = []
        for i in range(8):
            off = int(wf["offset"][i])
            rows.append(
                dict(
                    channel_id=int(f["events/channel_id"][i]),
                    samples=wf["values"][off : off + int(wf["length"][i])],
                )
            )
        data = summarize(rows, rows[0]["channel_id"], 64, 1, 32, "samples", 100)
        assert data["waveform"]["samples"] == rows[-1]["samples"][:100].tolist()
        assert sum(data["spectrum"]["counts"]) == data["spectrum"]["entries"] == len(rows)
        assert not data["spectrum"]["calibrated"]


def test_task_panel(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from caen_autodaq.gui import W, Window

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.select_root(tmp_path / "lab")
    w.show()
    app.processEvents()
    panel = w.canvas.tasks
    assert panel.isHidden()
    panel.toggle_button.click()
    assert panel.isVisible()
    app.processEvents()
    assert panel.isWindow() and not panel.isModal()
    assert not panel.list.isVisible()
    assert panel.chat_action.text()
    panel.close()
    assert panel.isHidden()
    panel.toggle_button.click()
    assert not w.canvas.canvas_tools.isVisible()
    rows = [b for b in w.canvas.view.welcome.findChildren(W.QPushButton, "startRow") if b.isVisible()]
    assert len(rows) == 3
    assert len({b.findChildren(W.QLabel)[1].x() for b in rows}) == 1
    assert min(b.height() for b in rows) >= 36
    assert rows[-1].menu() is not None
    assert panel.tabs.currentWidget() is panel.info
    assert panel.tabs.count() == 3
    panel.tabs.setCurrentWidget(panel.history_page)
    assert panel.empty.isVisible()
    panel.tabs.setCurrentWidget(panel.info)
    panel.fields["goal"].insertPlainText("离线联调")
    assert panel.save_info.isEnabled()
    panel.save_info.click()
    assert w.canvas.graph.context.goal == "离线联调"
    assert not panel.save_info.isEnabled()
    w.canvas.dirty = False
    panel.prepare()
    w.space.start(w.canvas.snapshot(), "离线联调", "编辑\n归档")
    w.sync()
    assert panel.list.isVisible() and panel.list.count() == 2
    panel.close()
    assert w.space.run["state"] == "running"
    w.dispatch(
        dict(action="update_progress", run_id=w.space.run["id"], progress=25, message="正在整理记录")
    )
    w.sync()
    assert "25%" in panel.toggle_button.text()
    assert "正在整理记录" in w.canvas.activity.text() or "正在整理记录" in w.canvas.activity.toolTip()
    panel.toggle_button.click()
    assert panel.tabs.currentWidget() is panel.current
    assert panel.fields["goal"].isReadOnly()
    assert "正在整理记录" in panel.status.text()
    assert w.emergency.isVisible()
    panel.control("pause")
    with pytest.raises(PermissionError):
        w.dispatch(dict(action="start", seconds=1))
    panel.control("resume")
    assert panel.control("stop")["state"] == "cancelled"
    w.sync()
    panel.tabs.setCurrentWidget(panel.history_page)
    assert panel.records.topLevelItemCount() == 1
    assert panel.records.topLevelItem(0).text(2) == "离线联调"
    opened = []
    monkeypatch.setattr(w, "open_directory", opened.append)
    panel.open_report.click()
    assert len(opened) == 1 and opened[0].startswith(w.space.last["directory"])
    assert not panel.fields["goal"].isReadOnly()
    assert w.close()
