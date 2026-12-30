"""Use only historical CoMPASS rows or existing project documents in disposable run directories."""

import os
import shutil
import time
from pathlib import Path

import h5py
import jsonschema
import pytest
from caen_autodaq.storage import import_root
from labflow.evidence import audit_run
from labflow.raw_inventory import inventory
from labflow.topology import Layout, read_json
from labflow.workspace import Workspace


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    space = Workspace()
    space.select(tmp_path / "root")
    record = space.start(dict(layout=Layout().model_dump()), "归档检查", "历史复算")
    yield space, Path(record["directory"])
    space.raw_tracker.close()


@pytest.fixture
def recorded(tmp_path):
    file = os.getenv("AUTODAQ_REAL_ROOT")
    if not file:
        pytest.skip("set AUTODAQ_REAL_ROOT to recorded CoMPASS Data_R")
    return Path(import_root(file, tmp_path / "source", limit=60))


def collect(space):
    tracker = space.raw_tracker
    tracker.poll(space.run, True, True)
    deadline = time.monotonic() + 30
    while tracker.progress.get("state") == "checking" and time.monotonic() < deadline:
        time.sleep(0.02)
        tracker.poll(space.run, True, True)
    assert tracker.progress["state"] == "ready", tracker.progress
    return tracker.page(space.run)


def test_inventory(run, recorded):
    space, folder = run
    raw = folder / "Raw"
    data = raw / "历史归档.h5"
    shutil.copyfile(recorded, data)
    shutil.copyfile(folder / "Metadata/context.json", raw / "接线.json")
    tracker = space.raw_tracker
    tracker.poll(space.run, False)
    assert tracker.page(space.run)["state"] == "waiting"
    with pytest.raises(RuntimeError, match="核验中"):
        space.update(space.run["id"], "提前完成", state="completed")
    before = collect(space)
    assert before["total"] == 2 and not before["issues"]
    assert tracker.page(space.run, 0, 1)["next_offset"] == 1
    file = next(x for x in before["entries"] if x["kind"] == "labflow")
    assert file["rows"] == 60 and file["raw_events"] is None and file["integrity"] == "datasets-sha256-1"
    with pytest.raises(ValueError):
        tracker.page(space.run, -1)
    rec = space.update(space.run["id"], "归档就绪", state="completed")
    jsonschema.validate(rec, read_json(Path(__file__).parents[1] / "docs/run.schema.json"))
    assert "历史归档.h5" in (folder / rec["index"]).read_text()
    assert inventory(rec)["files"] == before["entries"]
    assert tracker.page(rec)["state"] == "sealed"
    assert audit_run(folder)["raw"]["archives"][0]["rows"] == 60
    shutil.copyfile(recorded, raw / "新增.h5")
    with pytest.raises(ValueError, match="文件清单"):
        audit_run(folder)
    (raw / "新增.h5").unlink()
    with h5py.File(data, "r+") as f:
        f["waveforms/samples/values"][0] ^= 1
    with pytest.raises(ValueError, match="内容变化"):
        audit_run(folder)


def test_damaged_copy(run, recorded):
    space, folder = run
    file = folder / "Raw" / "copy.h5"
    shutil.copyfile(recorded, file)
    assert not collect(space)["issues"]
    with h5py.File(file, "r+") as f:
        f["waveforms/samples/values"][0] ^= 1
    assert "checksum" in collect(space)["issues"][0]["reason"]
    with pytest.raises(ValueError):
        space.update(space.run["id"], "完整性异常", state="completed")
    rec = space.update(space.run["id"], "归档损坏", state="failed")
    assert audit_run(folder)["raw"]["issues"]
    meta = folder / "Metadata/raw.json"
    meta.write_bytes(meta.read_bytes() + b" ")
    with pytest.raises(ValueError):
        inventory(rec)


def test_no_follow(run):
    space, folder = run
    link = folder / "Raw" / "outside"
    link.symlink_to(folder / "Metadata", target_is_directory=True)
    with pytest.raises(RuntimeError, match="链接"):
        space.update(space.run["id"], "不能越界", state="completed")
    rec = space.update(space.run["id"], "已关闭", state="cancelled")
    assert not audit_run(folder)["raw"]["indexed"] and rec["raw_inventory"]["incomplete"]


def test_recovery_new_record(run):
    from labflow.recovery import review

    old, folder = run
    original = old.run["id"]
    old.update(original, "记录检查中", step=0, step_status="running")
    old.update(original, "暂停", state="paused")
    source = (folder / "run.json").read_bytes()
    fresh = Workspace()
    fresh.select(old.path)
    fresh.journal.find(old.path, old.journal.folder / "topology.json")
    graph = Layout()
    snapshot = graph.snapshot()
    planned = review(fresh, snapshot, original)
    assert planned["previous_state"] == "paused" and not planned["hardware_state_verified"]
    assert planned["plan"].splitlines()[-1] == "历史复算"
    with pytest.raises(ValueError):
        fresh.continue_record(snapshot, dict(planned, record_sha256="stale"))
    with pytest.raises(ValueError):
        fresh.continue_record(Layout(name="不同").snapshot(), planned)
    new = fresh.continue_record(snapshot, planned)
    assert new["id"] != original and not new["results"] and new["progress"] == 0
    assert all(step["status"] == "waiting" for step in new["steps"])
    assert (folder / "run.json").read_bytes() == source
    with pytest.raises(ValueError):
        review(fresh, snapshot, original)
    end = fresh.update(new["id"], "归档联调", state="cancelled")
    jsonschema.validate(end, read_json(Path(__file__).parents[1] / "docs/run.schema.json"))
    assert audit_run(end["directory"])["continuation"]["verified"]
    assert original in (Path(end["directory"]) / end["index"]).read_text()
    (folder / "run.json").write_bytes(source + b" ")
    with pytest.raises(ValueError, match="中断记录"):
        audit_run(end["directory"])
    fresh.raw_tracker.close()


def test_recovery_desktop(tmp_path, monkeypatch):
    from caen_autodaq.gui import C, W, Window

    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    a = Workspace()
    a.select(tmp_path / "workspace")
    old = a.start(Layout().snapshot(), "离线检查", "核对记录\n核查归档")
    a.update(old["id"], "已核实第一步", step=0, step_status="completed")
    path = a.journal.folder / "topology.json"
    a.raw_tracker.close()
    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.canvas.new(str(path))
    app.processEvents()
    state = w.dispatch(dict(action="task_state"))
    assert not state["run"] and not state["authorization"]
    proposal = w.dispatch(dict(action="recovery_review", previous=old["id"]))
    assert "核对记录" not in proposal["plan"] and "核查归档" in proposal["plan"]
    cmd = dict(
        action="continue_record",
        **{k: proposal[k] for k in ("previous", "experiment_id", "revision", "record_sha256")},
    )
    with pytest.raises(PermissionError):
        w.dispatch(cmd)
    w.supervised.setChecked(True)
    with pytest.raises(ValueError):
        w.dispatch(dict(cmd, revision="old"))

    def respond(button):
        dlg = app.activeModalWidget()
        if isinstance(dlg, W.QMessageBox) and dlg.windowTitle() == "接续中断记录":
            dlg.button(button).click()

    C.QTimer.singleShot(30, lambda: respond(W.QMessageBox.No))
    with pytest.raises(PermissionError):
        w.dispatch(cmd)
    assert w.space.run is None
    C.QTimer.singleShot(30, lambda: respond(W.QMessageBox.Yes))
    result = w.dispatch(cmd)
    assert result["continuation"]["previous"] == old["id"]
    assert not w.dispatch(dict(action="task_state"))["authorization"]
    assert w.dispatch(dict(action="run_files", run_id=result["id"], offset=0, limit=20))["entries"] == []
    w.canvas.tasks.control("stop")
    assert w.close()
