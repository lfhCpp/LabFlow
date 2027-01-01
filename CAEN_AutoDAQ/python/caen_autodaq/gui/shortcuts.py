"""Desktop-only navigation and placement. No instrument calls."""

from pathlib import Path

from labflow.topology import keywords, read_json
from labflow.workspace import save, settings
from PySide6 import QtCore as C
from PySide6 import QtGui as G
from PySide6 import QtWidgets as W

from .i18n import model_text, ui_text

Qt = C.Qt


def recent(panel):
    try:
        rows = read_json(settings().with_name("Recent.json"))
        root = str(panel.host.space.path)
        return (
            [
                r
                for r in rows
                if isinstance(r, dict)
                and r.get("root") == root
                and isinstance(r.get("name"), str)
                and isinstance(r.get("path"), str)
                and Path(r["path"]).is_absolute()
            ][:8]
            if isinstance(rows, list)
            else []
        )
    except (OSError, ValueError):
        return []


def remember(panel):
    if not panel.filename:
        return
    try:
        file = settings().with_name("Recent.json")
        file.parent.mkdir(parents=True, exist_ok=True)
        path = str(Path(panel.filename).resolve())
        rows = [r for r in recent(panel) if r["path"] != path]
        save(file, [dict(name=panel.graph.name, path=path, root=str(panel.host.space.path)), *rows[:7]])
    except OSError:
        pass


def populate(menu, panel):
    if hasattr(menu, "reuse_submenu"):
        menu.reuse_submenu.deleteLater()
        del menu.reuse_submenu
    menu.clear()
    rows = recent(panel)
    for r in rows:
        path = Path(r["path"])
        title = r["name"] if r["name"] == path.parent.name else r["name"] + "  ·  " + path.parent.name
        action = menu.addAction(title.replace("&", "&&"))
        action.setToolTip(str(path))
        action.setEnabled(path.is_file())
        action.triggered.connect(lambda checked=False, p=str(path): panel.new(p))
    if menu.actions():
        from .wiring_ui import t

        menu.addSeparator()
        reuse = W.QMenu(t("复用为新实验", "Reuse as new experiment"), menu)
        menu.reuse_submenu = reuse
        menu.addMenu(reuse)
        for row in rows:
            file = Path(row["path"])
            action = reuse.addAction((row["name"] + "  ·  " + file.parent.name).replace("&", "&&"))
            action.setEnabled(file.is_file())
            action.triggered.connect(lambda checked=False, src=str(file): panel.reuse_dialog(src))
    if not menu.actions():
        menu.addAction(ui_text("暂无最近实验")).setEnabled(False)


def quick_add(panel, cursor=None):
    from .workspace_ui import icon, model_icon

    view = panel.view
    if cursor is None:
        cursor = view.viewport().mapFromGlobal(G.QCursor.pos())
    if not view.viewport().rect().contains(cursor):
        cursor = view.viewport().rect().center()
    point = view.mapToScene(cursor)
    dlg = W.QDialog(panel, Qt.Popup)
    dlg.setObjectName("quickAdd")
    box = W.QVBoxLayout(dlg)
    search = W.QLineEdit()
    search.setPlaceholderText(ui_text("输入型号或功能，回车添加"))
    results = W.QListWidget()
    box.addWidget(search)
    box.addWidget(results)
    models = [
        (key, model_text(m, m.name), keywords(m), model_icon(key, m))
        for key, m in panel.models().items()
        if m.id not in panel.host.disabled
    ]

    def update():
        results.clear()
        q = search.text().strip().casefold()
        parts = q.split()
        hits = [
            (key, name, glyph)
            for key, name, terms, glyph in models
            if all(t in terms or t in name.casefold() for t in parts)
        ]
        hits.sort(key=lambda r: (r[0].casefold() != q, q not in r[1].casefold()))
        for key, name, glyph in hits:
            item = W.QListWidgetItem(icon(glyph), name)
            item.setData(Qt.UserRole, key)
            item.setSizeHint(C.QSize(240, 32))
            results.addItem(item)
        if hits:
            results.setCurrentRow(0)
        else:
            results.addItem(ui_text("无匹配模块"))
            results.item(0).setFlags(Qt.NoItemFlags)

    def pick():
        if results.currentItem() and results.currentItem().data(Qt.UserRole):
            dlg.accept()

    search.textChanged.connect(update)
    search.returnPressed.connect(pick)
    results.itemClicked.connect(pick)
    results.itemActivated.connect(pick)
    for key, delta in [(Qt.Key_Down, 1), (Qt.Key_Up, -1)]:
        hot = G.QShortcut(G.QKeySequence(key), dlg)
        hot.activated.connect(
            lambda step=delta: results.setCurrentRow(
                max(0, min(results.count() - 1, results.currentRow() + step))
            )
        )
    update()
    dlg.resize(330, 310)
    pos = view.viewport().mapToGlobal(cursor)
    screen = (G.QGuiApplication.screenAt(pos) or view.screen()).availableGeometry()
    dlg.move(
        max(screen.left(), min(pos.x(), screen.right() - dlg.width())),
        max(screen.top(), min(pos.y(), screen.bottom() - dlg.height())),
    )
    search.setFocus()
    revision = panel.revision()
    if dlg.exec():
        if panel.revision() == revision:
            panel.add(results.currentItem().data(Qt.UserRole), point)
        else:
            panel.message(ui_text("画布已变化，请重新读取"))
    dlg.deleteLater()
    view.setFocus()
