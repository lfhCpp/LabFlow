"""Canvas-only geometry, navigation and feedback. No instrument I/O."""

from PySide6 import QtCore as C
from PySide6 import QtGui as G
from PySide6 import QtWidgets as W

from .i18n import ui_text
from .wiring_ui import t

Qt = C.Qt


def separate(view):
    """Keep logical anchors immutable. Stack intersecting panels within their columns."""
    placed = []
    for card in sorted(view.cards.values(), key=lambda c: (c.y(), c.x(), c.uid)):
        rect = card.sceneBoundingRect()
        original = rect.top()
        for prev, photo in sorted(placed, key=lambda pair: pair[0].bottom()):
            if (photo or card.photo) and rect.intersects(prev):
                rect.moveTop(prev.bottom() + 14)
        if rect.top() != original:
            card.ready = False
            card.moveBy(0, rect.top() - original)
            card.ready = True
        placed.append((rect, card.photo))
        card.rest = card.pos()


def clear_guides(view):
    for guide in view.guides:
        view.scene().removeItem(guide)
    view.guides.clear()


def align(view):
    clear_guides(view)
    card = view.scene().mouseGrabberItem()
    if card not in view.cards.values() or len(view.scene().selectedItems()) != 1:
        return
    r = card.sceneBoundingRect()
    pen = G.QPen(G.QColor("#4884df"), 1, Qt.DashLine)
    pen.setCosmetic(True)
    for horizontal, coords in [
        (True, lambda b: (b.top(), b.center().y(), b.bottom())),
        (False, lambda b: (b.left(), b.center().x(), b.right())),
    ]:
        best = 5 / view.transform().m11()
        line = None
        for other in view.cards.values():
            if other is card:
                continue
            b = other.sceneBoundingRect()
            for a, z in zip(coords(r), coords(b), strict=True):
                if abs(a - z) < best:
                    best = abs(a - z)
                    area = r.united(b)
                    line = (
                        (area.left(), z, area.right(), z)
                        if horizontal
                        else (z, area.top(), z, area.bottom())
                    )
        if line:
            guide = view.scene().addLine(*line, pen)
            guide.setAcceptedMouseButtons(Qt.NoButton)
            guide.setZValue(4)
            view.guides.append(guide)


def nearby(view, point):
    # Measure in viewport pixels so hit tolerance stays stable at all zooms.
    items = view.items(C.QRect(point - C.QPoint(15, 15), C.QSize(31, 31)))
    pins = [v for v in items if hasattr(v, "port") and v is not view.pending]

    def distance(v):
        return C.QLineF(C.QPointF(point), view.viewportTransform().map(v.scenePos())).length()

    if view.pending and distance(view.pending) < 4:
        return None
    pin = min(pins, key=distance, default=None)
    if pin and (distance(pin) <= 14 or pin.contains(pin.mapFromScene(view.mapToScene(point)))):
        return pin


def show_target(view, pin):
    if view.target is pin:
        return
    if view.target:
        view.target.setPen(view.old_pen)
    view.target = pin
    if pin:
        view.old_pen = pin.pen()
        pen = G.QPen(G.QColor("#285ed7"), 3)
        pen.setCosmetic(True)
        pin.setPen(pen)
        node = view.panel.graph.node(pin.key[0])
        view.panel.hint.setText(node.name + "  →  " + (pin.bank or pin.key[1]))
    else:
        view.panel.hint.setText(ui_text("拖动端口接线，双击模块打开面板"))


def context(view, event):
    p = view.panel
    pos = event.pos()
    item = next((item for item in view.items(pos) if hasattr(item, "uid")), None)
    menu = W.QMenu(view)
    commands = {}

    def add(label, callback):
        commands[menu.addAction(label)] = callback

    if not item:
        from .shortcuts import quick_add

        add(ui_text("快速添加") + "   A", lambda: quick_add(p, pos))
        add(t("查找定位", "Find on canvas") + "   Ctrl+F", lambda: find(p))
        add(ui_text("适合窗口"), view.fit)
    else:
        key = item.uid
        p.focus(key, False)
        node = next((n for n in p.graph.nodes if n.id == key), None)
        if node:
            add(ui_text("打开控制面板"), lambda: p.host.open_panel(key))
            if p.actions(node):
                add(ui_text("解除绑定") if key in p.bindings else ui_text("绑定设备"), p.binding)
            add(ui_text("复制仪器") + "   Ctrl+D", p.duplicate)
        add(ui_text("编辑属性"), p.edit)
        add(ui_text("删除所选"), p.remove)
    revision = p.revision()
    chosen = menu.exec(event.globalPos())
    if chosen and revision == p.revision() and (not item or p.selected() == key):
        commands[chosen]()
    menu.deleteLater()


def find(p):
    graph = p.graph
    dlg = W.QDialog(p)
    dlg.setWindowTitle(t("查找定位", "Find on canvas"))
    dlg.resize(480, 350)
    layout = W.QVBoxLayout(dlg)
    search = W.QLineEdit()
    search.setPlaceholderText(
        t("名称、型号、序列号、端口或逻辑通道", "Name, model, serial, port or logical channel")
    )
    hits = W.QListWidget()
    layout.addWidget(search)
    layout.addWidget(hits)
    rows = []
    models = graph.catalog
    names = {n.id: n.name for n in graph.nodes}
    for n in graph.nodes:
        title = " · ".join(
            dict.fromkeys(v for v in [n.name, models[n.kind].name, p.bindings.get(n.id)] if v)
        )
        rows.append((title, n.id, None, n.kind + " " + n.id))
        for port in models[n.kind].ports:
            rows.append((title + "  /  " + port.name, n.id, port.name, n.kind))
    for w in graph.cables:
        rows.append(
            (
                f"{w.logical or w.name}    {names[w.source]}.{w.output} → {names[w.target]}.{w.input}",
                w.id,
                None,
                w.id,
            )
        )
    rows.extend((r.name, r.id, None, r.id) for r in graph.groups)

    def update():
        hits.clear()
        q = search.text().strip().casefold()
        matches = []
        for name, key, port, extra in rows:
            if not q and port:
                continue
            if all(word in (name + " " + extra).casefold() for word in q.split()):
                matches.append((name, key, port))
        matches.sort(key=lambda r: (r[0].casefold() != q, (r[2] or "").casefold() != q, r[2] is not None))
        for name, key, port in matches:
            row = W.QListWidgetItem(name)
            row.setData(Qt.UserRole, (key, port))
            hits.addItem(row)
        if matches:
            hits.setCurrentRow(0)
        else:
            hits.addItem(ui_text("无匹配模块"))

    for key, delta in [(Qt.Key_Down, 1), (Qt.Key_Up, -1)]:
        hot = G.QShortcut(G.QKeySequence(key), dlg)
        hot.activated.connect(
            lambda step=delta: hits.setCurrentRow(max(0, min(hits.count() - 1, hits.currentRow() + step)))
        )
    search.textChanged.connect(update)
    search.returnPressed.connect(dlg.accept)
    hits.itemActivated.connect(dlg.accept)
    update()
    if dlg.exec() and hits.currentItem() and p.graph is graph:
        chosen = hits.currentItem().data(Qt.UserRole)
        if chosen:
            key, port = chosen
            view = p.view
            if port and key not in view.hidden and (key, port) not in view.ports:
                p.expanded.add(key)
                view.render_graph()
            cable = next((c for c in graph.cables if c.id == key), None)
            if cable and cable.bundle and cable.bundle not in p.open_bundles:
                p.open_bundles.add(cable.bundle)
                view.render_graph()
            if not p.focus(key):
                if cable:
                    p.focus(cable.source)
            if port:
                pin = view.ports.get((key, port))
                if pin:
                    view.centerOn(pin)
                    W.QToolTip.showText(
                        view.viewport().mapToGlobal(view.mapFromScene(pin.scenePos())),
                        names[key] + " · " + port,
                        view,
                    )
                p.hint.setText(
                    names[key]
                    + " · "
                    + port
                    + (t(" · 双击展开", " · Double-click to expand") if key in view.hidden else "")
                )
    dlg.deleteLater()
    p.view.setFocus()
