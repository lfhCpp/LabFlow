"""Real Qt wiring and stdio MCP integration. No hardware access."""

import shlex
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_software_client(tmp_path, monkeypatch):
    from labflow import software

    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "settings.json"))
    cmd = shlex.join(["bash", str(ROOT / "scripts/labflow"), "mcp"])
    assert "list_devices" in software.run(cmd)["tools"]
    assert not software.run(cmd, "list_devices", {})["error"]
    with pytest.raises(ValueError):
        software.parse("https://user:secret@localhost/mcp")


def test_photo_wiring(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import C, W, Window
    from caen_autodaq.gui.photos import Editor, face, load_image
    from labflow.software import definition
    from labflow.topology import Layout
    from PySide6.QtTest import QTest

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.select_root(tmp_path / "lab")
    w.show()
    app.processEvents()
    p = w.canvas
    view = p.view
    try:
        editor = Editor(p, "detector", "front")
        editor.path = ROOT / "docs/connections.png"
        editor.image = load_image(editor.path)
        editor.ports.setCurrentText("OUT")
        editor.show()
        app.processEvents()
        QTest.mouseClick(
            editor.view.viewport(), C.Qt.LeftButton, pos=editor.view.viewport().rect().center()
        )
        assert abs(editor.points["OUT"][0] - 0.5) < 0.015
        editor.commit()
        assert face(w.space.path, "detector", "front")[2] == editor.points
        a = p.apply("add", kind="detector", x=-245, y=-80)
        b = p.apply("add", kind="csa", x=40, y=-80)
        view.fit()
        app.processEvents()
        assert not view.cards[a].photo
        view.zoom(1.4)
        assert view.cards[a].photo
        begin = view.mapFromScene(view.ports[a, "OUT"].scenePos())
        end = view.mapFromScene(view.ports[b, "IN"].scenePos())
        QTest.mousePress(view.viewport(), C.Qt.LeftButton, pos=begin)
        QTest.mouseMove(view.viewport(), end, 15)
        QTest.mouseRelease(view.viewport(), C.Qt.LeftButton, pos=end)
        app.processEvents()
        assert len(p.graph.cables) == 1
        view.zoom(0.6)
        assert not view.cards[a].photo
        assert view.ports[a, "OUT"].pos().x() == 226
        key = p.add_model(definition("lab_tools", "LabFlow CLI", "mcp").model_dump())
        node = p.apply("add", kind=key, x=0, y=270)
        w.open_panel(node)
        assert w.panels[node].software_panel
        sw = p.apply("add", kind="app_studio", x=310, y=270)
        assert p.apply("wire", source=node, output="输出", target=sw, input="波形")
        assert Layout.model_validate_json(p.graph.model_dump_json()) == p.graph
    finally:
        p.dirty = False
        w.close()
        app.processEvents()


def test_workspace_controls(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import C, W, Window
    from PySide6.QtTest import QTest

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.select_root(tmp_path / "lab")
    w.resize(1190, 675)
    w.show()
    w.activateWindow()
    app.processEvents()
    p = w.canvas
    try:
        p.search.setFocus()
        p.search.setText("analysis")
        QTest.keyClick(p.search, C.Qt.Key_Return)
        app.processEvents()
        assert len(p.graph.nodes) == 1 and p.graph.nodes[0].kind == "app_studio"
        assert p.desc.toPlainText().count("Analysis Studio") == 1
        assert not p.bind.isVisible() and not p.photo_button.isVisible()
        p.view.zoom(1.4)
        assert p.zoom_value.text() == "140%"
        p.view.fit()
        assert p.zoom_value.text() == "100%" and p.selected() == p.graph.nodes[0].id
        for key, pane in [(C.Qt.Key_1, p.left), (C.Qt.Key_2, p.right)]:
            QTest.keyClick(p.view, key, C.Qt.ControlModifier)
            app.processEvents()
            assert pane.isHidden()
            QTest.keyClick(p.view, key, C.Qt.ControlModifier)
            app.processEvents()
            assert pane.isVisible()
        p.filename = str(tmp_path / "saved.json")
        QTest.keyClick(p.view, C.Qt.Key_S, C.Qt.ControlModifier)
        app.processEvents()
        assert Path(p.filename).is_file()
        QTest.keyClick(p.view, C.Qt.Key_Z, C.Qt.ControlModifier)
        app.processEvents()
        assert not p.graph.nodes
    finally:
        p.dirty = False
        w.close()
        app.processEvents()
