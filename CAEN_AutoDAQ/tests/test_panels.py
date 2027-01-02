"""Illustration metadata, real artwork and offline Qt routing. No hardware."""

from pathlib import Path

import jsonschema
import pytest
from labflow.panels import Panel, display_value, read_panel, readings
from labflow.topology import LIBRARY, read_json
from labflow.workspace import Workspace


def test_panel_protocol(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    w = Workspace()
    w.select(tmp_path / "lab")
    path = w.path / "Panels/mhv4/front.json"
    source = read_json(path)
    jsonschema.validate(
        source, read_json(Path(__file__).resolve().parents[1] / "docs/drivers-v1/panel.schema.json")
    )
    ports = {p.name for p in LIBRARY["mhv4"].ports}
    panel = read_panel(path, "mhv4", "front", ports)
    assert set(panel.points) == ports and len(panel.displays) == 4
    assert readings(None, panel) == ("", ["—"] * 4)
    assert display_value({"voltage_raw": "unavailable"}, panel.displays[0]) is None
    for patch in [
        dict(file="../x.png"),
        dict(points={"HV0": [-1, 1]}),
        dict(points={"HV0": [0, 1], "HV1": [0, 1]}),
        dict(max_age_s=0),
        dict(displays=[dict(source["displays"][0], rect=[0.9, 0.9, 0.5, 0.5])]),
    ]:
        with pytest.raises(ValueError):
            Panel.model_validate(dict(source, **patch))
    with pytest.raises(ValueError):
        read_panel(path, "mhv4", "back", ports)
    with pytest.raises(ValueError):
        read_panel(path, "mhv4", "front", ports - {"HV0"})
    path.unlink()
    w.select(w.path)
    assert not path.exists()


def test_mhv4_wiring(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from caen_autodaq.gui import C, W, Window
    from PySide6.QtTest import QTest

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.select_root(tmp_path / "lab")
    w.resize(1680, 1000)
    w.show()
    app.processEvents()
    p = w.canvas
    v = p.view
    try:
        a = p.apply("add", kind="mhv4", x=-240, y=-170)
        b = p.apply("add", kind="mpr16", x=60, y=-170)
        p.expanded.add(b)
        v.resetTransform()
        v.zoom(1.4)
        v.centerOn(0, 0)
        app.processEvents()
        assert len(v.cards[a].meters) == 4
        assert all(m.text() == "—" for m, *_ in v.cards[a].meters)
        begin = v.mapFromScene(v.ports[a, "HV0"].scenePos())
        end = v.mapFromScene(v.ports[b, "BIAS"].scenePos())
        QTest.mousePress(v.viewport(), C.Qt.LeftButton, pos=begin)
        QTest.mouseMove(v.viewport(), end, 15)
        QTest.mouseRelease(v.viewport(), C.Qt.LeftButton, pos=end)
        app.processEvents()
        assert p.graph.cables[0].output == "HV0"
        v.zoom(0.7)
        assert not v.cards[a].photo and v.ports[a, "HV0"].pos().x() == 226
        assert p.graph.cables[0].input == "BIAS"
        from labflow.workspace import save

        layout = p.graph.model_dump()
        layout["definitions"]["mhv4"].pop("monitor")
        legacy = tmp_path / "legacy.json"
        save(legacy, layout)
        p.dirty = False
        p.new(legacy)
        assert p.graph.definitions["mhv4"].monitor == LIBRARY["mhv4"].monitor
        assert p.adapter(p.graph.node(a)) == "mhv4"
        assert "monitor" not in read_json(legacy)["definitions"]["mhv4"]
    finally:
        p.dirty = False
        w.close()


def test_catalog_panels():
    library = Path(__file__).resolve().parents[1]
    schema = jsonschema.Draft202012Validator(read_json(library / "docs/drivers-v1/panel.schema.json"))
    files = list((library / "python/labflow/Panels").glob("*/front.json"))
    assert len(files) == 27
    for path in files:
        kind = path.parent.name
        schema.validate(read_json(path))
        ports = {p.name for p in LIBRARY[kind].ports}
        spec = read_panel(path, kind, "front", ports)
        assert set(spec.points) == ports
        assert (path.parent / spec.file).read_bytes().startswith(b"\x89PNG")
        assert readings(None, spec) == ("", ["—"] * len(spec.displays))
