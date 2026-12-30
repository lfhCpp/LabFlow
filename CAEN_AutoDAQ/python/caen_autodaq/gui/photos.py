"""Local face layouts. Normalized coordinates address ports by name, never by index."""

import hashlib
import re
from pathlib import Path

from labflow.topology import read_json
from labflow.workspace import save
from PySide6 import QtCore as C
from PySide6 import QtGui as G
from PySide6 import QtWidgets as W

from .common import action, label
from .i18n import ui_text


def load_image(path):
    if path.is_symlink() or path.stat().st_size > 32_000_000:
        raise ValueError(ui_text("请使用 32 MB 内的普通 PNG、JPG 或 WebP"))
    reader = G.QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if (
        not size.isValid()
        or size.width() * size.height() > 50000000
        or bytes(reader.format()) not in (b"jpeg", b"png", b"webp")
    ):
        raise ValueError(ui_text("不支持的图片格式或尺寸"))
    reader.setScaledSize(
        size.scaled(1800, 1200, C.Qt.KeepAspectRatio) if max(size.width(), size.height()) > 1800 else size
    )
    pix = G.QPixmap.fromImage(reader.read())
    if pix.isNull():
        raise ValueError(ui_text("无法加载照片"))
    return pix


def face(root, kind, side):
    if not root:
        return None
    folder = root / "Panels" / kind
    f = folder / (side + ".json")
    if not f.is_file():
        return None
    data = read_json(f)
    if not re.fullmatch(r"[a-f0-9]{64}\.(?:jpg|jpeg|png|webp)", data["file"]):
        raise ValueError(ui_text("照片路径无效"))
    points = data["points"]
    for x, y in points.values():
        if not (0 <= x <= 1 and 0 <= y <= 1):
            raise ValueError(ui_text("坐标越界"))
    path = folder / data["file"]
    return path, load_image(path), points


class MapView(W.QGraphicsView):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setScene(W.QGraphicsScene(self))
        self.setRenderHint(G.QPainter.SmoothPixmapTransform)
        self.setCursor(C.Qt.CrossCursor)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fitInView(self.sceneRect(), C.Qt.KeepAspectRatio)

    def mousePressEvent(self, event):
        d = self.editor
        if d.image and d.ports.currentText():
            p = self.mapToScene(event.position().toPoint())
            x, y = p.x() / d.image.width(), p.y() / d.image.height()
            if 0 <= x <= 1 and 0 <= y <= 1:
                d.points[d.ports.currentText()] = [x, y]
                d.redraw()
                return
        super().mousePressEvent(event)


class Editor(W.QDialog):
    def __init__(self, panel, kind, side):
        super().__init__(panel)
        self.resize(840, 550)
        self.setWindowTitle(
            ui_text("实物面板 · ") + (ui_text("正面") if side == "front" else ui_text("背面"))
        )
        self.folder = panel.host.space.path / "Panels" / kind
        self.side = side
        self.path = self.image = None
        self.points = {}
        old = face(panel.host.space.path, kind, side)
        if old:
            self.path, self.image, self.points = old
        box = W.QVBoxLayout(self)
        bar = W.QHBoxLayout()
        box.addLayout(bar)
        bar.addWidget(action(ui_text("选择照片"), self.pick))
        self.ports = W.QComboBox()
        self.ports.addItems([p.name for p in panel.graph.catalog[kind].ports])
        bar.addWidget(self.ports, 1)
        bar.addWidget(action(ui_text("移除热点"), self.clear_point))
        bar.addWidget(action(ui_text("保存面板"), self.commit, True))
        self.view = MapView(self)
        box.addWidget(self.view, 1)
        self.hint = label()
        box.addWidget(self.hint)
        self.ports.currentIndexChanged.connect(self.redraw)
        self.redraw()

    def clear_point(self):
        self.points.pop(self.ports.currentText(), None)
        self.redraw()

    def pick(self):
        path, _ = W.QFileDialog.getOpenFileName(
            self,
            ui_text("选择面板照片"),
            "",
            ui_text("照片 (*.jpg *.jpeg *.png *.webp *.JPG *.JPEG *.PNG)"),
        )
        if path:
            try:
                self.image = load_image(Path(path))
                self.path = Path(path)
                self.points = {}
                self.redraw()
            except Exception as exc:
                self.hint.setText(str(exc))

    def redraw(self):
        scene = self.view.scene()
        scene.clear()
        self.hint.setText(
            ui_text(
                "选择端口后点击照片定位，再点可移动。已定位 {} 个。保存后应用于本目录同型号节点。"
            ).format(len(self.points))
        )
        if not self.image:
            return
        scene.addPixmap(self.image)
        scene.setSceneRect(C.QRectF(self.image.rect()))
        self.view.fitInView(scene.sceneRect(), C.Qt.KeepAspectRatio)
        for name, (x, y) in self.points.items():
            pos = C.QPointF(x * self.image.width(), y * self.image.height())
            color = "#e27b19" if name == self.ports.currentText() else "#00796e"
            dot = scene.addEllipse(
                -7, -7, 14, 14, G.QPen(G.QColor("white"), 2), G.QBrush(G.QColor(color))
            )
            dot.setPos(pos)
            dot.setFlag(dot.GraphicsItemFlag.ItemIgnoresTransformations)
            t = W.QGraphicsSimpleTextItem(name, dot)
            t.setBrush(G.QColor(color))
            t.setPos(9, -9)

    def commit(self):
        try:
            if not self.path:
                raise ValueError(ui_text("请先选择照片"))
            self.folder.mkdir(parents=True, exist_ok=True)
            data = self.path.read_bytes()
            target = self.folder / (hashlib.sha256(data).hexdigest() + self.path.suffix.lower())
            if not target.exists():
                with target.open("xb") as f:
                    f.write(data)
            save(self.folder / (self.side + ".json"), dict(file=target.name, points=self.points))
            self.accept()
        except Exception as exc:
            self.hint.setText(str(exc))


def configure(panel):
    try:
        panel.check_edit()
        if not panel.host.space.path:
            raise ValueError(ui_text("请先选择实验根目录"))
        uid = panel.selected()
        kind = panel.graph.node(uid).kind
        choice, ok = W.QInputDialog.getItem(
            panel,
            ui_text("面板视图"),
            ui_text("放大到 125% 自动显示照片"),
            [
                ui_text("编辑正面"),
                ui_text("编辑背面"),
                ui_text("显示正面"),
                ui_text("显示背面"),
                ui_text("仅卡片"),
            ],
            0,
            False,
        )
        if not ok:
            return
        side = "back" if choice in (ui_text("编辑背面"), ui_text("显示背面")) else "front"
        if choice in (ui_text("编辑正面"), ui_text("编辑背面")) and not Editor(panel, kind, side).exec():
            return
        if choice != ui_text("仅卡片") and not face(panel.host.space.path, kind, side):
            raise ValueError(ui_text("请先编辑对应面板"))
        panel.sides[uid] = side if choice != ui_text("仅卡片") else None
        view = panel.view
        if view.transform().m11() < 1.25 and choice != ui_text("仅卡片"):
            view.resetTransform()
            view.scale(1.5, 1.5)
        view.render_graph()
        panel.focus(uid)
    except Exception as exc:
        panel.message(exc)
