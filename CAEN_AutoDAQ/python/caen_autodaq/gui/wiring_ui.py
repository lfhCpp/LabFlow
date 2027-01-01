"""Small editors for declarative wiring. They only submit Layout edits."""

from pathlib import Path

from labflow.wiring import banks, csv_rows, export_rows
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from .i18n import LANG
from .workspace_ui import DIALOG_STYLE, menu

Qt = C.Qt


def t(zh, en):
    return en if LANG == "en" else zh


def toolbar(panel):
    return menu(
        t("接线与分组", "Wiring"),
        [
            (t("批量接线…", "Connect channels…"), lambda: bundle(panel)),
            (t("查看或修改线束…", "Edit bundle…"), lambda: choose(panel, "bundle")),
            (t("展开 / 折叠线束", "Expand / collapse bundle"), lambda: choose(panel, "bundle", True)),
            None,
            (t("组合设备…", "Group devices…"), lambda: members(panel, "group"), "Ctrl+G"),
            (t("编辑或解散组合…", "Edit or ungroup…"), lambda: choose(panel, "group")),
            (t("声明实验关系…", "Declare relationship…"), lambda: members(panel, "relation")),
            (t("查看或修改关系…", "Edit relationship…"), lambda: choose(panel, "relation")),
        ],
    )


def choose(p, kind, toggle=False):
    g = p.graph
    if kind == "bundle":
        labels = {
            k: f"{rows[0].name}   {g.node(rows[0].source).name} → {g.node(rows[0].target).name}  ×{len(rows)}"
            for k, rows in g.bundles.items()
        }
    else:
        labels = {r.id: r.name for r in getattr(g, kind + "s")}
    if not labels:
        return p.message(t("暂无记录", "No entries yet"))
    key = p.selected()
    if kind == "bundle" and key not in labels:
        key = next((w.bundle for w in g.cables if w.id == key), None)
    if key not in labels:
        options = [v + " · " + k for k, v in labels.items()]
        value, ok = W.QInputDialog.getItem(p, t("选择", "Select"), "", options, 0, False)
        if not ok:
            return
        key = list(labels)[options.index(value)]
    if toggle:
        p.open_bundles.symmetric_difference_update({key})
        p.refresh()
    elif kind == "bundle":
        bundle(p, key)
    else:
        members(p, kind, key)


def dialog(p, title):
    d = W.QDialog(p)
    d.setWindowTitle(title)
    d.setStyleSheet(DIALOG_STYLE)
    layout = W.QVBoxLayout(d)
    form = W.QFormLayout()
    layout.addLayout(form)
    return d, layout, form


def controls(p, d, layout, op, key, params):
    revision = p.revision()
    line = W.QHBoxLayout()
    layout.addLayout(line)

    def submit(remove=False):
        try:
            if revision != p.revision():
                raise ValueError(t("画布已更改，请重新打开", "Canvas changed. Reopen the editor."))
            if remove:
                if (
                    W.QMessageBox.question(
                        d,
                        d.windowTitle(),
                        t("确认移除？设备保留。", "Remove this entry and keep devices?"),
                    )
                    != W.QMessageBox.Yes
                ):
                    return
                args = {"id": key}
            else:
                args = params()
                if key:
                    args["id"] = key
            p.graph.edit("remove" if remove else op, **args)
            if p.apply("remove" if remove else op, **args):
                d.accept()
        except Exception as exc:
            W.QMessageBox.warning(d, d.windowTitle(), str(exc)[:450])

    if key:
        remove = W.QPushButton(t("解散组合", "Ungroup") if op == "group" else t("移除", "Remove"))
        remove.clicked.connect(lambda: submit(True))
        line.addWidget(remove)
    line.addStretch()
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.Cancel | W.QDialogButtonBox.Ok)
    buttons.rejected.connect(d.reject)
    buttons.accepted.connect(submit)
    line.addWidget(buttons)
    try:
        d.exec()
    finally:
        d.deleteLater()


def members(p, kind, key=None):
    group = kind == "group"
    current = next((x for x in getattr(p.graph, kind + "s") if x.id == key), None)
    selected = set(current.members if current else [v.uid for v in p.view.scene().selectedItems()])
    for g in p.graph.groups:
        if g.id in selected:
            selected.update(g.members)
    d, layout, form = dialog(
        p,
        t("设备组合", "Device group")
        if group
        else t("实验关系 · 仅声明", "Relationship · declaration only"),
    )
    d.resize(435, 445)
    name = W.QLineEdit(current.name if current else "")
    form.addRow(t("名称", "Name"), name)
    if group:
        folded = W.QCheckBox(t("折叠显示，双击展开", "Collapse, double-click to expand"))
        folded.setChecked(not current or current.collapsed)
        form.addRow(folded)
    else:

        def choice(title, items, value):
            box = W.QComboBox()
            for label, code in items:
                box.addItem(label, code)
            box.setCurrentIndex(max(0, box.findData(value)))
            form.addRow(title, box)
            return box

        mode = choice(
            t("关系", "Role"),
            [
                (t("同步采集", "Synchronized"), "synchronized"),
                (t("辅助观测", "Monitor only"), "monitor_only"),
                (t("人工控制", "Manual"), "manual"),
                (t("其他", "Note"), "note"),
            ],
            current.type if current else None,
        )
        options = [
            (t("未说明", "Unknown"), "unknown"),
            (t("共用", "Common"), "common"),
            (t("独立", "Independent"), "independent"),
        ]
        clock = choice(t("时钟", "Clock"), options, current.clock if current else None)
        trigger = choice(t("触发", "Trigger"), options, current.trigger if current else None)

        def sync():
            for box in (clock, trigger):
                box.setEnabled(mode.currentData() == "synchronized")

        mode.currentIndexChanged.connect(sync)
        sync()
        memo = W.QLineEdit(current.note if current else "")
        form.addRow(t("备注", "Note"), memo)
        layout.addWidget(
            W.QLabel(
                t(
                    "只记录实验说明。不会配置硬件、验证同步或改变权限。",
                    "Metadata only. No hardware, sync checks or permission changes.",
                )
            )
        )
    nodes = W.QListWidget()
    nodes.setSelectionMode(W.QAbstractItemView.MultiSelection)
    for n in p.graph.nodes:
        item = W.QListWidgetItem(n.name + " · " + n.id, nodes)
        item.setSelected(n.id in selected)
    layout.addWidget(nodes)

    def params():
        ids = [n.id for i, n in enumerate(p.graph.nodes) if nodes.item(i).isSelected()]
        if group:
            return dict(name=name.text(), members=ids, collapsed=folded.isChecked())
        return dict(
            name=name.text() or mode.currentText(),
            members=ids,
            type=mode.currentData(),
            clock=clock.currentData() if clock.isEnabled() else "unknown",
            trigger=trigger.currentData() if trigger.isEnabled() else "unknown",
            note=memo.text(),
        )

    controls(p, d, layout, kind, key, params)


def bundle(p, key=None, endpoints=None):
    g = p.graph
    if not g.nodes:
        return p.message(t("请先添加设备", "Add devices first"))
    old = g.bundles.get(key, [])
    d, layout, form = dialog(p, t("通道映射", "Channel mapping"))
    d.resize(700, 615)
    name = W.QLineEdit(old[0].name if old else "")
    form.addRow(t("线束名称", "Bundle"), name)
    layout.addWidget(
        W.QLabel(
            t(
                "选择端口组或用 Shift / Ctrl 多选。左右等长后生成映射，可在表中修改。",
                "Select banks or use Shift / Ctrl. Match counts, then build and edit the table.",
            )
        )
    )
    pair = W.QHBoxLayout()
    layout.addLayout(pair)

    def side(direction, initial, bank):
        col = W.QVBoxLayout()
        pair.addLayout(col)
        node = W.QComboBox()
        node.setEnabled(not old)
        group = W.QComboBox()
        ports = W.QListWidget()
        ports.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        ports.setMaximumHeight(119)
        for n in g.nodes:
            node.addItem(n.name + " · " + n.id, n.id)
        node.setCurrentIndex(max(0, node.findData(initial)))

        def reload_ports():
            m = g.catalog[g.node(node.currentData()).kind]
            options = banks(m)
            group.clear()
            group.addItem(t("全部端口", "All ports"), [a.name for a in m.ports])
            for label, labels in options.items():
                group.addItem(f"{label}  ·  {len(labels)}", labels)
            default = next(
                (
                    label
                    for label, labels in options.items()
                    if g.port(node.currentData(), labels[0]).direction == direction
                ),
                None,
            )
            selected = bank if bank in options else default
            group.setCurrentIndex(list(options).index(selected) + 1 if selected else 0)

        def show():
            ports.clear()
            ports.addItems(group.currentData() or [])
            if group.currentIndex() > 0:
                ports.selectAll()

        group.currentIndexChanged.connect(show)
        node.currentIndexChanged.connect(reload_ports)
        reload_ports()
        for widget in (node, group, ports):
            col.addWidget(widget)

        def read():
            return [ports.item(i).text() for i in range(ports.count()) if ports.item(i).isSelected()]

        return node, read

    selected = [n.id for n in g.nodes if p.view.cards.get(n.id) and p.view.cards[n.id].isSelected()]
    if endpoints:
        a, b = endpoints
    elif old:
        a, b = (old[0].source, None), (old[0].target, None)
    else:
        a = (selected[0] if selected else g.nodes[0].id, None)
        b = (selected[-1] if len(selected) > 1 else g.nodes[-1].id, None)
    src, left = side("out", *a)
    dst, right = side("in", *b)
    line = W.QHBoxLayout()
    layout.addLayout(line)
    reverse = W.QCheckBox(t("逆序", "Reverse"))
    start = W.QLineEdit()
    start.setPlaceholderText(t("逻辑通道起号（可空）", "First logical ID (optional)"))
    line.addWidget(reverse)
    line.addWidget(start)
    table = W.QTableWidget(0, 4)
    table.setHorizontalHeaderLabels(
        [
            t("源端口", "Source"),
            t("目标端口", "Target"),
            t("逻辑通道", "Logical ID"),
            t("排除", "Exclude"),
        ]
    )
    table.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
    layout.addWidget(table, 1)

    def display(rows):
        if not 1 <= len(rows) <= 128:
            raise ValueError("1–128")
        table.setRowCount(0)
        for i, row in enumerate(rows):
            table.insertRow(i)
            for j, k in enumerate(("output", "input", "logical")):
                table.setItem(i, j, W.QTableWidgetItem(row.get(k) or ""))
            check = W.QTableWidgetItem()
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            check.setCheckState(Qt.Checked if row.get("excluded") else Qt.Unchecked)
            table.setItem(i, 3, check)

    def rows():
        return [
            dict(
                output=table.item(i, 0).text(),
                input=table.item(i, 1).text(),
                logical=table.item(i, 2).text() or None,
                excluded=table.item(i, 3).checkState() == Qt.Checked,
            )
            for i in range(table.rowCount())
        ]

    def generate():
        x, y = left(), right()
        if not x or len(x) != len(y):
            raise ValueError(t("请选择数量相同的两组端口", "Select equal nonempty port lists"))
        first = int(start.text()) if start.text() else None
        if first is not None and first < 0:
            raise ValueError(t("起号须非负", "Enter a nonnegative starting ID"))
        display(
            [
                dict(output=u, input=v, logical=str(first + i) if first is not None else None)
                for i, (u, v) in enumerate(zip(x, y[::-1] if reverse.isChecked() else y, strict=True))
            ]
        )

    def transfer(write):
        fn = W.QFileDialog.getSaveFileName if write else W.QFileDialog.getOpenFileName
        path = fn(d, "CSV", "", "CSV (*.csv)")[0]
        if path:
            f = Path(path)
            if write:
                if not table.rowCount():
                    raise ValueError(t("请先生成映射", "Build the mapping first"))
                f.write_text(export_rows(rows()), encoding="utf-8-sig")
            else:
                if f.stat().st_size > 128003:
                    raise ValueError("CSV > 128 KB")
                display(csv_rows(f.read_text(encoding="utf-8-sig")))

    def safe(fn):
        try:
            fn()
        except Exception as exc:
            W.QMessageBox.warning(d, d.windowTitle(), str(exc))

    for title, fn in [
        (t("生成映射", "Build"), generate),
        (t("导入 CSV", "Import CSV"), lambda: transfer(False)),
        (t("导出 CSV", "Export CSV"), lambda: transfer(True)),
    ]:
        button = W.QPushButton(title)
        button.clicked.connect(lambda checked=False, fn=fn: safe(fn))
        line.addWidget(button)
    if old:
        display([w.model_dump() for w in old])
    elif left() and len(left()) == len(right()):
        generate()
    if not old:
        for box in (src, dst):
            box.currentIndexChanged.connect(lambda: table.setRowCount(0))
    controls(
        p,
        d,
        layout,
        "bundle",
        key,
        lambda: dict(source=src.currentData(), target=dst.currentData(), name=name.text(), rows=rows()),
    )


def single(p, wire):
    d, layout, form = dialog(p, t("连接属性", "Wire properties"))
    name = W.QLineEdit(wire.name)
    note = W.QLineEdit(wire.note)
    logical = W.QLineEdit(wire.logical or "")
    excluded = W.QCheckBox(t("标记为排除", "Mark excluded"))
    excluded.setChecked(wire.excluded)
    form.addRow(t("名称", "Name"), name)
    form.addRow(t("备注", "Note"), note)
    form.addRow(t("逻辑通道", "Logical ID"), logical)
    form.addRow(excluded)
    controls(
        p,
        d,
        layout,
        "update",
        wire.id,
        lambda: dict(
            name=name.text(),
            note=note.text(),
            logical=logical.text() or None,
            excluded=excluded.isChecked(),
        ),
    )
