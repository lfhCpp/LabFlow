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
        editor = Editor(p, "detector_semiconductor", "front")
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
        assert face(w.space.path, "detector_semiconductor", "front")[2] == editor.points
        a = p.apply("add", kind="detector_semiconductor", x=-245, y=-80)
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
        app_key = p.add_model(definition("plot_tool", "Plot", "software", "波形").model_dump())
        sw = p.apply("add", kind=app_key, x=310, y=270)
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
        assert p.left.isHidden() and p.right.isHidden() and p.feed.isHidden()
        QTest.keyClick(p.view, C.Qt.Key_1, C.Qt.ControlModifier)
        app.processEvents()
        assert p.left.isVisible()
        p.search.setFocus()
        assert not {"app_studio", "app_wavedaq"} & p.models().keys()
        p.search.setText("DT5740")
        QTest.keyClick(p.search, C.Qt.Key_Return)
        app.processEvents()
        assert len(p.graph.nodes) == 1 and p.graph.nodes[0].kind == "dt5740"
        uid = p.graph.nodes[0].id
        card = p.view.cards[uid]
        pos = p.view.mapFromScene(card.mapToScene(40, 20))
        QTest.mouseDClick(p.view.viewport(), C.Qt.LeftButton, pos=pos)
        QTest.mouseRelease(p.view.viewport(), C.Qt.LeftButton, pos=pos)
        app.processEvents()
        panel = w.panels[uid]
        assert panel.isVisible() and {"start", "stop"} <= panel.buttons.keys()
        assert not panel.buttons["start"].isEnabled()
        assert w.daq is None
        with pytest.raises(PermissionError):
            w.dispatch(dict(action="start", seconds=1))
        assert w.daq is None
        panel.close()
        w.activateWindow()
        app.processEvents()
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


def test_reuse_and_quick_placement(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import C, W, Window
    from caen_autodaq.gui.shortcuts import recent
    from labflow.topology import read_json
    from PySide6.QtTest import QTest

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.select_root(tmp_path / "work")
    w.show()
    w.activateWindow()
    app.processEvents()
    p = w.canvas
    try:
        p.new(str(ROOT / "configs/wiring.multichannel.json"))
        source = p.graph.model_dump()
        p.bindings[p.graph.nodes[0].id] = "unverified"
        p.reuse("Bench 2")
        assert p.graph.model_dump() == dict(source, name="Bench 2")
        assert not p.bindings and not p.history and not w.space.last
        file = Path(p.filename)
        assert file.is_file() and recent(p)[0]["path"] == p.filename
        from caen_autodaq.gui.i18n import ui_text

        menu = next(m for m in w.findChildren(W.QMenu) if m.title() == ui_text("最近实验"))
        menu.aboutToShow.emit()
        assert menu.actions()[0].toolTip() == str(file)
        assert menu.actions()[0].isEnabled()
        assert not (file.parent / "Runs").exists()
        with pytest.raises(ValueError):
            p.reuse("Bench 2")
        assert read_json(file) == p.graph.model_dump()
        p.activity.click()
        assert p.feed.isVisible()
        p.activity.click()
        assert p.feed.isHidden()

        def pick():
            popup = app.activePopupWidget() or app.activeModalWidget()
            if popup:
                edit = popup.findChild(W.QLineEdit)
                edit.setText("dt5740")
                QTest.keyClick(edit, C.Qt.Key_Return)

        C.QTimer.singleShot(60, pick)
        p.view.setFocus()
        QTest.keyClick(p.view, C.Qt.Key_A)
        app.processEvents()
        first = p.selected()
        assert p.graph.node(first).kind == "dt5740"
        p.bindings[first] = "unverified"
        QTest.keyClick(p.view, C.Qt.Key_D, C.Qt.ControlModifier)
        app.processEvents()
        other = p.selected()
        assert other and other != first and other not in p.bindings
        assert p.graph.node(other).kind == "dt5740"
        assert p.graph.model_dump()["cables"] == source["cables"]
        p.undo()
        assert len(p.graph.nodes) == len(source["nodes"]) + 1
        assert p.save()
        p.reuse("Bench 3")
        p.new(str(file))
        assert p.graph.name == "Bench 2" and w.space.journal.folder == file.parent
        assert w.space.journal.reference()["name"] == source["name"]
        C.QTimer.singleShot(50, lambda: app.activeModalWidget().reject())
        p.tasks.show_reference()
        with pytest.raises(ValueError):
            p.reuse("Bench 3")
        assert p.filename == str(file)
    finally:
        p.dirty = False
        w.close()
        app.processEvents()


def test_legacy_workflow_still_opens(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import W, Window
    from labflow.software import BUILTINS
    from labflow.topology import Layout

    app = W.QApplication.instance() or W.QApplication([])
    layout, a = Layout().edit("add", installed=BUILTINS, kind="app_wavedaq", x=0, y=0)
    layout, b = layout.edit("add", installed=BUILTINS, kind="app_studio", x=400, y=0)
    layout, _ = layout.edit("wire", source=a, output="波形", target=b, input="波形")
    path = tmp_path / "legacy.json"
    path.write_text(layout.model_dump_json())
    w = Window()
    try:
        w.select_root(tmp_path / "lab")
        w.canvas.new(str(path))
        assert w.canvas.graph.cables == layout.cables
        assert not BUILTINS.keys() & w.canvas.models().keys()
        w.open_panel(a)
        assert w.panels[a].software_panel and w.daq is None
    finally:
        w.canvas.dirty = False
        w.close()
        app.processEvents()
