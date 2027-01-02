"""Declarative wiring, approval policy boundaries and real Qt. No hardware or simulated events."""

import json

import pytest
from labflow import detectors as d
from labflow.devices import BiasLimit, DeviceProfile
from labflow.topology import Layout
from labflow.workspace import Workspace

SI = "detector_semiconductor"
# Boundary inputs for pure policy logic. No default operating values.
LIMITS = dict(polarity="-", max_voltage_v=4, max_current_ua=3, ramp_up_v_s=1, ramp_down_v_s=2, stable_s=3)


def wiring(values=None, board="n1419", kind=SI):
    g, src = Layout().edit("add", kind=board, x=0, y=0)
    g, det = g.edit("add", kind=kind, x=1, y=1, values=LIMITS if values is None else values)
    g, _ = g.edit("wire", source=src, target=det, output="HV0", input="HV")
    return g, src, det


def test_library_and_instances(tmp_path):
    w = Workspace()
    w.select(tmp_path, persist=False)
    assert {k for k in w.models if k.startswith("detector")} == d.KINDS
    for kind in sorted(d.KINDS):
        obj = d.Instance(kind=kind, name=kind, values=dict(subtype="自定义", **LIMITS), note="note")
        d.store(tmp_path, obj)
        assert d.load(tmp_path, obj.name, kind) == obj
        with pytest.raises(FileExistsError):
            d.store(tmp_path, obj)
        with pytest.raises(ValueError):
            d.load(tmp_path, obj.name, "other")
    with pytest.raises(ValueError):
        d.location(tmp_path, "../unsafe")
    with pytest.raises(ValueError):
        d.Instance(kind=SI, name="Si", values=dict(LIMITS, working_v=5))
    with pytest.raises(ValueError):
        d.Instance(kind=SI, name="Si", values=LIMITS, bindings={})
    # Old installations retain the unmodified file and saved diagrams.
    from labflow.topology import LEGACY_DETECTOR

    old = tmp_path / "Instruments/detector.instrument.json"
    old.write_text(LEGACY_DETECTOR.model_dump_json())
    w.reload(True)
    assert old.exists() and "detector" not in w.models
    graph, src, det = wiring(dict(bias=1), kind="detector")
    assert graph.node(det).values == dict(bias=1)
    with pytest.raises(PermissionError):
        d.constraints(graph, src, "hv_voltage", dict(channel=0, value=1))


@pytest.mark.parametrize("key", d.SAFETY)
def test_missing_limits(key):
    vals = LIMITS.copy()
    del vals[key]
    graph, src, det = wiring(vals)
    assert key in d.summary(graph)[det]["parameter_error"]
    with pytest.raises(PermissionError, match=key):
        d.constraints(graph, src, "hv_voltage", dict(channel=0, value=1))
    assert not d.guarded("n14xx", "hv_off")
    assert not d.guarded("mhv4", "hv_settings")


@pytest.mark.parametrize("action,key", d.FIELDS.items())
def test_each_setting(action, key):
    g, src, det = wiring()
    assert d.constraints(g, src, action, dict(channel=0, value=LIMITS[key]))["0"]["id"] == det
    with pytest.raises(PermissionError):
        d.constraints(g, src, action, dict(channel=0, value=LIMITS[key] + 1))
    with pytest.raises(PermissionError):
        d.constraints(g, src, action, dict(channel=1, value=1))


def test_board_wide_and_ambiguous():
    g, src, det = wiring(board="mhv4")
    g, b = g.edit("add", kind="detector_gas", x=2, y=2, values=dict(LIMITS, ramp_down_v_s=0.5))
    g, _ = g.edit("wire", source=src, output="HV1", target=b, input="HV")
    assert len(d.constraints(g, src, "hv_ramp", dict(speed=0.5))) == 2
    with pytest.raises(PermissionError):
        d.constraints(g, src, "hv_ramp", dict(speed=1))
    g, _ = g.edit("wire", source=src, output="HV2", target=det, input="HV")
    assert g.warnings
    with pytest.raises(PermissionError):
        d.constraints(g, src, "hv_voltage", dict(channel=0, value=1))


def test_policy_intersection():
    graph, src, det = wiring()
    params = dict(channel=0, seconds=8, stable_s=3, voltage_v=3, current_ua=2)
    limits = d.constraints(graph, src, "hv_enable", params)
    for k, v in [("stable_s", 2), ("voltage_v", 5), ("current_ua", 4)]:
        with pytest.raises(PermissionError):
            d.constraints(graph, src, "hv_enable", dict(params, **{k: v}))
    original = BiasLimit(polarity="-", voltage_v=5, current_ua=2, ramp_v_s=3)
    p = DeviceProfile.model_construct(bias_limits={"0": original})
    cap = d.restrict(p, limits).bias_limits["0"]
    assert cap.voltage_v == 4 and cap.current_ua == 2 and original.voltage_v == 5
    with pytest.raises(PermissionError):
        d.restrict(p, {"0": dict(limits["0"], polarity="+")})
    for fields, excess in [
        (
            dict(POL="-", RUP=1, RDW=2, VSET=3, ISET=2),
            [dict(RUP=2), dict(RDW=3), dict(POL="+"), dict(ISET=3)],
        ),
        (
            dict(polarity="-", speed=1, preset_v=3, limit_v=4, current_ua=2),
            [dict(speed=2), dict(limit_v=5)],
        ),
    ]:
        d.check_readback("hv_enable", params, limits, fields)
        for change in excess:
            with pytest.raises(PermissionError):
                d.check_readback("hv_enable", params, limits, dict(fields, **change))


def test_instance_ui_and_context(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import W, Window

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    try:
        w.select_root(tmp_path / "lab")
        g = w.canvas
        uid = g.apply("add", kind=SI, x=0, y=0)
        w.open_panel(uid)
        panel = w.panels[uid]
        panel.instance_name.setText("Si-01")
        panel.fields["subtype"].setText("硅微条")
        panel.fields["polarity"].setCurrentIndex(2)
        for key in d.SAFETY[1:]:
            panel.fields[key].setText(str(LIMITS[key]))
        panel.memo.setPlainText("现场确认")
        panel.save_instance()
        path = w.space.path / "Detectors/Si-01.json"
        assert set(json.loads(path.read_text())) == {"version", "kind", "values", "note", "name"}
        assert not g.graph.node(uid).values
        panel.fields["subtype"].clear()
        monkeypatch.setattr(W.QFileDialog, "getOpenFileName", lambda *args: (str(path), ""))
        panel.load_instance()
        assert panel.fields["subtype"].text() == "硅微条" and not g.graph.node(uid).values
        panel.apply()
        state = w.dispatch(dict(action="core_context"))
        assert state["detectors"][uid]["units"]["max_current_ua"] == "µA"
        assert state["nodes"][0]["name"] == "Si-01"
        assert state["nodes"][0]["values"] == dict(LIMITS, subtype="硅微条")
        assert not g.bindings
    finally:
        w.canvas.dirty = False
        w.close()
        app.processEvents()


def test_no_implicit_bias():
    g, uid = Layout().edit("add", kind="n1419", x=0, y=0)
    with pytest.raises(PermissionError):
        d.constraints(g, uid, "hv_enable", {})
    assert d.constraints(g, uid, "hv_enable", {}, automatic=False) == {}
    graph, src, _ = wiring()
    graph, _ = graph.edit("update", id=graph.cables[0].id, excluded=True)
    with pytest.raises(PermissionError):
        d.constraints(graph, src, "hv_hold", dict(channel=0), automatic=False)


def test_preset_discovery(tmp_path, monkeypatch):
    from caen_autodaq.mcp.core import get_capabilities

    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    ws = Workspace()
    ws.select(tmp_path / "Lab")
    for name in ("Si-01", "Si-02", "X"):
        d.store(ws.path, d.Instance(name=name, kind=SI, values={"subtype": "硅微条"}))
    first = get_capabilities(topic="detectors", query="si", limit=1)
    assert first["names"] == ["Si-01"] and first["next_offset"] == 1 and first["total"] == 2
    one = get_capabilities(topic="detectors", instrument="Si-02")
    assert one["scope"] == "preset_only" and one["instance"]["values"] == {"subtype": "硅微条"}
    with pytest.raises(ValueError):
        d.presets(ws.path, "../Settings")
    link = ws.path / "Detectors" / "linked.json"
    link.symlink_to(link.parent / "Si-01.json")
    with pytest.raises(ValueError):
        d.presets(ws.path, "linked")


@pytest.mark.parametrize("board", ["n1419", "n1470", "n1471", "mhv4"])
def test_live_bias_requires_original_limits(board):
    g, src, _ = wiring(board=board)
    old = d.constraints(
        g, src, "hv_enable", dict(channel=0, seconds=30, stable_s=3, voltage_v=1, current_ua=1)
    )
    point = dict(channel=0, voltage_v=4, step=0, output_id="a" * 32)
    assert d.constraints(g, src, "hv_adjust", point) == old
    for change in (dict(voltage_v=4.01), dict(voltage_v=0), dict(channel=1)):
        with pytest.raises(PermissionError):
            d.constraints(g, src, "hv_adjust", dict(point, **change))
    empty, uid = Layout().edit("add", kind=board, x=0, y=0)
    for automatic in (False, True):
        with pytest.raises(PermissionError):
            d.constraints(empty, uid, "hv_adjust", point, automatic=automatic)
