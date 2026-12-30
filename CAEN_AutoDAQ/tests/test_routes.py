from pathlib import Path

import pytest
from labflow.routes import describe_path
from labflow.topology import Layout, read_json


def wiring():
    return Layout.model_validate(read_json(Path(__file__).parents[1] / "configs/wiring.example.json"))


def test_routes():
    graph = wiring()
    result = describe_path(graph.snapshot(), "daq", "CH0")
    assert [e["id"] for e in result["cables"]] == ["d", "c", "a", "b"]
    assert result["branch_points"] == [dict(node="pre", cables=["a", "b"])]
    assert result["adjacent"][0]["id"] == "e"
    assert not result["physical_wiring_verified"] and not result["cycle"]
    assert any(
        v["key"] == "ct" and v["value"] is None and v["unit"] == "pF"
        for m in result["modules"]
        if m["node"] == "pre"
        for v in m["parameters"]
    )
    downstream = describe_path(graph.snapshot(), "afg", "CH1", "downstream")
    assert [e["id"] for e in downstream["cables"]] == ["b", "c", "d", "e"]
    other = describe_path(graph.snapshot(), "daq", "CH1")
    assert not other["cables"] and other["checks"][-1]["reason"] == "no_cable_in_requested_direction"
    with pytest.raises(ValueError):
        describe_path(graph.snapshot(), "daq", "unknown")
    assert graph == wiring()


def test_feedback_and_warning():
    graph = wiring()
    graph, loop = graph.edit("wire", source="split", output="OUT 2", target="pre", input="IN")
    graph, reverse = graph.edit("wire", source="daq", output="CH0", target="osc", input="CH2")
    result = describe_path(graph.snapshot(), "daq", "CH0")
    assert result["cycle"] and any(e["id"] == loop and e["warnings"] for e in result["cables"])
    assert any(
        e["id"] == reverse and e["warnings"] and e["category"] == "opposite_direction"
        for e in result["adjacent"]
    )
    assert len(result["cables"]) == len(set(e["id"] for e in result["cables"]))


def test_auxiliary():
    graph, supply = wiring().edit("add", kind="supply", x=50, y=80)
    graph, cable = graph.edit("wire", source=supply, output="HV", target="det", input="HV")
    path = describe_path(graph.snapshot(), "daq", "CH0")
    assert all(e["id"] != cable for e in path["cables"])
    assert any(e["id"] == cable and e["category"] == "auxiliary" for e in path["adjacent"])
    direct = describe_path(graph.snapshot(), "det", "HV")
    assert direct["cables"][0]["id"] == cable


def test_unchecked_review(tmp_path, monkeypatch):
    import jsonschema
    from caen_autodaq.gui import W, Window
    from caen_autodaq.gui.wiring_review import review_status
    from labflow.evidence import audit_run

    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.select_root(tmp_path / "lab")
    w.canvas.new(str(Path(__file__).parents[1] / "configs/wiring.example.json"))
    app.processEvents()
    tasks = w.canvas.tasks
    tasks.prepare()
    run = w.space.start(w.canvas.snapshot(), "检查记录保存", "所有端口均未核对")
    root = Path(run["directory"])
    tasks.review_wiring()
    dlg = tasks.review
    dlg.note.setText("离线表单检查，所有接线均未确认")
    assert all(v.currentIndex() == 0 for v in dlg.items.values())
    dlg.record()
    app.processEvents()
    state = review_status(tasks)
    assert state["context_matches"] and not state["pending"]
    assert set(state["operator_observation"]["cables"].values()) == {"unchecked"}
    assert not w.canvas.snapshot()["physical_wiring_verified"]
    assert tasks.control("stop")["state"] == "cancelled"
    assert review_status(tasks) is None
    assert audit_run(root)["operator_observations"] == 1
    jsonschema.validate(w.space.last, read_json(Path(__file__).parents[1] / "docs/run.schema.json"))
    assert "未核对" in (root / "Report/LabFlow.html").read_text()
    file = root / w.space.last["wiring_reviews"][0]["file"]
    file.write_bytes(file.read_bytes() + b" ")
    with pytest.raises(ValueError, match="接线核对"):
        audit_run(root)
    assert w.close()
