"""Qt wiring editor. The graph is declarative, bindings live only in this GUI session."""

import hashlib
from pathlib import Path

from labflow.topology import MONITORS, Instrument, Layout, read_json
from labflow.wiring import banks
from PySide6 import QtCore as C
from PySide6 import QtGui as G
from PySide6 import QtWidgets as W

from ..storage import asjson
from . import local_state, navigation, shortcuts
from . import wiring_ui as wiring
from . import workspace_ui as ui
from .i18n import experiment_name, model_text, node_name, status_text, ui_text, warning_text

Qt = C.Qt
COLORS = {
    "analog": "#058679",
    "charge": "#6656c4",
    "trigger": "#c86c26",
    "power": "#bd425a",
    "clock": "#2371ab",
    "other": "#566d7c",
    "data": "#258941",
}
SIGNALS = dict(
    zip(
        COLORS,
        [
            ui_text("模拟"),
            ui_text("电荷"),
            ui_text("触发"),
            ui_text("电源"),
            ui_text("时钟"),
            ui_text("其他"),
            ui_text("数据"),
        ],
        strict=True,
    )
)


def path(a, b, bend=0):
    d = max(50, min(220, abs(b.x() - a.x()) * 0.55))
    line = G.QPainterPath(a)
    line.cubicTo(a + C.QPointF(d, bend), b + C.QPointF(-d, bend), b)
    return line


def text(item, value, x, y, width, color="#193c54", size=13, bold=False):
    t = CableCaption(item) if isinstance(item, CableItem) else W.QGraphicsSimpleTextItem(item)
    font = G.QFont("Segoe UI")
    font.setFamilies(["Segoe UI", "Microsoft YaHei", "Noto Sans CJK SC", "DejaVu Sans"])
    font.setPixelSize(size)
    font.setBold(bold)
    t.setFont(font)
    t.setBrush(G.QColor(color))
    t.setText(G.QFontMetrics(font).elidedText(value, Qt.ElideRight, width))
    t.setPos(x, y)
    t.setAcceptedMouseButtons(Qt.NoButton)
    return t


class PortItem(W.QGraphicsEllipseItem):
    def __init__(self, card, p, x, y):
        super().__init__(-6, -6, 12, 12, card)
        self.setPos(x, y)
        self.key = card.uid, p.name
        self.port = p
        self.bank = None
        self.setBrush(G.QColor(COLORS[p.signal]))
        self.setPen(G.QPen(G.QColor("white"), 2))
        self.setCursor(Qt.CrossCursor)
        self.setToolTip(f"{p.name} · {p.direction} · {SIGNALS[p.signal]}  {p.note}")
        self.setZValue(2)


class Card(W.QGraphicsPathItem):
    def __init__(self, view, n, model):
        super().__init__()
        self.uid = n.id
        self.view = view
        self.setPos(n.x, n.y)
        self.setFlags(
            self.GraphicsItemFlag.ItemIsMovable
            | self.GraphicsItemFlag.ItemIsSelectable
            | self.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setCursor(Qt.OpenHandCursor)
        self.setBrush(G.QColor("#ffffff"))
        self.setPen(G.QPen(G.QColor("#afc6d4"), 1.4))
        self.setToolTip(n.name + " · " + n.id + "\n" + model.note + "\n" + n.note)
        self.photo = False
        self.meters = []
        pins = {}
        side = view.panel.sides.get(n.id, "front")
        if side and view.transform().m11() >= 1.25:
            from .photos import face

            try:
                root = view.panel.host.space.path
                self.photo = face(root, n.kind, side, [p.name for p in model.ports], details=True)
                if not self.photo and n.id not in view.panel.sides:
                    self.photo = face(root, n.kind, "back", [p.name for p in model.ports], details=True)
            except Exception as exc:
                self.setToolTip(ui_text("示意图不可用 · ") + str(exc))
        width = 226
        start = 79
        if self.photo:
            _, pix, pins, self.art = self.photo
            photo = W.QGraphicsPixmapItem(pix, self)
            photo.setAcceptedMouseButtons(Qt.NoButton)
            photo.setTransformationMode(Qt.SmoothTransformation)
            ratio = min(220 / pix.width(), 448 / pix.height())
            photo.setScale(ratio)
            pw, ph = pix.width() * ratio, pix.height() * ratio
            if len(pins) == len(model.ports):
                width = max(164, pw + 6)
            photo.setPos((width - pw) / 2, 52)
            start = photo.y() + ph + (9 if len(pins) == len(model.ports) else 16)
            self.trace_item = None
            if self.art.waveform:
                x, y, w, h = self.art.waveform.rect
                self.trace_item = W.QGraphicsPathItem(self)
                self.trace_item.setPos(photo.x() + pw * x, photo.y() + ph * y)
                self.trace_item.setAcceptedMouseButtons(Qt.NoButton)
                self.trace_item.setPen(G.QPen(G.QColor("#ffda54"), 0.9))
                self.trace_size = pw * w, ph * h
                self.trace_stamp = None
            for field in self.art.displays:
                x, y, w, h = field.rect
                meter = W.QGraphicsSimpleTextItem(self)
                font = G.QFont("DejaVu Sans Mono")
                font.setPixelSize(32)
                meter.setFont(font)
                meter.setBrush(G.QColor("#ff8274"))
                meter.setAcceptedMouseButtons(Qt.NoButton)
                self.meters.append(
                    (meter, photo.x() + pw * (x + w / 2), photo.y() + ph * (y + h / 2), pw * w, ph * h)
                )
            if self.meters or self.trace_item:
                self.freshness = text(self, "", 12, start - 9, 204, "#6d7e88", 10)
                start += 16
        count = [0, 0]
        used = {w.output for w in view.visible if w.source == n.id}
        used.update(w.input for w in view.visible if w.target == n.id)
        if not self.photo:
            pins_by_name = {p.name: p for p in model.ports}
            for label, labels in banks(model).items():
                pin = pins_by_name[labels[0]]
                right = int(pin.direction == "out")
                y = start + count[right] * 25
                count[right] += 1
                anchor = PortItem(self, pin, width if right else 0, y)
                anchor.bank = label
                view.bank_anchors[n.id, label] = anchor
                anchor.setRect(-7, -5, 14, 10)
                anchor.setToolTip(label + " · " + ", ".join(labels))
                name = text(self, f"{label}  ×{len(labels)}", 14, y - 10, 96, ui.BLUE, 12, True)
                if right:
                    name.setX(width - 14 - name.boundingRect().width())
        compact = len(model.ports) > 8 and n.id not in view.panel.expanded
        for p in model.ports:
            right = int(p.direction == "out")
            if p.name in pins:
                x, y = pins[p.name]
                socket = PortItem(self, p, photo.x() + pw * x, photo.y() + ph * y)
                socket.setRect(-6, -6, 12, 12)
                socket.setBrush(G.QColor(255, 255, 255, 14))
                socket.setPen(G.QPen(G.QColor(COLORS[p.signal]), 1.6))
                socket.setFlag(socket.GraphicsItemFlag.ItemIgnoresTransformations, False)
                view.ports[socket.key] = socket
                continue
            if compact and count[right] >= 4 and p.name not in used:
                continue
            y = start + count[right] * 25
            count[right] += 1
            socket = PortItem(self, p, width if right else 0, y)
            view.ports[socket.key] = socket
            t = text(self, model_text(model, p.name), 14, y - 10, 96, COLORS[p.signal], 12, True)
            if right:
                t.setX(width - 14 - t.boundingRect().width())
        box = G.QPainterPath()
        height = start - 5 + max(count) * 25
        if len(model.ports) > 8 and len(pins) < len(model.ports):
            text(
                self,
                ui_text("可展开 · 共 {} 个端口").format(len(model.ports))
                if compact
                else ui_text("可收起未接端口"),
                14,
                height - 3,
                200,
                "#1266a0",
                12,
            )
            height += 24
        box.addRoundedRect(0, 0, width, height, 7, 7)
        self.setPath(box)
        glyph = ui.icon(ui.model_icon(n.kind, model), ui.BLUE if model.actions else ui.INK)
        badge = W.QGraphicsPixmapItem(glyph.pixmap(44, 44), self)
        badge.setScale(0.5)
        badge.setPos(13, 13 if self.photo else 17)
        badge.setAcceptedMouseButtons(Qt.NoButton)
        text(self, node_name(n, model), 45, 4 if self.photo else 7, width - 51, "#1d2b42", 14, True)
        baseline = 25 if self.photo else 30
        self.dot = W.QGraphicsEllipseItem(45, baseline + 5, 8, 8, self)
        self.dot.setPen(G.QPen(Qt.NoPen))
        self.dot.setAcceptedMouseButtons(Qt.NoButton)
        self.detail = self.toolTip()
        self.state = text(self, "", 59, baseline, width - 64, size=12)
        line_y = 49 if self.photo else 60
        rule = W.QGraphicsLineItem(12, line_y, width - 12, line_y, self)
        rule.setPen(G.QPen(G.QColor("#dde6ec")))
        rule.setAcceptedMouseButtons(Qt.NoButton)
        self.ready = True

    def readings(self, link):
        from labflow.panels import readings, sample

        data = {}
        if self.trace_item is not None:
            captured_at, data = sample(link, self.art, capture=True)
            stamp = data.get("at")
            if stamp != self.trace_stamp:
                self.trace_stamp = stamp
                path = G.QPainterPath()
                bins = data.get("envelope", [])
                if len(bins) > 1:
                    w, h = self.trace_size
                    lo = min(a for a, b in bins)
                    hi = max(b for a, b in bins)
                    for idx, (a, b) in enumerate(bins):
                        x = w * idx / (len(bins) - 1)
                        for v in (a, b):
                            y = h * (hi - v) / (hi - lo) if hi > lo else h / 2
                            if idx == 0 and v == a:
                                path.moveTo(x, y)
                            else:
                                path.lineTo(x, y)
                self.trace_item.setPath(path)

        state, values = readings(link, self.art)
        caption = {
            "": ui_text("暂无读数"),
            "stale": ui_text("读数已过期"),
            "unsupported": ui_text("不支持回读"),
            "invalid": ui_text("读数待核对"),
            "busy": ui_text("任务执行中"),
            "partial": ui_text("部分读数待核对"),
        }.get(state, ui_text("回读时间 · ") + state)
        if data.get("envelope"):
            capture = data["capture"]
            caption = f"CH{capture['channel']} · {capture['points']} pts · {captured_at}"
        self.freshness.setText(caption)
        for (meter, x, y, w, h), v in zip(self.meters, values, strict=True):
            if meter.text() == v:
                continue
            meter.setText(v)
            rect = meter.boundingRect()
            scale = min(w / rect.width(), h / rect.height()) * 0.92
            meter.setScale(scale)
            meter.setPos(x - rect.width() * scale / 2, y - rect.height() * scale / 2)

    def paint(self, painter, option, widget=None):
        painter.setBrush(self.brush())
        live = self.uid in self.view.panel.ai_active
        alarm = getattr(self, "alarm", False)
        color = "#c33434" if alarm else "#1687e7" if live else ui.BLUE if self.isSelected() else "#bbc6d6"
        painter.setPen(
            G.QPen(G.QColor(color), 2.8 if live or alarm else 2 if self.isSelected() else 1.15)
        )
        painter.drawPath(self.path())

    def itemChange(self, change, value):
        if change == self.GraphicsItemChange.ItemPositionHasChanged and getattr(self, "ready", False):
            self.view.lines()
        return super().itemChange(change, value)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.view.finish_move()

    def mouseDoubleClickEvent(self, event):
        panel = self.view.panel
        uid = self.uid
        panel.focus(uid, False)
        C.QTimer.singleShot(0, lambda: panel.host.open_panel(uid))
        event.accept()


class CableCaption(W.QGraphicsSimpleTextItem):
    def paint(self, painter, option, widget=None):
        if not self.text():
            return
        painter.setPen(Qt.NoPen)
        painter.setBrush(G.QColor("#f5f7fa"))
        painter.drawRoundedRect(self.boundingRect().adjusted(-3, 0, 3, 0), 3, 3)
        super().paint(painter, option, widget)


class CableItem(W.QGraphicsPathItem):
    def __init__(self, w, color):
        super().__init__()
        self.uid = w.id
        self.setZValue(-1)
        self.setFlag(self.GraphicsItemFlag.ItemIsSelectable)
        self.setPen(G.QPen(G.QColor(color), 3))
        self.caption = text(self, w.name, 0, 0, 154, color, 12, True)
        self.setToolTip(w.name + "  " + w.note)

    def shape(self):
        stroke = G.QPainterPathStroker()
        stroke.setWidth(12)
        return stroke.createStroke(self.path())


class Folded(Card):
    def __init__(self, view, group):
        W.QGraphicsPathItem.__init__(self)
        self.uid = group.id
        self.view = view
        self.photo = False
        self.setFlags(
            self.GraphicsItemFlag.ItemIsMovable
            | self.GraphicsItemFlag.ItemIsSelectable
            | self.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setCursor(Qt.OpenHandCursor)
        nodes = [view.panel.graph.node(i) for i in group.members]
        self.origin = C.QPointF(min(n.x for n in nodes), min(n.y for n in nodes))
        self.setPos(self.origin)
        self.setBrush(G.QColor("#eef4fe"))
        box = G.QPainterPath()
        box.addRoundedRect(0, 0, 226, 92, 8, 8)
        self.setPath(box)
        text(self, group.name, 14, 10, 200, ui.BLUE, 15, True)
        text(
            self,
            wiring.t("组合", "Group")
            + f"  ×{len(nodes)}    ·    "
            + wiring.t("双击展开", "Double-click to expand"),
            14,
            36,
            200,
            size=11,
        )
        self.state = text(self, "", 14, 60, 200, size=12)
        self.setToolTip("\n".join(n.name for n in nodes))
        self.ready = True

    def mouseDoubleClickEvent(self, event):
        panel, key = self.view.panel, self.uid
        C.QTimer.singleShot(0, panel, lambda: panel.apply("group", id=key, collapsed=False))
        event.accept()


class Library(W.QListWidget):
    def keyPressEvent(self, event):
        item = self.currentItem()
        if (
            item
            and not item.data(Qt.UserRole)
            and event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter)
        ):
            self.toggle(item)
            return
        super().keyPressEvent(event)

    def startDrag(self, actions):
        if not self.currentItem() or not self.currentItem().data(Qt.UserRole):
            return
        mime = C.QMimeData()
        mime.setData("application/x-labflow", self.currentItem().data(Qt.UserRole).encode())
        drag = G.QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)


class View(W.QGraphicsView):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.setScene(W.QGraphicsScene(self))
        self.setSceneRect(-52000, -52000, 104000, 104000)
        self.setRenderHint(G.QPainter.Antialiasing)
        self.setRenderHint(G.QPainter.SmoothPixmapTransform)
        self.setDragMode(self.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(self.ViewportAnchor.AnchorUnderMouse)
        self.setAcceptDrops(True)
        self.setBackgroundBrush(G.QColor("#f5f7fa"))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(W.QFrame.NoFrame)
        self.centerOn(0, 0)
        self.pending = None
        self.guides = []
        self.target = None
        self.scene().selectionChanged.connect(panel.selection)

    def contextMenuEvent(self, event):
        if self.pending:
            self.cancel()
        else:
            navigation.context(self, event)

    def cancel(self):
        navigation.clear_guides(self)
        if self.pending:
            self.scene().removeItem(self.temp)
            navigation.show_target(self, None)
            self.pending = None
        elif self.scene().mouseGrabberItem():
            self.scene().mouseGrabberItem().ungrabMouse()
            for card in self.cards.values():
                card.setPos(card.rest)
        else:
            self.scene().clearSelection()
            self.setDragMode(self.DragMode.ScrollHandDrag)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "welcome"):
            self.welcome.adjustSize()
            self.welcome.move(self.viewport().rect().center() - self.welcome.rect().center())

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        # Bound grid work in screen space even when distant nodes force a tiny scale.
        step = 24
        extent = max(rect.width(), rect.height())
        scale = self.transform().m11()
        if not (0 < scale and 0 < extent < 1e10):
            return
        while step * scale < 14 or extent > step * 160:
            step *= 2
        pen = G.QPen(G.QColor("#ced6e2"), 1.4)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.drawPoints(
            [
                C.QPointF(x, y)
                for x in range(int(rect.left() // step) * step, int(rect.right()) + 1, step)
                for y in range(int(rect.top() // step) * step, int(rect.bottom()) + 1, step)
            ]
        )

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat("application/x-labflow"):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat("application/x-labflow"):
            e.acceptProposedAction()

    def dropEvent(self, e):
        kind = bytes(e.mimeData().data("application/x-labflow")).decode()
        self.panel.add(kind, self.mapToScene(e.position().toPoint()))
        e.acceptProposedAction()

    def zoom(self, factor):
        if 0.12 <= self.transform().m11() * factor <= 3 or (factor > 1 and self.transform().m11() < 0.12):
            before = self.transform().m11()
            if self.pending or self.scene().mouseGrabberItem():
                return
            self.scale(factor, factor)
            self.panel.zoom_value.setText(f"{self.transform().m11():.0%}")
            if (before >= 1.25) != (self.transform().m11() >= 1.25):
                uid = self.panel.selected()
                self.render_graph()
                if uid:
                    self.panel.focus(uid, False)

    def wheelEvent(self, e):
        self.zoom(1.14 if e.angleDelta().y() > 0 else 1 / 1.14)
        e.accept()

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "initial_fit", False):
            self.initial_fit = True
            C.QTimer.singleShot(0, self.fit)

    def fit(self):
        rect = self.scene().itemsBoundingRect().adjusted(-45, -45, 45, 45)
        old = self.transform().m11()
        uid = self.panel.selected()
        self.resetTransform()
        if old >= 1.25:
            self.render_graph()
            rect = self.scene().itemsBoundingRect().adjusted(-45, -45, 45, 45)
        if rect.width() > self.viewport().width() or rect.height() > self.viewport().height():
            self.fitInView(rect, Qt.KeepAspectRatio)
        self.centerOn(rect.center())
        if uid:
            self.panel.focus(uid, False)
        self.panel.zoom_value.setText(f"{self.transform().m11():.0%}")

    def hit(self, e):
        items = self.items(e.position().toPoint())
        return next((item for item in items if isinstance(item, PortItem)), items[0] if items else None)

    def mousePressEvent(self, e):
        item = self.hit(e)
        if isinstance(item, PortItem) and e.button() == Qt.LeftButton:
            self.pending = item
            self.temp = self.scene().addPath(
                G.QPainterPath(), G.QPen(G.QColor("#008479"), 2, Qt.DashLine)
            )
            self.temp.setZValue(3)
            e.accept()
            return
        if e.button() == Qt.LeftButton and e.modifiers() & Qt.ShiftModifier and not item:
            self.setDragMode(self.DragMode.RubberBandDrag)
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        item = self.hit(e)
        if isinstance(item, CableCaption):
            item = item.parentItem()
        if isinstance(item, CableItem) and item.bundle:
            key = item.bundle
            C.QTimer.singleShot(0, self.panel, lambda: wiring.bundle(self.panel, key))
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def mouseMoveEvent(self, e):
        if self.pending:
            pin = navigation.nearby(self, e.position().toPoint())
            navigation.show_target(self, pin)
            self.temp.setPath(
                path(
                    self.pending.scenePos(),
                    pin.scenePos() if pin else self.mapToScene(e.position().toPoint()),
                )
            )
            return
        super().mouseMoveEvent(e)
        if e.buttons() & Qt.LeftButton:
            navigation.align(self)

    def mouseReleaseEvent(self, e):
        if self.pending:
            a = self.pending
            self.scene().removeItem(self.temp)
            b = navigation.nearby(self, e.position().toPoint())
            self.pending = None
            navigation.show_target(self, None)
            if isinstance(b, PortItem):
                if a.port.direction == "in":
                    a, b = b, a
                if a.bank or b.bank:
                    ends = ((a.key[0], a.bank), (b.key[0], b.bank))
                    C.QTimer.singleShot(0, self.panel, lambda: wiring.bundle(self.panel, endpoints=ends))
                else:
                    self.panel.apply(
                        "wire", source=a.key[0], output=a.key[1], target=b.key[0], input=b.key[1]
                    )
            else:
                self.panel.message(ui_text("请将连线拖到端口圆点上"))
            return
        navigation.clear_guides(self)
        super().mouseReleaseEvent(e)
        if self.dragMode() == self.DragMode.RubberBandDrag:
            self.setDragMode(self.DragMode.ScrollHandDrag)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.cancel()
        elif e.key() == Qt.Key_A and not e.modifiers():
            shortcuts.quick_add(self.panel)
        elif e.key() == Qt.Key_Delete:
            self.panel.remove()
        else:
            super().keyPressEvent(e)

    def render_graph(self):
        self.pending = None
        self.target = None
        self.guides.clear()
        self.scene().clear()
        self.cards = {}
        self.ports = {}
        self.bank_anchors = {}
        self.wires = {}
        g = self.panel.graph
        if not g.nodes:
            self.panel.recover_btn.setVisible(bool(local_state.drafts(self.panel)))
            self.welcome.adjustSize()
            self.welcome.move(self.viewport().rect().center() - self.welcome.rect().center())
        self.welcome.setVisible(not g.nodes)
        bundles = g.bundles
        self.hidden = {k: r.id for r in g.groups if r.collapsed for k in r.members}
        self.visible = [
            w
            for w in g.cables
            if (not w.bundle or w.bundle in self.panel.open_bundles or bundles[w.bundle][0].id == w.id)
            and not (w.source in self.hidden and self.hidden[w.source] == self.hidden.get(w.target))
        ]
        for n in g.nodes:
            if n.id not in self.hidden:
                self.cards[n.id] = card = Card(self, n, g.catalog[n.kind])
                self.scene().addItem(card)
        self.frames = []
        for group in g.groups:
            if group.collapsed:
                self.cards[group.id] = card = Folded(self, group)
                self.scene().addItem(card)
        navigation.separate(self)
        for group in [r for r in g.groups if not r.collapsed] + [
            r for r in g.relations if r.type == "synchronized"
        ]:
            sync = hasattr(group, "type")
            color = "#277d73" if sync else ui.BLUE
            frame = self.scene().addRect(C.QRectF(), G.QPen(G.QColor(color), 1.4, Qt.DashLine))
            frame.setZValue(-3)
            frame.setAcceptedMouseButtons(Qt.NoButton)
            caption = text(
                frame,
                (wiring.t("同步声明 · ", "SYNC declaration · ") if sync else "") + group.name,
                9,
                4,
                300,
                color,
                12,
                True,
            )
            self.frames.append((frame, group, caption))
        warnings = g.warnings
        for w in self.visible:
            closed = w.bundle and w.bundle not in self.panel.open_bundles
            rows = bundles[w.bundle] if closed else [w]
            color = COLORS[g.port(w.source, w.output).signal]
            self.wires[w.id] = wire = CableItem(w, color)
            wire.bundle = w.bundle
            wire.ends = {}
            if closed:
                for key, attr in ((w.source, "output"), (w.target, "input")):
                    pins = {getattr(row, attr) for row in rows}
                    groups = banks(g.catalog[g.node(key).kind])
                    for label, labels in groups.items():
                        if pins.issubset(labels) and (key, label) in self.bank_anchors:
                            wire.ends[key, attr] = self.bank_anchors[key, label]
                            break
                wire.uid = w.bundle
                self.wires[w.bundle] = wire
                wire.caption.setText(f"{w.name[:16]} ×{len(rows)}")
                wire.setPen(G.QPen(G.QColor(color), 5))
                wire.setToolTip("\n".join(f"{v.output} → {v.input}" for v in rows))
            elif g.port(w.source, w.output).signal == "data":
                wire.setPen(G.QPen(G.QColor("#258941"), 2, Qt.DashLine))
            if any(self.cards[self.hidden.get(k, k)].photo for k in (w.source, w.target)):
                wire.setZValue(1)
            issues = {err for v in rows for err in warnings.get(v.id, [])}
            if issues:
                wire.setPen(G.QPen(G.QColor("#c47813"), 5 if closed else 3, Qt.DashLine))
                wire.setToolTip("⚠ " + " · ".join(sorted(issues)))
            self.scene().addItem(wire)
        self.lines()
        self.panel.sync()

    def lines(self):
        def position(edge, key, pin, right):
            anchor = edge.ends.get((key, "output" if right else "input"))
            if anchor:
                return anchor.scenePos()
            if key in self.hidden:
                return self.cards[self.hidden[key]].mapToScene(C.QPointF(226 if right else 0, 47))
            return self.ports[key, pin].scenePos()

        for frame, group, caption in self.frames:
            rect = C.QRectF()
            for k in group.members:
                rect = rect.united(self.cards[self.hidden.get(k, k)].sceneBoundingRect())
            pad = 32 if hasattr(group, "type") else 12
            rect = rect.adjusted(-pad, -pad * 1.5 - 12, pad, pad)
            frame.setRect(rect)
            caption.setPos(rect.topLeft() + C.QPointF(8, 4))
        # Separate bundles sharing both visual anchors when several devices collapse.
        routes = {}
        for w in self.visible:
            edge = self.wires[w.id]
            start = position(edge, w.source, w.output, True)
            end = position(edge, w.target, w.input, False)
            routes.setdefault((start.x(), start.y(), end.x(), end.y()), []).append(edge)
        for (x, y, u, v), edges in routes.items():
            for i, edge in enumerate(edges):
                bend = (i - (len(edges) - 1) / 2) * min(36, 640 / len(edges))
                curve = path(C.QPointF(x, y), C.QPointF(u, v), bend)
                edge.setPath(curve)
                middle = curve.pointAtPercent(0.5)
                edge.caption.setPos(
                    middle.x() - edge.caption.boundingRect().width() / 2,
                    middle.y() - edge.caption.boundingRect().height() / 2,
                )

    def finish_move(self):
        data = self.panel.graph.model_dump()
        for n in data["nodes"]:
            if n["id"] in self.hidden:
                proxy = self.cards[self.hidden[n["id"]]]
                p = C.QPointF(n["x"], n["y"]) + (proxy.pos() - proxy.rest)
            else:
                card = self.cards[n["id"]]
                p = C.QPointF(n["x"], n["y"]) + (card.pos() - card.rest)
            n.update(x=p.x(), y=p.y())
        try:
            g = Layout.model_validate(data)
            if g != self.panel.graph:
                self.panel.commit(g, ui_text("移动节点"), render=False)
                for card in self.cards.values():
                    card.rest = card.pos()
        except ValueError as exc:
            self.panel.message(str(exc))
            C.QTimer.singleShot(0, self, self.render_graph)


class Canvas(W.QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.graph = Layout()
        self.expanded = set()
        self.open_bundles = set()
        self.sides = {}
        self.bindings = {}
        self.dirty = False
        self.filename = None
        self.history = []
        self.future = []
        self.draft = None
        self.activity_log = {}
        self.pulses = {}
        self.ai_active = set()
        self.ai_capture = None
        self.events = []
        self.task = None
        self.tek_status = {"state": "idle"}
        from .tek_control import TekControl

        self.tek = TekControl(self)
        self.view = View(self)
        ui.layout(self, Library)
        self.refresh()
        self.selection()
        self.view.setFocus()

    def message(self, msg):
        self.hint.setText(str(msg).splitlines()[0][:160])
        self.host.note(msg)

    def note(self, msg):
        stamp = C.QTime.currentTime().toString("HH:mm:ss")
        entry = stamp + "  " + str(msg)
        self.events = (self.events + [entry])[-100:]
        self.feed.appendPlainText(entry)
        self.latest = entry.splitlines()[0]
        self.update_activity()

    def update_activity(self):
        alert = getattr(self, "alert", "")
        value = alert or getattr(self, "latest", ui_text("暂无操作"))
        self.activity.setVisible(bool(alert or getattr(self, "latest", "") or self.events))
        self.activity.setText(
            self.activity.fontMetrics()
            .elidedText(value, Qt.ElideRight, max(40, self.activity.width() - 40))
            .replace("&", "&&")
        )
        self.activity.setToolTip(value)
        if self.activity.property("warning") != bool(alert):
            self.activity.setProperty("warning", bool(alert))
            self.activity.setStyleSheet(
                "#desk QPushButton {color:#b42318;font-weight:bold}" if alert else ""
            )

    def models(self):
        from labflow.software import BUILTINS

        models = self.host.space.models | self.graph.custom | self.graph.definitions
        from labflow.topology import LEGACY_DETECTOR

        return {
            key: model
            for key, model in models.items()
            if key not in BUILTINS and model != LEGACY_DETECTOR
        }

    def adapter(self, node):
        model = self.graph.catalog[node.kind]
        installed = self.host.space.models.get(node.kind)
        return model.role if installed == model and model.actions else None

    def actions(self, node):
        return (
            self.graph.catalog[node.kind].actions
            if self.adapter(node) and node.kind not in self.host.disabled
            else []
        )

    def refresh(self):
        ui.library_items(self)
        self.view.render_graph()
        self.selection()
        self.hint.setText(ui_text("拖动端口接线，双击模块打开面板") if self.graph.nodes else "")

    def sync(self):
        g = self.graph
        self.canvas_tools.setVisible(
            bool(g.nodes or self.filename or self.dirty or self.history or self.future)
        )
        self.count.setVisible(bool(g.nodes))
        self.undo_btn.setEnabled(bool(self.history))
        self.zoom_value.setText(f"{self.view.transform().m11():.0%}")
        self.title.setToolTip(g.name)
        self.host.setWindowTitle(experiment_name(g.name) + (" *" if self.dirty else "") + " — LabFlow")
        self.title.setText(
            self.title.fontMetrics().elidedText(
                experiment_name(g.name), Qt.ElideRight, max(32, self.title.width() - 16)
            )
            + ("  •" if self.dirty else "")
        )
        warnings = g.warnings
        self.count.setText(
            ui_text("{} 个模块    {} 条连接").format(len(g.nodes), len(g.cables))
            + (f"   ⚠ {len(warnings)}" if warnings else "")
        )
        self.count.setToolTip(
            "\n".join(f"{k} · {', '.join(warning_text(x) for x in v)}" for k, v in warnings.items())
        )
        for card in self.view.cards.values():
            card.alarm = False
        alerts = [
            f"{key} · {link['alert'].get('reason', 'ALARM')}"
            for key, link in self.host.service_state["links"].items()
            if link.get("alert")
        ]
        grouped = {}
        for n in g.nodes:
            folded = self.view.hidden.get(n.id)
            card = self.view.cards[folded or n.id]
            status = self.status(n)
            link = self.host.service_state.get("links", {}).get(self.link_id(n), {})
            from labflow.panels import current_observation

            alarm = link.get("alert") or (
                link.get("monitor", {}).get("alarm") and current_observation(link)
            )
            out = link.get("output") or {}
            phase = out.get("phase", "")
            problem = alarm or status in ("状态未知", "请检查设备", "待检查")
            if problem:
                card.alarm = True
            if problem and not link.get("alert"):
                alerts.append(n.name + " · " + status_text(status))
            if folded:
                info = grouped.setdefault(folded, [])
                if problem:
                    info.append("ALARM")
                elif phase and phase != "off":
                    info.append(phase.upper())
                continue
            suffix = " · ALARM" if alarm else (" · " + phase.upper() if phase else "")
            online = status in ("已连接", "任务执行中", "在线") or status.startswith("采集中 ")
            color = G.QColor("#ba3030" if problem else "#167456" if online else "#778397")
            card.dot.setBrush(color)
            value = status_text(status) + suffix
            card.state.setText(
                G.QFontMetrics(card.state.font()).elidedText(
                    value, Qt.ElideRight, int(card.path().boundingRect().width() - 63)
                )
            )
            card.state.setBrush(color)
            detail = " · ".join(filter(None, [value, self.bindings.get(n.id), self.link_id(n)]))
            tip = card.detail + "\n" + detail
            card.setToolTip(tip)
            card.dot.setToolTip(tip)
            card.state.setToolTip(tip)
        self.alert = (
            "⚠ " + self.host.service_error[:100]
            if self.host.service_error
            else "⚠ " + ", ".join(alerts)
            if alerts
            else ""
        )
        self.update_activity()
        for key, info in grouped.items():
            state = self.view.cards[key].state
            state.setText("ALARM" if "ALARM" in info else " · ".join(sorted(set(info))))
            state.setBrush(G.QColor("#ba3030" if "ALARM" in info else "#167456"))
        self.update_feedback()
        self.view.viewport().update()
        self.sync_readings()

    def operation(self, uid, label, actor="AI"):
        if not any(n.id == uid for n in self.graph.nodes):
            return
        stamp = C.QTime.currentTime().toString("HH:mm:ss")
        self.activity_log[uid] = (self.activity_log.get(uid, []) + [f"{stamp}  {actor} · {label}"])[-5:]
        if actor == "AI":
            import time

            self.pulses[uid] = time.monotonic() + 1.6
        self.update_feedback()
        if uid == self.selected():
            self.selection()

    def update_feedback(self):
        import time

        now = time.monotonic()
        self.pulses = {k: v for k, v in self.pulses.items() if v > now}
        active = set(self.pulses)
        if self.tek_status.get("state") == "running" and self.tek_status.get("actor") == "AI":
            active.add(self.tek_status["node"])
        software = self.host.software_result
        if software.get("state") == "pending":
            active.add(software["node"])
        if self.ai_capture:
            uid, serial = self.ai_capture
            if self.host.active and self.bindings.get(uid) == serial and not self.host.service_error:
                active.add(uid)
            else:
                self.ai_capture = None
        visible = {self.view.hidden.get(k, k) for k in active}
        if visible != self.ai_active:
            self.ai_active = visible
            self.view.viewport().update()

    def sync_readings(self):
        for node in self.graph.nodes:
            card = self.view.cards.get(node.id)
            if card and card.photo and (card.meters or card.trace_item):
                link = (
                    None
                    if self.host.service_error
                    else self.host.service_state["links"].get(self.link_id(node))
                )
                if not self.host.service_error and any(
                    b.source == "acquisition" for b in card.art.displays
                ):
                    serial = self.bindings.get(node.id)
                    if serial and self.adapter(node) and node.kind not in self.host.disabled:
                        link = (
                            self.host.service_state.get("acquisitions", {})
                            .get(node.kind, {})
                            .get(serial, link)
                        )
                card.readings(link)

    def link_id(self, n):
        serial = self.bindings.get(n.id)
        return next(
            (
                k
                for k, v in self.host.service_state["links"].items()
                if v["serial"] == serial
                and v["instrument"] == n.kind
                and v["driver"] == self.adapter(n)
                and (not v["root"] or v["root"] == str(self.host.space.path))
            ),
            None,
        )

    def status(self, n):
        if self.graph.catalog[n.kind].adapter in ("software", "mcp"):
            return "软件" if self.graph.catalog[n.kind].adapter == "software" else "MCP · 按需连接"
        if n.kind in self.host.disabled:
            return "插件已停用"
        if self.graph.catalog[n.kind].adapter and not self.adapter(n):
            return "驱动或定义待核对"
        if not self.actions(n):
            return "参数记录"
        serial = self.bindings.get(n.id)
        if not serial:
            return "未绑定"
        if self.host.service_error:
            return "状态未知"
        if self.adapter(n) == "dt5740":
            state = self.host.session.status()
            if not state["connected"] or str(state["board"]["serial"]) != serial:
                return "已离线"
            if state.get("needs_reconnect"):
                return "请检查设备"
            if state["active"]:
                count = state.get("events")
                target = state.get("target_events")
                unit = state.get("event_unit")
                label = (
                    "QDC"
                    if unit == "qdc_hit"
                    else wiring.t("触发", "triggers")
                    if unit == "global_trigger"
                    else wiring.t("事件", "events")
                )
                value = "—" if count is None else str(count)
                return "采集中 " + (f"{value}/{target}" if target else value) + " " + label
            return "在线"
        link = self.host.service_state["links"].get(self.link_id(n))
        if link:
            return {"ready": "已连接", "busy": "任务执行中", "unknown": "状态未知"}.get(
                link["state"], "待检查"
            )
        return "未连接"

    def revision(self):
        return hashlib.sha256(
            asjson(
                [
                    self.graph.revision,
                    getattr(self, "project_epoch", 0),
                    sorted(self.bindings.items()),
                    sorted(self.host.disabled),
                    str(self.host.space.path),
                    self.host.space.signature,
                ]
            ).encode()
        ).hexdigest()

    def snapshot(self):
        from labflow.detectors import summary

        missing = [
            dict(node=n.id, key=p.key, label=p.label)
            for n in self.graph.nodes
            for p in self.graph.catalog[n.kind].parameters
            if p.required and p.key not in n.values
        ]
        return dict(
            self.graph.snapshot(),
            workspace=self.host.space.info(),
            missing_parameters=missing,
            detectors=summary(self.graph),
            context_version=1,
            revision=self.revision(),
            bindings={
                n.id: dict(
                    serial=self.bindings.get(n.id),
                    device=self.link_id(n),
                    status=self.status(n),
                    actions=[] if not self.actions(n) else self.actions(n),
                )
                for n in self.graph.nodes
            },
            acquisition=self.host.acquisition_status(),
            device_service=self.host.service_state,
            tek_task={k: v for k, v in self.tek_status.items() if k != "result"},
            disabled_plugins=sorted(self.host.disabled),
            events=self.events[-12:],
        )

    def check_edit(self):
        if any(
            (v.get("output") or {}).get("phase") not in (None, "off")
            for v in self.host.service_state["links"].values()
        ):
            raise ValueError(ui_text("先停止并核实设备操作"))
        if self.host.active or self.host.busy or self.task or self.host.space.run:
            raise ValueError(ui_text("采集或确认期间画布锁定"))

    def commit(self, g, description, render=True):
        self.check_edit()
        self.history = (self.history + [self.graph])[-25:]
        self.future.clear()
        self.graph = g
        self.bindings = {k: v for k, v in self.bindings.items() if any(n.id == k for n in g.nodes)}
        self.dirty = True
        local_state.backup(self)
        if render:
            self.refresh()
        else:
            self.sync()
        self.host.note(description)

    def apply(self, op, **kw):
        try:
            graph, key = self.graph.edit(op, installed=self.models(), **kw)
            self.commit(
                graph,
                {
                    "context": ui_text("实验目标已更新"),
                    "parameters": ui_text("参数已保存"),
                    "wire": ui_text("接线完成")
                    + (" · ⚠ " + "，".join(graph.warnings[key]) if key in graph.warnings else ""),
                    "add": ui_text("添加模块"),
                    "remove": ui_text("已删除"),
                    "update": ui_text("已更新属性"),
                    "title": ui_text("实验改名"),
                    "import": ui_text("已导入仪器"),
                }.get(op, wiring.t("画布已更新", "Canvas updated")),
            )
            self.focus(key, False)
            return key
        except Exception as exc:
            self.message(exc)
            return None

    def undo(self, redo=False):
        try:
            self.check_edit()
        except ValueError as e:
            return self.message(e)
        src, dst = (self.future, self.history) if redo else (self.history, self.future)
        if not src:
            return
        dst.append(self.graph)
        self.graph = src.pop()
        self.bindings = {n.id: self.bindings[n.id] for n in self.graph.nodes if n.id in self.bindings}
        self.dirty = True
        local_state.backup(self)
        self.refresh()
        self.host.note(wiring.t("已重做", "Redone") if redo else ui_text("已撤销"))

    def add(self, key, point=None):
        if point is None:
            point = self.view.mapToScene(self.view.viewport().rect().center())
            while self.view.scene().itemAt(point, G.QTransform()):
                point += C.QPointF(42, 46)
        uid = self.apply("add", kind=key, x=point.x() - 110, y=point.y() - 50)
        if uid:
            self.view.ensureVisible(self.view.cards[uid])

    def selected(self):
        items = self.view.scene().selectedItems()
        return items[0].uid if len(items) == 1 else None

    def focus(self, key, center=True):
        obj = self.view.cards.get(self.view.hidden.get(key, key)) or self.view.wires.get(key)
        if not obj:
            cable = next((w for w in self.graph.cables if w.id == key), None)
            if cable:
                obj = self.view.wires.get(cable.bundle)
        if obj:
            self.view.scene().clearSelection()
            obj.setSelected(True)
            if center:
                self.view.centerOn(obj)
            return True
        return False

    def toggle_ports(self):
        uid = self.selected()
        self.expanded.symmetric_difference_update({uid})
        self.refresh()
        self.focus(uid, False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "title"):
            C.QTimer.singleShot(0, self, self.sync)

    def selection(self):
        if hasattr(self, "desc"):
            ui.inspect(self, COLORS, SIGNALS)

    def binding(self):
        try:
            self.check_edit()
            uid = self.selected()
            n = self.graph.node(uid)
            if uid in self.bindings:
                self.bindings.pop(uid)
                self.host.note(ui_text("解除绑定 · ") + n.name)
            else:
                self.host.poll_devices()
                links = {
                    key: device
                    for key, device in self.host.service_state["links"].items()
                    if device["instrument"] == n.kind
                    and device["driver"] == self.adapter(n)
                    and (not device["root"] or device["root"] == str(self.host.space.path))
                }
                if links:
                    key = next(iter(links))
                    if len(links) > 1:
                        key, ok = W.QInputDialog.getItem(
                            self, ui_text("选择设备"), ui_text("设备编号"), list(links), 0, False
                        )
                        if not ok:
                            return
                    serial = links[key]["serial"]
                elif self.adapter(n) == "dt5740":
                    state = self.host.session.status()
                    if not state["connected"]:
                        raise ValueError(ui_text("请先在连接管理或 WaveDAQ 中连接"))
                    serial = str(state["board"]["serial"])
                elif self.adapter(n) in ("scope", "generator"):
                    from labflow.tek import _config

                    try:
                        serial = _config(self.adapter(n), True)["serial"]
                    except PermissionError as exc:
                        raise ValueError(ui_text("请先在连接管理中连接该仪器")) from exc
                else:
                    raise ValueError(ui_text("请先在连接管理中连接设备"))
                if any(
                    self.adapter(v) == self.adapter(n)
                    and (self.adapter(n) != "n14xx" or v.kind == n.kind)
                    and self.bindings.get(v.id) == serial
                    for v in self.graph.nodes
                ):
                    raise ValueError(ui_text("同一个序列号已绑定其他节点"))
                if (
                    W.QMessageBox.question(
                        self,
                        ui_text("绑定本次会话"),
                        ui_text("将 {} 绑定到序列号 {}？请核对仪器和实际接线。").format(n.name, serial),
                        W.QMessageBox.Yes | W.QMessageBox.No,
                        W.QMessageBox.No,
                    )
                    != W.QMessageBox.Yes
                ):
                    return
                self.bindings[uid] = serial
                self.host.note(ui_text("已绑定 · ") + n.name + " · " + serial)
            self.sync()
            self.selection()
        except Exception as e:
            self.message(e)

    def remove(self):
        uid = self.selected()
        if not uid:
            return
        if uid in self.graph.bundles:
            if (
                W.QMessageBox.question(
                    self,
                    wiring.t("移除线束", "Remove bundle"),
                    wiring.t("移除整条线束？", "Remove the whole bundle?"),
                )
                != W.QMessageBox.Yes
            ):
                return
        if any(uid in (w.source, w.target) for w in self.graph.cables):
            if (
                W.QMessageBox.question(self, ui_text("删除节点"), ui_text("同时移除关联接线？"))
                != W.QMessageBox.Yes
            ):
                return
        self.apply("remove", id=uid)

    def edit(self):
        uid = self.selected()
        if uid in self.graph.bundles:
            return wiring.bundle(self, uid)
        if any(row.id == uid for row in self.graph.groups):
            return wiring.members(self, "group", uid)
        for obj in [*self.graph.nodes, *self.graph.cables]:
            if obj.id != uid:
                continue
            if hasattr(obj, "logical"):
                return wiring.single(self, obj)
            name, ok = W.QInputDialog.getText(self, ui_text("属性"), ui_text("名称"), text=obj.name)
            if not ok:
                return
            note, ok = W.QInputDialog.getMultiLineText(
                self, ui_text("属性"), ui_text("备注、参数、线缆、阻抗或衰减"), obj.note
            )
            if ok:
                self.apply("update", id=uid, name=name, note=note)
            break

    def rename(self):
        value, ok = W.QInputDialog.getText(
            self, ui_text("实验名称"), ui_text("名称"), text=self.graph.name
        )
        if ok:
            self.apply("title", name=value)

    def create(self):
        name, ok = W.QInputDialog.getText(self, ui_text("创建自定义模块"), ui_text("仪器名称"))
        if not ok:
            return
        value, ok = W.QInputDialog.getMultiLineText(
            self,
            ui_text("端口定义"),
            ui_text("每行填写 端口名,方向,信号类型\n方向 in / out    信号 ") + " / ".join(COLORS),
            "IN,in,analog\nOUT,out,analog",
        )
        if not ok:
            return
        try:
            ports = [
                dict(zip(("name", "direction", "signal"), line.split(","), strict=True))
                for line in value.splitlines()
                if line.strip()
            ]
            self.add_model(dict(name=name, ports=ports))
        except Exception as e:
            self.message(e)

    def add_model(self, raw):
        from labflow.software import BUILTINS

        model = Instrument.model_validate(raw)
        if model.adapter == "plugin" and not model.emergency_stop:
            raise ValueError("Declare emergency_stop, including none for unsupported devices")
        if model.id in BUILTINS:
            raise ValueError(ui_text("同名仪器已存在"))
        self.check_edit()
        if self.host.space.path:
            from uuid import uuid4

            from labflow.workspace import save

            key = model.id or "custom_" + uuid4().hex[:10]
            model = model.model_copy(update=dict(id=key, sources=model.sources or ["本地手动录入"]))
            path = self.host.space.path / "Instruments" / (key + ".instrument.json")
            if path.exists() or key in self.models():
                raise ValueError(ui_text("同名仪器已存在"))
            save(path, model.model_dump())
            self.host.reload_library(True)
        else:
            key = self.apply("import", **model.model_dump())
        if key:
            ui.reveal_model(self, key)
        return key

    def import_dialog(self):
        filename, _ = W.QFileDialog.getOpenFileName(self, ui_text("导入模块"), "", "JSON (*.json)")
        if filename:
            try:
                self.add_model(read_json(Path(filename)))
            except Exception as e:
                self.message(e)

    def export_part(self):
        item = self.lib.currentItem()
        if not item or not item.data(Qt.UserRole) or item.isHidden():
            return self.message(ui_text("请先在左侧选中仪器"))
        key = item.data(Qt.UserRole)
        m = self.models()[key]
        dst = W.QFileDialog.getSaveFileName(
            self,
            ui_text("导出模块"),
            str((self.host.space.path or Path.home()) / (key + ".instrument.json")),
            "JSON (*.json)",
        )[0]
        if dst:
            self.write(
                m.model_copy(update=dict(id=key, sources=m.sources or ["画布导出"])),
                ui_text("导出模块"),
                dst,
            )

    def write(self, obj, title, path=None):
        if not path and obj is self.graph and self.host.space.path:
            folder = self.host.space.experiment(self.graph.name)
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self.message(str(exc))
                return None
            path = W.QFileDialog.getSaveFileName(
                self, title, str(folder / "experiment.json"), "JSON (*.json)"
            )[0]
            if not path:
                return None
        if not path:
            path = W.QFileDialog.getSaveFileName(
                self,
                title,
                str(self.host.space.path / "Experiments") if self.host.space.path else "",
                "JSON (*.json)",
            )[0]
        if not path:
            return None
        try:
            f = C.QSaveFile(str(path))
            blob = obj.model_dump_json(indent=2).encode()
            if not f.open(C.QIODevice.WriteOnly) or f.write(blob) != len(blob) or not f.commit():
                raise OSError(f.errorString())
            return str(path)
        except Exception as e:
            self.message(e)

    def save(self, another=False):
        path = self.write(self.graph, ui_text("保存实验"), None if another else self.filename)
        if not path:
            return False
        self.filename = path
        local_state.retire(self)
        local_state.remember_view(self)
        shortcuts.remember(self)
        if self.host.space.path:
            try:
                self.host.space.journal.ensure(self.host.space, self.graph.model_dump(), path)
            except Exception as exc:
                self.message(ui_text("画布已保存，实验目录未同步 · ") + str(exc))
        self.dirty = False
        self.sync()
        self.host.note(ui_text("画布已保存 · ") + path)
        return True

    def discard(self):
        if not self.dirty:
            return True
        choice = W.QMessageBox.warning(
            self,
            ui_text("实验尚未保存"),
            ui_text("保存当前实验画布吗？"),
            W.QMessageBox.Save | W.QMessageBox.Discard | W.QMessageBox.Cancel,
            W.QMessageBox.Save,
        )
        return choice == W.QMessageBox.Discard or (choice == W.QMessageBox.Save and self.save())

    def new(self, path=None):
        try:
            self.check_edit()
            data = read_json(Path(path)) if path else {}
            snapshot = isinstance(data, dict) and "layout" in data
            graph = Layout.model_validate(data["layout"] if snapshot else data)
            if not snapshot:
                from labflow.topology import LIBRARY

                # Upgrade only the in-memory copy of an exact pre-monitor factory definition.
                for key, old in graph.definitions.items():
                    installed = self.host.space.models.get(key)
                    if (
                        installed
                        and installed.monitor
                        and installed == LIBRARY.get(key)
                        and old == installed.model_copy(update={"monitor": None})
                    ):
                        graph.definitions[key] = installed
            if not self.discard():
                return
            self.check_edit()
            from labflow.journal import Journal

            journal = Journal()
            journal.find(self.host.space.path, path)
            self.load_project(graph, journal, None if snapshot else path)
        except Exception as e:
            self.message(e)

    def load_project(self, graph, journal, path, view_data=None):
        local_state.remember_view(self)
        local_state.retire(self)
        self.activity_log.clear()
        self.pulses.clear()
        self.ai_active.clear()
        self.ai_capture = None
        self.future.clear()
        self.tasks.revoke()
        for panel in list(self.host.panels.values()):
            panel.close()
        self.host.panels.clear()
        self.host.space.journal = journal
        self.host.space.last = journal.latest
        self.project_epoch = getattr(self, "project_epoch", 0) + 1
        self.filename = path
        self.expanded.clear()
        self.sides.clear()
        self.open_bundles.clear()
        self.history.clear()
        self.bindings.clear()
        self.search.clear()
        self.events.clear()
        self.feed.clear()
        self.feed.hide()
        self.inspected = None
        self.right.hide()
        self.tek_status = {"state": "idle"}
        self.graph = graph
        self.dirty = False
        self.refresh()
        if not local_state.restore_view(self, view_data or local_state.read_view(self, path)):
            self.view.fit()
        self.view.setFocus()
        shortcuts.remember(self)
        self.host.note(ui_text("已打开实验 · ") + graph.name)

    def reuse(self, name, source=None):
        self.check_edit()
        self.host.poll_devices()
        svc = self.host.service_state
        if (
            (self.host.service_error and (self.bindings or svc.get("links")))
            or svc.get("unconfirmed")
            or self.host.job
            or self.tasks.analysis.busy
            or self.tasks.review
            or (self.host.daq and self.host.daq.job)
            or svc.get("busy")
            or svc.get("task")
            or svc.get("caen", {}).get("active")
            or any(
                (link.get("output") or {}).get("phase") not in (None, "off")
                for link in svc["links"].values()
            )
        ):
            raise ValueError(ui_text("先停止并核实设备操作"))
        if self.dirty and (self.filename or self.host.space.journal.folder):
            raise ValueError(ui_text("请先保存原实验的改动"))
        origin = self.host.space.journal
        template = self.graph
        view = local_state.view_data(self)
        if source:
            from labflow.journal import Journal

            origin = Journal()
            origin.find(self.host.space.path, source)
            template = Layout.model_validate(read_json(Path(source)))
            view = local_state.read_view(self, source)
        journal, graph = origin.fork(self.host.space, template, name)
        path = str(journal.folder / "topology.json")
        self.load_project(graph, journal, path, view)
        self.host.note(ui_text("已复用实验，请重新核对接线并绑定设备"))
        return dict(
            experiment_id=journal.meta["id"],
            path=path,
            revision=self.revision(),
            reused_from=journal.meta["reused_from"],
        )

    def reuse_dialog(self, source=None):
        try:
            self.check_edit()
            if not self.host.space.path:
                self.host.choose_root()
            if not self.host.space.path:
                return
            if self.dirty and (source or self.filename or self.host.space.journal.folder):
                if (
                    W.QMessageBox.question(self, ui_text("保存实验"), ui_text("保存当前实验画布吗？"))
                    != W.QMessageBox.Yes
                    or not self.save()
                ):
                    return
            revision = self.revision()
            original = Layout.model_validate(read_json(Path(source))).name if source else self.graph.name
            suffix = ui_text(" 副本")
            proposal = original[:54] + suffix
            idx = 2
            while self.host.space.experiment(proposal).exists():
                proposal = original[:49] + suffix + " " + str(idx)
                idx += 1
            name, ok = W.QInputDialog.getText(
                self,
                ui_text("从当前实验新建…"),
                ui_text("新实验名称（保留接线、参数和计划，重新绑定设备）"),
                text=proposal,
            )
            if ok:
                if revision != self.revision():
                    raise ValueError(ui_text("画布已变化，请重新读取"))
                self.reuse(name, source)
        except Exception as exc:
            self.message(exc)

    def duplicate(self):
        node = next((n for n in self.graph.nodes if n.id == self.selected()), None)
        if not node:
            return self.message(ui_text("请先选中一台仪器"))
        model = node.model_dump(exclude={"id"})
        name = node.name
        names = {n.name for n in self.graph.nodes}
        for i in range(2, 131):
            model["name"] = f"{name[:59]} {i}"
            if model["name"] not in names:
                break
        source = self.view.cards[node.id]
        rect = source.sceneBoundingRect()
        step = rect.width() + 18
        for offset in (sign * i * step for i in range(1, 130) for sign in (1, -1)):
            if abs(node.x + offset) > 50000:
                continue
            if not any(
                card.sceneBoundingRect().intersects(rect.translated(offset, 0))
                for card in self.view.cards.values()
            ):
                model["x"] += offset
                break
        key = self.apply("add", **model)
        if key:
            self.view.ensureVisible(self.view.cards[key])
        return key

    def open_file(self):
        filename, _ = W.QFileDialog.getOpenFileName(
            self,
            ui_text("打开实验"),
            str(self.host.space.path / "Experiments") if self.host.space.path else "",
            "JSON (*.json)",
        )
        if filename:
            self.new(filename)

    def approve(self, title, detail):
        self.host.busy = True
        try:
            box = W.QMessageBox(self)
            box.setWindowTitle(title)
            box.setTextFormat(Qt.PlainText)
            if len(detail) > 400 or detail.count("\n") > 10:
                box.setText(title)
                preview = W.QPlainTextEdit()
                preview.setReadOnly(True)
                preview.setPlainText(detail)
                preview.setMinimumSize(520, 280)
                grid = box.layout()
                grid.addWidget(preview, grid.rowCount(), 0, 1, grid.columnCount())
            else:
                box.setText(detail)
            box.setStandardButtons(W.QMessageBox.Yes | W.QMessageBox.No)
            box.setDefaultButton(W.QMessageBox.No)
            emergency = box.addButton(ui_text("急停"), W.QMessageBox.DestructiveRole)
            emergency.clicked.connect(lambda: self.host.emergency_action(True))
            if box.exec() != W.QMessageBox.Yes or not self.host.supervised.isChecked():
                raise PermissionError(ui_text("操作未批准"))
        finally:
            self.host.busy = False

    def remote(self, msg):
        command = msg["action"]
        if command == "experiment":
            return self.snapshot()
        if command == "tek_status":
            return self.tek_status
        if self.host.busy:
            raise ValueError(ui_text("正在确认"))
        if command == "focus":
            if not self.focus(msg["node"]):
                raise ValueError(ui_text("找不到对象"))
            self.host.show()
            self.host.raise_()
            self.operation(msg["node"], wiring.t("定位", "Focus"))
            self.host.note(ui_text("AI · 定位 ") + msg["node"])
            return {"selected": msg["node"]}
        if msg["revision"] != self.revision():
            raise ValueError(ui_text("画布已变化，请重新读取"))
        params = msg["params"]
        op = msg["operation"]
        if command == "edit_experiment":
            self.check_edit()
            if not self.host.supervised.isChecked():
                raise PermissionError(ui_text("需要桌面监督模式"))
            if op == "reuse":
                if set(params) != {"name"} or not isinstance(params["name"], str):
                    raise ValueError("Expected a new experiment name")
                self.approve(
                    ui_text("确认 AI 编辑"),
                    ui_text("从当前实验新建…")
                    + " "
                    + asjson(params)
                    + "\n"
                    + ui_text("新实验名称（保留接线、参数和计划，重新绑定设备）"),
                )
                if msg["revision"] != self.revision():
                    raise ValueError(ui_text("画布已变化，请重新读取"))
                return self.reuse(params["name"])
            from labflow.wiring import edits

            graph, keys = edits(self.graph, op, params, self.models())
            key = keys[-1]
            warnings = graph.warnings
            changed = set(keys)
            preview = []
            for row in graph.cables:
                if row.bundle in changed or row.id in changed:
                    start = graph.node(row.source).name
                    end = graph.node(row.target).name
                    preview.append(
                        f"{start}.{row.output} → {end}.{row.input}  [{row.logical or '—'}]"
                        + ("  ×" if row.excluded else "")
                        + ("  ⚠ " + " · ".join(warnings[row.id]) if row.id in warnings else "")
                    )
            self.approve(
                ui_text("确认 AI 编辑"),
                ui_text("实验 {}\n{}   {}\n仅修改画布。移除节点将同时移除关联接线。").format(
                    self.graph.name, op, asjson(params)
                )
                + "\n"
                + "\n".join(preview),
            )
            if msg["revision"] != self.revision():
                raise ValueError(ui_text("画布已变化，请重新读取"))
            self.commit(graph, ui_text("AI · 画布已更新 · ") + op)
            self.host.show()
            self.host.raise_()
            self.focus(key)
            affected = set(keys)
            for cable in graph.cables:
                if cable.id in changed or cable.bundle in changed:
                    affected.update((cable.source, cable.target))
            for group in [*graph.groups, *graph.relations]:
                if group.id in changed:
                    affected.update(group.members)
            for uid in affected:
                self.operation(uid, op)
            return dict(
                id=key,
                ids=keys,
                revision=self.revision(),
                warnings=dict(list(warnings.items())[:20]),
                warning_count=len(warnings),
            )
        node = self.graph.node(msg["node"])
        serial = self.bindings.get(node.id)
        if node.kind in self.host.disabled:
            raise PermissionError(ui_text("插件已停用"))
        if not serial or op not in self.actions(node):
            raise PermissionError(ui_text("请在画布绑定可用仪器并选择支持的操作"))
        if op in self.graph.catalog[node.kind].operations:
            return self.tek.tek_request(node, op, params, serial)
        if self.adapter(node) == "dt5740":
            state = self.host.session.status()
            if not state["connected"] or str(state["board"]["serial"]) != serial:
                raise PermissionError(ui_text("设备绑定失效"))
            if op == "start":
                if (
                    not set(params) <= {"seconds", "target_events", "idle_timeout_s"}
                    or type(params.get("seconds")) is not int
                ):
                    raise ValueError(ui_text("请指定整秒时长 seconds"))
            elif op == "configure":
                if set(params) != {"group", "threshold"} or not all(
                    type(v) is int for v in params.values()
                ):
                    raise ValueError(ui_text("需要 group 和 threshold"))
            elif params:
                raise ValueError(ui_text("无需参数"))
            if op in ("start", "configure") and self.tasks.token:
                if self.tasks.permit["node"] != node.id:
                    raise PermissionError(ui_text("授权节点不匹配"))
                result = self.tasks.acquire(params, op)
            else:
                if op == "configure":
                    self.tasks.revoke()
                result = self.host.dispatch(dict(action=op, **params))
            if op == "start":
                self.ai_capture = (node.id, serial)
            self.operation(node.id, op)
            return result
        if self.adapter(node) in ("scpi", *MONITORS):
            from ..devices.api import call

            key = self.link_id(node)
            if not key:
                raise ValueError(ui_text("请重新连接"))
            result = call(key, op, params)
            self.operation(node.id, op)
            return result
        return self.tek.tek_request(node, op, params, serial)
