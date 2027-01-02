"""LabFlow desktop chrome. Scope styles to the canvas, leaving instrument windows independent."""

from functools import lru_cache
from html import escape
from pathlib import Path

from labflow.detectors import KINDS
from PySide6 import QtCore as C
from PySide6 import QtGui as G
from PySide6 import QtWidgets as W
from PySide6.QtSvg import QSvgRenderer

from . import shortcuts
from .common import action, label
from .i18n import (
    experiment_name,
    model_text,
    node_name,
    select_language,
    status_text,
    ui_text,
    warning_text,
)

Qt = C.Qt
BLUE = "#285ed7"
INK = "#49596f"
PATHS = {
    "mark": "M2 12h4l3-8 5 16 3-8h5",
    "scope": "M3 4h18v14H3z M6 11h2l2-4 3 8 2-4h3 M9 21h6",
    "generator": "M2 12c4-18 6 18 10 0s6 18 10 0",
    "dt5740": "M4 5h16v14H4z M8 2v3m4-3v3m4-3v3M8 19v3m4-3v3m4-3v3M1 9h3m-3 6h3m16-6h3m-3 6h3M8 14v-4h4v4h4v-4",
    "amp": "M6 4v16l14-8z M1 12h5m14 0h3 M9 10h3m-1.5-1.5v3",
    "detector": "M12 3a9 9 0 1 0 .01 0 M12 8a4 4 0 1 0 .01 0 M12 1v4m0 14v4M1 12h4m14 0h4",
    "splitter": "M2 12h7l5-6h7m-12 6 5 6h7m-4-15 4 3-4 3m0 6 4 3-4 3",
    "supply": "M14 2 4 14h7l-1 8 10-13h-7z",
    "software": "M2 4h20v16H2z M2 9h20 M6 6.5h.1 M9 6.5h.1 M6 15h3l2-3 3 5 2-2h2",
    "app_studio": "M3 3v17h18 M7 16v-4m4 4V6m4 10V9m4 7V4",
    "mcp": "M9 7 4 12l5 5m6-10 5 5-5 5M14 4l-4 16",
    "module": "M12 2 2 7v10l10 5 10-5V7z M2 7l10 5 10-5 M12 12v10",
    "save": "M4 3h13l4 4v14H3V3z M8 3v6h8V3M7 21v-8h10v8",
    "undo": "M4 5v7h7M4 12c5-7 17-8 17 6",
    "fit": "M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6M8 8h8v8H8z",
    "plus": "M4 12h16M12 4v16",
    "minus": "M4 12h16",
    "search": "M10 3a7 7 0 1 0 .01 0M15 15l6 6",
    "folder": "M2 6V4h7l3 3h10v13H2V6zM2 10h20",
    "plug": "M8 2v6m8-6v6M5 8h14v3a7 7 0 0 1-14 0zM12 18v4",
    "settings": "M3 6h5m4 0h9M3 12h11m4 0h3M3 18h3m4 0h11M8 4h4v4H8zM14 10h4v4h-4zM6 16h4v4H6z",
    "side": "M3 4h18v16H3z M15 4v16",
    "folded": "M9 6l6 6-6 6",
    "opened": "M6 9l6 6 6-6",
    "library": "M3 3v18M8 3v18M13 4l6-1 3 17-6 1z",
    "edit": "M4 16 17 3l4 4-13 13-5 1z M14 6l4 4",
    "trash": "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
    "log": "M4 3h16v18H4zM8 8h8M8 12h8M8 16h4",
    "photo": "M2 7h5l2-3h6l2 3h5v13H2z M12 9a4 4 0 1 0 .01 0",
    "target": "M12 3a9 9 0 1 0 .01 0M12 8a4 4 0 1 0 .01 0M12 12l9-9",
    "panel": "M3 5h18v14H3zM3 9h18M9 9v10",
    "more": "M4 12h.1M12 12h.1M20 12h.1",
}


@lru_cache(maxsize=128)
def icon(key, color=INK):
    data = PATHS.get(key, PATHS["module"])
    fill = '<rect x="0" y="0" width="24" height="24" rx="5" fill="#285ed7"/>' if key == "mark" else ""
    weight = 3.6 if key == "more" else 1.75
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{fill}<path d="{data}" fill="none" stroke="{color}" stroke-width="{weight}" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    pix = G.QPixmap(72, 72)
    pix.fill(Qt.transparent)
    painter = G.QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return G.QIcon(pix)


def model_icon(key, m):
    if key in KINDS:
        return "detector"
    if m.role in ("n14xx", "mhv4"):
        return "supply"
    if m.role in ("caen_dig2", "visa_awg", "visa_scope"):
        return {"caen_dig2": "dt5740", "visa_awg": "generator", "visa_scope": "scope"}[m.role]
    if key == "mpr16":
        return "amp"
    return key if key in PATHS else "amp" if key == "csa" else m.role or "module"


def button(key, tip, cmd, caption="", role="tool"):
    b = action(caption, cmd)
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setObjectName(role)
    b.setCursor(Qt.PointingHandCursor)
    if key:
        b.setIcon(icon(key, "white" if role == "accent" else INK))
    b.setIconSize(C.QSize(17, 17))
    if not caption:
        b.setFixedSize(29, 29)
    return b


def title(value, role="heading"):
    w = label(value)
    w.setObjectName(role)
    w.setWordWrap(False)
    return w


def strip(parent, name, height=44):
    w = W.QFrame()
    w.setObjectName(name)
    w.setFixedHeight(height)
    parent.addWidget(w)
    line = W.QHBoxLayout(w)
    line.setContentsMargins(13, 0, 12, 0)
    line.setSpacing(5)
    return line


def panel(parent, name):
    widget = W.QFrame()
    widget.setObjectName(name)
    parent.addWidget(widget)
    col = W.QVBoxLayout(widget)
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(0)
    return widget, col


def menu(caption, entries, key=None):
    b = button(key, caption, lambda: None, caption if not key else "")
    popup = W.QMenu(b)
    popup.setObjectName("commands")
    for entry in entries:
        if not entry:
            popup.addSeparator()
            continue
        if isinstance(entry, W.QMenu):
            entry.setParent(popup, entry.windowFlags())
            popup.addMenu(entry)
            continue
        name, fn, *short = entry
        a = popup.addAction(name)
        a.triggered.connect(lambda checked=False, fn=fn: fn())
        if short:
            a.setShortcut(G.QKeySequence(short[0]))
            a.setShortcutContext(Qt.WindowShortcut)
            b.addAction(a)
    b.setMenu(popup)
    return b


@lru_cache
def fonts():
    base = Path("/mnt/c/Windows/Fonts")
    for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "segoeuib.ttf"):
        if (base / name).is_file():
            G.QFontDatabase.addApplicationFont(str(base / name))


STYLE = """
#desk, #desk QWidget {background:#ffffff;color:#253146;font:13px 'Segoe UI','Microsoft YaHei','Noto Sans CJK SC','DejaVu Sans'}
#desk QFrame#mast,#desk QFrame#bar{border:none;border-bottom:1px solid #dce1e9}
#desk QFrame#left{border-right:1px solid #dce1e9}
#desk QFrame#right{border-left:1px solid #dce1e9}
#desk QFrame#foot,#desk QFrame#activities{border-top:1px solid #dce1e9}
#desk QLabel{background:transparent;border:none}
#desk QLabel#brand{font-size:18px;font-weight:bold;color:#17243b}
#desk QLabel#heading{font-weight:bold;font-size:14px;color:#192538}
#desk QLabel#muted{font-size:12px;color:#5c6b80}
#desk QLabel#state{font-size:12px;color:#285ed7}
#desk QPushButton{background:transparent;border:1px solid transparent;border-radius:4px;padding:5px 7px;min-height:16px}
#desk QPushButton::menu-indicator{image:none;width:0}
#desk QPushButton:hover,#desk QPushButton:pressed{background:#eef2f8;color:#18376a}
#desk QPushButton#secondary{border-color:#d8dfe9;padding:6px 9px}
#desk QPushButton#accent{background:#285ed7;color:white;padding:6px 12px;font-weight:bold}
#desk QPushButton#accent:hover{background:#174fc2}
#desk QPushButton#accent:disabled{background:#edf1f6;color:#65768b}
#desk QPushButton#stop{background:#b82035;color:white}
#desk QPushButton:disabled{color:#a5adbb}
#desk QLineEdit{background:#f6f8fb;border:1px solid #e2e7ee;padding:6px 4px;border-radius:5px;selection-background-color:#285ed7}
#desk QLineEdit:focus{background:white;border-color:#7397f3}
#desk QListWidget{border:none;outline:none;padding:0 7px}
#desk QListWidget::item{padding-left:7px;border-radius:4px}
#desk QListWidget::item:hover{background:#f1f4f9}
#desk QListWidget::item:selected{background:#e9f0ff;color:#1f54c7}
#desk QTextBrowser,#desk QPlainTextEdit{border:none;padding:5px 10px;selection-background-color:#2861cf}
#desk QPlainTextEdit{font-size:12px;color:#47556c}
#desk QScrollBar:vertical{width:8px;background:transparent}
#desk QScrollBar::handle:vertical{background:#cbd3de;border-radius:3px;min-height:26px}
#desk QScrollBar::add-line:vertical,#desk QScrollBar::sub-line:vertical{height:0}
#desk QScrollBar::add-page:vertical,#desk QScrollBar::sub-page:vertical{background:none}
#desk QCheckBox{spacing:6px;color:#415068}
#desk QMenu#commands{background:white;border:1px solid #d9dfe8;padding:5px}
#desk QMenu#commands::item{padding:6px 24px 6px 12px}
#desk QMenu#commands::item:selected{background:#e9f0ff;color:#1f54c7}
#desk QMenu#commands::separator{height:1px;background:#e3e7ef;margin:4px}
"""


def header(host, outer):
    fonts()
    host.centralWidget().setObjectName("desk")
    host.centralWidget().setStyleSheet(STYLE)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    bar = strip(outer, "mast", 50)
    mark = icon("mark", "#ffffff")
    host.setWindowIcon(mark)
    logo = label()
    logo.setPixmap(mark.pixmap(26, 26))
    bar.addWidget(logo)
    bar.addWidget(title("LabFlow", "brand"))
    bar.addSpacing(17)
    from . import local_state, navigation
    from .wiring_ui import t

    recent = W.QMenu(ui_text("最近实验"), host)
    recent.setToolTipsVisible(True)
    recent.aboutToShow.connect(lambda: shortcuts.populate(recent, host.canvas))
    bar.addWidget(
        menu(
            ui_text("文件"),
            [
                (ui_text("新建实验"), lambda: host.canvas.new(), "Ctrl+N"),
                (ui_text("打开…"), lambda: host.canvas.open_file(), "Ctrl+O"),
                recent,
                (t("恢复未保存草稿…", "Recover draft…"), lambda: local_state.recover(host.canvas)),
                (ui_text("从当前实验新建…"), lambda: host.canvas.reuse_dialog()),
                (ui_text("保存"), lambda: host.canvas.save(), "Ctrl+S"),
                (ui_text("另存为…"), lambda: host.canvas.save(True), "Ctrl+Shift+S"),
                (ui_text("重命名…"), lambda: host.canvas.rename(), "F2"),
                None,
                (ui_text("选择实验根目录…"), host.choose_root),
                (ui_text("打开实验目录"), host.open_root),
            ],
        )
    )
    bar.addWidget(
        menu(
            ui_text("编辑"),
            [
                (ui_text("撤销"), lambda: host.canvas.undo(), "Ctrl+Z"),
                (t("重做", "Redo"), lambda: host.canvas.undo(True), "Ctrl+Y"),
                (t("查找定位…", "Find on canvas…"), lambda: navigation.find(host.canvas), "Ctrl+F"),
                (ui_text("快速添加"), lambda: shortcuts.quick_add(host.canvas)),
                (ui_text("复制仪器"), lambda: host.canvas.duplicate(), "Ctrl+D"),
                (ui_text("编辑属性"), lambda: host.canvas.edit()),
                (ui_text("删除所选"), lambda: host.canvas.remove()),
                None,
            ],
        )
    )
    bar.addWidget(
        menu(
            ui_text("视图"),
            [
                ("Language / 语言…", lambda: select_language(host)),
                None,
                (ui_text("适合窗口"), lambda: host.canvas.view.fit(), "Ctrl+0"),
                (ui_text("放大"), lambda: host.canvas.view.zoom(1.25), "Ctrl++"),
                (ui_text("缩小"), lambda: host.canvas.view.zoom(0.8), "Ctrl+-"),
                None,
                (
                    ui_text("切换模块库"),
                    lambda: host.canvas.left.setVisible(host.canvas.left.isHidden()),
                    "Ctrl+1",
                ),
                (
                    ui_text("切换属性栏"),
                    lambda: host.canvas.right.setVisible(host.canvas.right.isHidden()),
                    "Ctrl+2",
                ),
            ],
        )
    )
    bar.addWidget(button(None, ui_text("管理插件"), host.plugins, ui_text("插件")))
    bar.addWidget(
        button(
            "library",
            ui_text("切换模块库 · Ctrl+1"),
            lambda: host.canvas.left.setVisible(host.canvas.left.isHidden()),
            ui_text("模块库"),
        )
    )
    bar.addStretch()
    host.task_toggle = button(
        None,
        ui_text("实验"),
        lambda: host.canvas.tasks.setVisible(host.canvas.tasks.isHidden()),
        ui_text("实验"),
    )
    bar.addWidget(host.task_toggle)
    bar.addSpacing(9)
    host.supervised.setText(ui_text("监督模式"))
    host.supervised.setToolTip(ui_text("逐次确认或批准限定范围内的扫描"))
    bar.addWidget(host.supervised)
    bar.addSpacing(9)
    host.find_devices = button(
        "plug", ui_text("设备连接管理"), host.manage_devices, ui_text("连接管理"), "accent"
    )
    bar.addWidget(host.find_devices)
    host.emergency = button(
        None,
        ui_text("停止受管输出与采集，锁存至人工解除"),
        host.emergency_action,
        ui_text("急停"),
        "stop",
    )
    host.emergency.setStyleSheet(
        "QPushButton {background:#b5232c;color:white;font-weight:600;border:0;border-radius:4px;padding:5px 13px;} QPushButton:hover{background:#921920;}"
    )
    bar.addWidget(host.emergency)
    host.stop = button(None, ui_text("停止采集"), host.stop_capture, ui_text("停止采集"), "stop")
    host.stop.hide()
    bar.addWidget(host.stop)
    host.end = button(None, ui_text("结束当前记录"), host.end_record, ui_text("中止记录"), "stop")
    bar.addWidget(host.end)
    host.link = title("MCP", "muted")
    host.location = title("", "muted")
    host.location.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    host.watch = C.QTimer(host)
    host.watch.timeout.connect(host.reload_library)
    host.watch.start(1400)


def layout(p, library):
    from .photos import configure
    from .software import register

    host = p.host
    base = W.QVBoxLayout(p)
    base.setContentsMargins(0, 0, 0, 0)
    base.setSpacing(0)
    body = W.QHBoxLayout()
    body.setSpacing(0)
    base.addLayout(body, 1)
    p.left, col = panel(body, "left")
    p.left.setFixedWidth(223)
    p.left.hide()
    line = strip(col, "bar")
    line.addWidget(title(ui_text("模块库")), 1)
    line.addWidget(
        menu(
            ui_text("导入与导出"),
            [(ui_text("导入仪器 JSON…"), p.import_dialog), (ui_text("导出所选定义…"), p.export_part)],
            "more",
        )
    )
    line.addWidget(
        menu(
            ui_text("添加模块"),
            [(ui_text("自定义仪器…"), p.create), (ui_text("软件或 MCP 服务…"), lambda: register(p))],
            "plus",
        )
    )
    search = strip(col, "search", 53)
    p.search = W.QLineEdit()
    p.search.setPlaceholderText(ui_text("搜索名称、型号或功能"))
    p.search.addAction(icon("search", "#78869b"), W.QLineEdit.LeadingPosition)
    p.search.setClearButtonEnabled(True)
    search.addWidget(p.search)
    p.lib = library()
    p.lib.setDragEnabled(True)
    p.lib.open_groups = saved_groups()
    p.lib.search_closed = set()
    p.lib.sections = []
    p.lib.itemClicked.connect(lambda i: toggle_group(p, i))
    p.lib.toggle = lambda i: toggle_group(p, i)
    p.lib.setIconSize(C.QSize(19, 19))
    p.lib.itemDoubleClicked.connect(lambda i: p.add(i.data(Qt.UserRole)) if i.data(Qt.UserRole) else None)
    col.addWidget(p.lib, 1)
    p.search.textChanged.connect(lambda: filter_items(p, reset=True))

    def add_result():
        for i in range(p.lib.count()):
            item = p.lib.item(i)
            if not item.isHidden() and item.data(Qt.UserRole):
                p.add(item.data(Qt.UserRole))
                p.view.setFocus()
                break

    p.search.returnPressed.connect(add_result)
    line = strip(col, "activities", 50)
    line.addWidget(
        button("plus", ui_text("添加软件或 MCP 服务"), lambda: register(p), ui_text("软件 / MCP"))
    )
    line.addWidget(button(None, ui_text("创建自定义仪器"), p.create, ui_text("自定义")))
    mid = W.QVBoxLayout()
    mid.setSpacing(0)
    body.addLayout(mid, 1)
    line = strip(mid, "bar")
    p.canvas_tools = line.parentWidget()
    line.addWidget(button("plus", ui_text("快速添加 · A"), lambda: shortcuts.quick_add(p)))
    p.title = title("")
    p.title.setMinimumWidth(60)
    p.title.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    line.addWidget(p.title, 1)
    line.addWidget(button("edit", ui_text("重命名 · F2"), p.rename))
    line.addWidget(button("save", ui_text("保存 · Ctrl+S"), p.save))
    p.undo_btn = button("undo", ui_text("撤销 · Ctrl+Z"), p.undo)
    line.addWidget(p.undo_btn)
    from .wiring_ui import toolbar

    line.addWidget(toolbar(p))
    line.addSpacing(9)
    line.addWidget(button("minus", ui_text("缩小"), lambda: p.view.zoom(0.8)))
    p.zoom_value = button(
        None, ui_text("还原至 100%"), lambda: p.view.zoom(1 / p.view.transform().m11()), "100%"
    )
    p.zoom_value.setFixedWidth(58)
    line.addWidget(p.zoom_value)
    line.addWidget(button("plus", ui_text("放大"), lambda: p.view.zoom(1.25)))
    line.addWidget(button("fit", ui_text("适合窗口 · Ctrl+0"), p.view.fit))
    line.addWidget(
        button("side", ui_text("切换属性栏 · Ctrl+2"), lambda: p.right.setVisible(p.right.isHidden()))
    )
    from .tasks import Tasks

    p.tasks = Tasks(p)
    p.tasks.toggle_button = host.task_toggle
    mid.addWidget(p.view, 1)
    from . import local_state
    from .wiring_ui import t

    welcome = p.view.welcome = W.QWidget(p.view)
    welcome.setObjectName("welcome")
    welcome.setStyleSheet("""
        QWidget#welcome {background:#f5f7fa}
        QPushButton#startRow {background:#f5f7fa;border:none;padding:0;min-height:42px}
        QPushButton#startRow:hover {background:#e4edfb}
        QPushButton#startRow::menu-indicator {width:0}
        QLabel {background:transparent;color:#334761;font-size:14px}
        QLabel#keyHint {font-size:12px;color:#65758b}
    """)
    intro = W.QVBoxLayout(welcome)
    intro.setContentsMargins(0, 0, 0, 0)
    intro.setSpacing(2)

    def start_row(key, caption, callback=None, hint=""):
        b = W.QPushButton(welcome)
        b.setObjectName("startRow")
        b.setAccessibleName(caption)
        b.setFocusPolicy(Qt.NoFocus)
        b.setMinimumWidth(244)
        b.setCursor(Qt.PointingHandCursor)
        if callback:
            b.clicked.connect(callback)
        row = W.QHBoxLayout(b)
        row.setContentsMargins(14, 0, 14, 0)
        row.setSpacing(12)
        glyph = W.QLabel()
        glyph.setPixmap(icon(key).pixmap(18, 18))
        label = W.QLabel(caption)
        key_hint = W.QLabel(hint)
        key_hint.setObjectName("keyHint")
        key_hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        for item in (glyph, label, key_hint):
            item.setAttribute(Qt.WA_TransparentForMouseEvents)
            row.addWidget(item, int(item is label))
        intro.addWidget(b)
        return b

    start_row("plus", t("添加仪器", "Add instrument"), lambda: shortcuts.quick_add(p), "A")
    start_row("folder", ui_text("打开实验"), p.open_file, "Ctrl+O")
    recent = start_row("log", t("最近实验与复用", "Recent and reuse"), hint="›")
    popup = W.QMenu(recent)
    popup.setObjectName("commands")
    recent.setMenu(popup)
    popup.aboutToShow.connect(lambda: shortcuts.populate(popup, p))
    p.recover_btn = start_row("undo", t("恢复草稿", "Recover draft"), lambda: local_state.recover(p))
    p.recover_btn.setVisible(bool(local_state.drafts(p)))
    welcome.adjustSize()
    p.right, col = panel(body, "right")
    p.right.setFixedWidth(264)
    p.right.hide()
    p.inspected = None
    line = strip(col, "bar")
    p.inspect_title = title(ui_text("实验概览"))
    line.addWidget(p.inspect_title, 1)
    p.edit_btn = button("edit", ui_text("编辑属性"), p.edit)
    p.delete_btn = button("trash", ui_text("删除所选"), p.remove)
    line.addWidget(p.edit_btn)
    line.addWidget(p.delete_btn)
    p.desc = W.QTextBrowser()
    p.desc.setOpenLinks(False)
    p.desc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    col.addWidget(p.desc, 3)
    p.commands, ops = panel(col, "commandsPane")
    ops.setContentsMargins(12, 6, 12, 14)
    ops.setSpacing(6)
    p.open_panel = button(
        "panel",
        ui_text("打开控制面板"),
        lambda: host.open_panel(p.selected()),
        ui_text("打开面板"),
        "secondary",
    )
    p.bind = button("plug", ui_text("绑定或解除设备"), p.binding, ui_text("绑定设备"), "secondary")
    p.photo_button = button(
        "photo", ui_text("配置正面或背面示意图与接线热点"), lambda: configure(p), ui_text("示意图与接口")
    )
    p.expand = button(None, ui_text("显示或隐藏未使用的接口"), p.toggle_ports, ui_text("展开接口"))
    ops.addWidget(p.open_panel)
    ops.addWidget(p.bind)
    pair = W.QHBoxLayout()
    pair.addWidget(p.photo_button)
    pair.addWidget(p.expand)
    ops.addLayout(pair)
    p.abort = button(None, ui_text("取消任务"), p.tek.cancel_tek, ui_text("取消泰克任务"), "stop")
    p.abort.setEnabled(False)
    p.abort.hide()
    mid.addWidget(p.abort)
    p.feed = W.QPlainTextEdit()
    p.feed.setReadOnly(True)
    p.feed.setMaximumBlockCount(100)
    p.feed.setPlaceholderText(ui_text("暂无操作"))
    p.timeline = LogTime(p.feed.document())
    base.addWidget(p.feed)
    p.feed.setFixedHeight(125)
    p.feed.hide()
    bottom = strip(base, "foot", 32)
    bottom.addWidget(button("folder", ui_text("打开实验目录"), host.open_root))
    bottom.addWidget(host.location, 2)
    p.hint = title("", "muted")
    p.hint.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    bottom.addWidget(p.hint, 2)
    p.activity = button(
        "log", ui_text("操作记录"), lambda: p.feed.setVisible(p.feed.isHidden()), ui_text("暂无操作")
    )
    p.activity.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    bottom.addWidget(p.activity, 4)
    p.count = title("", "muted")
    bottom.addWidget(p.count)
    bottom.addSpacing(14)
    bottom.addWidget(host.link)


class LogTime(G.QSyntaxHighlighter):
    def highlightBlock(self, value):
        if len(value) > 8 and value[2] == ":":
            self.setFormat(0, 8, G.QColor("#8490a2"))


# Stable group IDs are local UI preferences, independent of the experiment and display language.
LIBRARY_GROUPS = {
    "daq": ("采集卡", ("dt5740", "caen_dig2")),
    "hv": ("电源与高压", ("n14xx", "mhv4", "supply")),
    "scope": ("示波器", ("scope", "visa_scope")),
    "generator": ("信号发生器", ("generator", "visa_awg")),
    "logic": ("逻辑与时序", ("n1081b", "logic")),
    "detectors": ("通用探测器", tuple(KINDS)),
    "signal": ("信号链", ()),
    "other": ("其他仪器", ()),
    "apps": ("软件与服务", ("software", "mcp")),
}


def library_group(m):
    for group, (_, roles) in LIBRARY_GROUPS.items():
        if (m.role or m.id) in roles:
            return group
    return "other" if m.actions else "signal"


def saved_groups():
    from labflow.topology import read_json
    from labflow.workspace import settings

    try:
        values = read_json(settings().with_name("Library.json"))["expanded"]
        return {k for k in LIBRARY_GROUPS if k in values} if isinstance(values, list) else set()
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def toggle_group(p, item):
    from labflow.workspace import save, settings

    group = item.data(Qt.UserRole + 2)
    if not group:
        return
    if p.search.text().strip():
        p.lib.search_closed.symmetric_difference_update([group])
    else:
        p.lib.open_groups.symmetric_difference_update([group])
        try:
            path = settings().with_name("Library.json")
            path.parent.mkdir(parents=True, exist_ok=True)
            save(path, {"expanded": sorted(p.lib.open_groups)})
        except OSError:
            pass  # The current session still works with read-only preferences.
    filter_items(p)


def reveal_model(p, key):
    p.search.clear()
    for head, children in p.lib.sections:
        for item in children:
            if item.data(Qt.UserRole) == key:
                if item.isHidden():
                    toggle_group(p, head)
                p.lib.setCurrentItem(item)
                p.lib.scrollToItem(item)
                return


def library_items(p):
    from labflow.topology import keywords

    selected = p.lib.currentItem()
    last = selected.data(Qt.UserRole) if selected else None
    p.lib.clear()
    p.lib.sections = []
    groups = {k: [] for k in LIBRARY_GROUPS}
    for key, m in p.models().items():
        if m.id not in p.host.disabled:
            groups[library_group(m)].append((key, m))
    for group, items in groups.items():
        if not items:
            continue
        h = W.QListWidgetItem()
        h.setFlags(Qt.ItemIsEnabled)
        h.setData(Qt.UserRole + 2, group)
        h.setSizeHint(C.QSize(160, 36))
        h.setForeground(G.QColor("#45556b"))
        font = p.lib.font()
        font.setPixelSize(13)
        font.setBold(True)
        h.setFont(font)
        p.lib.addItem(h)
        children = []
        p.lib.sections.append((h, children))
        for key, m in items:
            item = W.QListWidgetItem(
                icon(model_icon(key, m), BLUE if m.actions else INK), model_text(m, m.name)
            )
            item.setData(Qt.UserRole, key)
            item.setData(
                Qt.UserRole + 1,
                (model_text(m, m.name) + " " + key).casefold() + " " + keywords(m),
            )
            item.setSizeHint(C.QSize(165, 36))
            item.setToolTip(
                model_text(m, m.name) + "\n" + (model_text(m, m.note) or ui_text("拖入画布或双击添加"))
            )
            children.append(item)
            p.lib.addItem(item)
            if key == last:
                p.lib.setCurrentItem(item)
    filter_items(p)


def filter_items(p, reset=False):
    terms = p.search.text().casefold().split()
    if reset:
        p.lib.search_closed.clear()
    for head, children in p.lib.sections:
        group = head.data(Qt.UserRole + 2)
        expanded = group not in p.lib.search_closed if terms else group in p.lib.open_groups
        name = ui_text(LIBRARY_GROUPS[group][0])
        count = 0
        for item in children:
            match = all(t in name.casefold() or t in item.data(Qt.UserRole + 1) for t in terms)
            count += match
            item.setHidden(not (expanded and match))
        head.setHidden(not count)
        head.setText(f"{name}   {count}")
        head.setIcon(icon("opened" if expanded else "folded", "#62738b"))
    if reset:
        p.lib.scrollToTop()


def inspect(p, colors, signals):
    uid = p.selected()
    if uid != p.inspected:
        p.inspected = uid
        p.right.setVisible(bool(uid))
    n = next((n for n in p.graph.nodes if n.id == uid), None)
    w = next((w for w in p.graph.cables if w.id == uid), None)
    group = next((r for r in p.graph.groups if r.id == uid), None)
    bundle = p.graph.bundles.get(uid)
    p.desc.setToolTip("")
    p.inspect_title.setText(
        ui_text("模块属性") if n else ui_text("连线属性") if w else ui_text("实验概览")
    )
    for b in (p.edit_btn, p.delete_btn):
        b.setVisible(bool(n or w or group or bundle))
    p.commands.setVisible(bool(n))
    p.bind.setVisible(bool(n and p.actions(n)))
    p.bind.setText(ui_text("解除绑定") if uid in p.bindings else ui_text("绑定设备"))
    p.expand.setVisible(bool(n and len(p.graph.catalog[n.kind].ports) > 8))
    p.expand.setText(ui_text("收起接口") if uid in p.expanded else ui_text("展开接口"))
    p.open_panel.setEnabled(bool(n and n.kind not in p.host.disabled))
    p.photo_button.setVisible(bool(n and p.graph.catalog[n.kind].role not in ("software", "mcp")))

    def head(t):
        return '<p style="font-size:16px;font-weight:600;margin:8px 0">' + escape(t) + "</p>"

    def sub(t):
        return (
            '<p style="font-size:12px;font-weight:600;margin-top:16px;margin-bottom:5px;color:#728096">'
            + escape(t)
            + "</p>"
        )

    def row(a, b, color=INK):
        return f'<tr><td width="72" style="color:#6c7b92">{escape(a)}</td><td style="color:{color}">{escape(b)}</td></tr>'

    def table(s):
        return '<table width="100%" cellspacing="0" cellpadding="4">' + s + "</table>"

    if bundle:
        html = head(bundle[0].name or f"×{len(bundle)}") + table(
            "".join(
                row(x.logical or "—", x.output + " → " + x.input + (" ×" if x.excluded else ""))
                for x in bundle
            )
        )
    elif group:
        html = head(group.name) + table(
            "".join(
                row(p.graph.node(k).name, status_text(p.status(p.graph.node(k)))) for k in group.members
            )
        )
    elif n:
        m = p.graph.catalog[n.kind]
        html = head(node_name(n, m))
        details = row(ui_text("型号"), model_text(m, m.name)) if n.name != m.name else ""
        details += row(ui_text("状态"), status_text(p.status(n)), BLUE if uid in p.bindings else INK)
        if uid in p.bindings:
            details += row(ui_text("序列号"), p.bindings[uid])
        html += table(details)
        if p.activity_log.get(uid):
            html += sub(ui_text("操作记录")) + "<br>".join(
                escape(s) for s in reversed(p.activity_log[uid])
            )
        for direction, t in [("in", ui_text("输入")), ("out", ui_text("输出"))]:
            ports = [port for port in m.ports if port.direction == direction]
            if ports:
                html += sub(f"{t} ({len(ports)})") + table(
                    "".join(
                        f'<tr><td width="17" style="color:{colors[v.signal]}">●</td><td>{escape(model_text(m, v.name))}</td><td align="right" style="color:#77849a">{signals[v.signal]}</td></tr>'
                        for v in ports
                    )
                )
        if n.note or m.note:
            html += sub(ui_text("备注")) + escape(n.note or model_text(m, m.note))
        p.desc.setToolTip(ui_text("节点 ID  ") + n.id)
    elif w:
        html = head(w.name or ui_text("信号线")) + table(
            row(ui_text("起点"), p.graph.node(w.source).name + " · " + w.output)
            + row(ui_text("终点"), p.graph.node(w.target).name + " · " + w.input)
        )
        if w.logical or w.excluded:
            from .wiring_ui import t

            html += (
                sub(t("逻辑通道", "Logical ID"))
                + escape(w.logical or "—")
                + (t(" · 排除", " · Excluded") if w.excluded else "")
            )
        if w.id in p.graph.warnings:
            html += sub(ui_text("请核对接线")) + escape(
                ", ".join(warning_text(v) for v in p.graph.warnings[w.id])
            )
        if w.note:
            html += sub(ui_text("备注")) + escape(w.note)
    else:
        html = head(experiment_name(p.graph.name))
        if p.graph.context.goal:
            html += sub(ui_text("目标")) + escape(p.graph.context.goal)
        html += sub(ui_text("信号类型")) + table(
            "".join(
                f'<tr><td width="17" style="color:{colors[k]}">●</td><td>{escape(v)}</td></tr>'
                for k, v in signals.items()
            )
        )
    for rel in p.graph.relations:
        if not uid or uid in rel.members or (group and set(group.members) & set(rel.members)):
            html += sub(rel.name) + " · ".join(escape(p.graph.node(k).name) for k in rel.members)
            html += "<br>" + escape(
                rel.type
                + (" · CLK " + rel.clock + " · TRG " + rel.trigger if rel.type == "synchronized" else "")
                + " "
                + rel.note
            )
    if getattr(p, "_last_html", None) != html:
        p.desc.setHtml(html)
        p._last_html = html


DIALOG_STYLE = """
QWidget{background:white;color:#253146;font:13px 'Segoe UI','Microsoft YaHei','Noto Sans CJK SC','DejaVu Sans'}
QLabel{background:transparent}
QLabel#metric{font-size:16px;font-weight:bold;color:#182944}
QLabel#muted{font-size:12px;color:#60728c}
QPushButton,QSpinBox,QDoubleSpinBox,QComboBox,QLineEdit{background:white;border:1px solid #d2dbe8;border-radius:4px;padding:6px 9px;min-height:17px}
QPushButton:hover{background:#f3f6fa;border-color:#a3b6d1}
QPushButton:disabled{background:#f6f8fb;color:#8b97a9}
QPushButton#primary{background:#285ed7;border:1px solid #285ed7;color:white;font-weight:bold;padding:7px 12px}
QPushButton#primary:hover{background:#1b4eba}
QPushButton#primary:disabled{background:#eef2f7;border-color:#e4eaf2;color:#8191a8}
QTreeWidget,QPlainTextEdit,QListWidget{border:1px solid #dce2ec;border-radius:4px;background:white;alternate-background-color:#f8fafc;outline:none;selection-background-color:#e9f0ff;selection-color:#204fa8}
QTreeWidget::item{height:30px}
QHeaderView::section{background:#f4f6fa;padding:6px 9px;border:0;border-bottom:1px solid #dce2ec;color:#54647d;font-size:12px}
QTabBar::tab{padding:8px 14px;background:white;color:#52637a;border-bottom:2px solid #e4eaf2}
QTabBar::tab:selected{color:#285ed7;border-bottom:2px solid #285ed7}
QTabWidget::pane{border:1px solid #dce2ec}
QPlainTextEdit{padding:7px;color:#52637a}
QLineEdit:focus,QComboBox:focus,QPlainTextEdit:focus{border-color:#7193ee}
QFrame#divider{background:#dce2ec;border:0}
"""
