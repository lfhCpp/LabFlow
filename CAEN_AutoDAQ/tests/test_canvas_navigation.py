"""Qt interactions with local wiring documents only."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import W, Window

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.select_root(tmp_path / "Lab")
    w.resize(1280, 720)
    w.show()
    w.activateWindow()
    app.processEvents()
    try:
        yield w.canvas
    finally:
        w.canvas.dirty = False
        w.close()
        app.processEvents()


def test_snap_cancel_and_history(desktop):
    from caen_autodaq.gui import C, W
    from PySide6.QtTest import QTest

    p = desktop
    v = p.view
    q = C.Qt
    assert v.welcome.isVisible() and W.QApplication.focusWidget() is v
    a = p.apply("add", kind="detector_semiconductor", x=-250, y=-60)
    b = p.apply("add", kind="csa", x=60, y=-60)
    assert not v.welcome.isVisible()
    v.fit()
    W.QApplication.processEvents()
    start = v.mapFromScene(v.ports[a, "OUT"].scenePos())
    end = v.mapFromScene(v.ports[b, "IN"].scenePos()) - C.QPoint(11, 0)
    for cancel in [True, False]:
        QTest.mousePress(v.viewport(), q.LeftButton, pos=start)
        QTest.mouseMove(v.viewport(), end, 15)
        assert v.target is v.ports[b, "IN"]
        if cancel:
            QTest.keyClick(v, q.Key_Escape)
        QTest.mouseRelease(v.viewport(), q.LeftButton, pos=end)
        assert not v.pending and not v.target
        assert len(p.graph.cables) == int(not cancel)
    QTest.keyClick(v, q.Key_Z, q.ControlModifier)
    assert not p.graph.cables
    QTest.keyClick(v, q.Key_Y, q.ControlModifier)
    assert len(p.graph.cables) == 1
    p.undo()
    p.apply("title", name="changed")
    assert not p.future
    p.focus(a)
    W.QApplication.processEvents()
    start = v.mapFromScene(v.cards[a].pos() + C.QPointF(60, 25))
    QTest.mousePress(v.viewport(), q.LeftButton, pos=start)
    QTest.mouseMove(v.viewport(), start + C.QPoint(30, 1), 15)
    assert v.guides
    QTest.keyClick(v, q.Key_Escape)
    QTest.mouseRelease(v.viewport(), q.LeftButton, pos=start)
    assert not v.guides and v.cards[a].pos() == C.QPointF(-250, -60)


def test_view_reuse_and_find(desktop, tmp_path):
    from caen_autodaq.gui import C, W, shortcuts
    from PySide6.QtTest import QTest

    p = desktop
    v = p.view
    p.new(str(ROOT / "configs/wiring.multichannel.json"))
    g = p.graph
    p.filename = str(tmp_path / "original.json")
    assert p.save()
    v.zoom(1.28 / v.transform().m11())
    a, b = v.cards["daq1"], v.cards["daq2"]
    assert not a.sceneBoundingRect().intersects(b.sceneBoundingRect())
    v.finish_move()
    assert p.graph is g and not p.dirty
    a.moveBy(20, 0)
    v.finish_move()
    assert p.graph.node("daq2") == g.node("daq2")
    p.undo()
    assert p.save()
    v.centerOn(560, 300)
    center = v.mapToScene(v.viewport().rect().center())
    p.new()
    p.new(str(tmp_path / "original.json"))
    assert v.transform().m11() == pytest.approx(1.28)
    assert (v.mapToScene(v.viewport().rect().center()) - center).manhattanLength() < 4
    v.fit()
    assert not v.cards["daq2"].photo and v.cards["daq2"].y() == g.node("daq2").y

    def locate():
        box = W.QApplication.activeModalWidget()
        field = box.findChild(W.QLineEdit)
        field.setText("CH31")
        QTest.keyClick(field, C.Qt.Key_Return)

    C.QTimer.singleShot(70, locate)
    v.setFocus()
    QTest.keyClick(v, C.Qt.Key_F, C.Qt.ControlModifier)
    assert p.selected() in ["daq1", "daq2"] and (p.selected(), "CH31") in v.ports
    p.new()
    menu = W.QMenu()
    shortcuts.populate(menu, p)

    def accept():
        dlg = W.QApplication.activeModalWidget()
        dlg.setTextValue("Reused")
        dlg.accept()

    C.QTimer.singleShot(70, accept)
    menu.actions()[-1].menu().actions()[0].trigger()
    assert p.graph.name == "Reused" and p.graph.cables == g.cables
    assert not p.bindings and not p.history and p.host.space.last is None
    assert p.host.space.journal.reference()["name"] == g.name


def test_recovery(desktop, tmp_path):
    from caen_autodaq.gui import C, W, local_state
    from labflow.topology import read_json

    p = desktop
    uid = p.apply("add", kind="dt5740", x=1, y=2)
    p.filename = str(tmp_path / "base.json")
    assert p.save()
    p.apply("title", name="draft name")
    graph = p.graph
    assert read_json(p.draft) == graph.model_dump()
    p.bindings[uid] = "unverified"
    # Leave the last atomic snapshot on disk, as after a process exit.
    copy = p.draft
    p.draft = None
    p.dirty = False
    p.new()
    assert copy in local_state.drafts(p) and p.recover_btn.isVisible()
    C.QTimer.singleShot(60, lambda: W.QApplication.activeModalWidget().accept())
    local_state.recover(p)
    assert p.graph == graph and p.dirty and p.filename is None and not p.bindings
    assert not p.host.space.journal.folder
    p.filename = str(tmp_path / "copy.json")
    assert p.save() and not copy.exists()
    assert read_json(tmp_path / "base.json")["name"] != graph.name
