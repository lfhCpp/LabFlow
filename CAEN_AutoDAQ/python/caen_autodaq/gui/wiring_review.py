"""A local operator may annotate declared cables. An annotation never authorizes I/O."""

from pathlib import Path
from uuid import uuid4

from labflow.evidence import local, sha
from labflow.routes import connections
from labflow.workspace import now, save
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from .i18n import node_name, ui_text, warning_text


def fingerprint(canvas):
    links = canvas.host.service_state["links"]
    pairs = {}
    for obj in canvas.graph.nodes:
        key = canvas.link_id(obj)
        item = links.get(key, {})
        pairs[obj.id] = dict(
            serial=canvas.bindings.get(obj.id),
            device=key,
            lease=item.get("lease"),
            state=item.get("state"),
        )
    return dict(revision=canvas.revision(), bindings=pairs)


class WiringReview(W.QDialog):
    def __init__(self, tasks):
        super().__init__(tasks.host)
        self.tasks = tasks
        self.canvas = tasks.canvas
        self.space = tasks.space
        self.uid = self.space.run["id"]
        self.key = fingerprint(self.canvas)
        self.setWindowTitle(ui_text("现场核对 · ") + self.canvas.graph.name)
        self.resize(900, 500)
        self.setStyleSheet("""
        QDialog,QWidget{background:white;color:#24354a;font-size:13px}
        QLabel#heading{font-weight:600;font-size:17px}
        QTableWidget{border:1px solid #d9e1ed;alternate-background-color:#f6f8fb;selection-background-color:#e5eeff;selection-color:#172943}
        QHeaderView::section{padding:8px;border:none;background:#eef2f8;color:#405573;font-weight:600}
        QTableWidget::item{padding:4px 8px}
        QComboBox,QLineEdit,QPushButton{border:1px solid #d3ddea;border-radius:4px;padding:6px 9px}
        QComboBox{margin:5px}
        QPushButton{min-width:66px}
        QPushButton#confirm{background:#285ed7;color:white;border-color:#285ed7}
        QPushButton:hover{border-color:#7297ee}
        """)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        heading = W.QLabel(ui_text("现场接线核对"))
        heading.setObjectName("heading")
        layout.addWidget(heading)
        layout.addWidget(
            W.QLabel(
                ui_text("请按实物逐线核对。未检查的保持“未核对”。保存仅记录本次观察，不授权设备操作。")
            )
        )
        self.table = W.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            [ui_text("起点"), ui_text("终点"), ui_text("标注与警告"), ui_text("现场观察")]
        )
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setMinimumSectionSize(48)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(W.QHeaderView.Stretch)
        header.setSectionResizeMode(3, W.QHeaderView.Fixed)
        header.resizeSection(3, 140)
        header.setDefaultAlignment(C.Qt.AlignLeft | C.Qt.AlignVCenter)
        self.table.setTextElideMode(C.Qt.ElideNone)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.items = {}
        g = self.canvas.graph
        for cable in connections(g):
            if any(
                g.catalog[g.node(cable[end]).kind].adapter in ("software", "mcp")
                for end in ("source", "target")
            ):
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)

            def label(uid, port, graph=g):
                node = graph.node(uid)
                return f"{port}　{node_name(node, graph.catalog[node.kind])}\n{uid}"

            for col, text in enumerate(
                [
                    label(cable["source"], cable["output"]),
                    label(cable["target"], cable["input"]),
                    " · ".join(
                        filter(
                            None,
                            [
                                cable["name"],
                                cable.get("logical"),
                                "×" if cable.get("excluded") else "",
                                cable["note"],
                                *map(warning_text, cable["warnings"]),
                            ],
                        )
                    ),
                ]
            ):
                item = W.QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, col, item)
            choice = W.QComboBox()
            choice.addItems([ui_text("未核对"), ui_text("与图一致"), ui_text("与图不符")])
            self.table.setCellWidget(row, 3, choice)
            self.items[cable["id"]] = choice
        self.table.verticalHeader().setSectionResizeMode(W.QHeaderView.ResizeToContents)
        layout.addWidget(self.table)
        self.note = W.QLineEdit()
        self.note.setMaxLength(500)
        self.note.setPlaceholderText(ui_text("备注，例如衰减器、端接或实物差异"))
        layout.addWidget(self.note)
        self.feedback = W.QLabel()
        self.feedback.setTextFormat(C.Qt.PlainText)
        layout.addWidget(self.feedback)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Save | W.QDialogButtonBox.Cancel)
        confirm = buttons.button(W.QDialogButtonBox.Save)
        confirm.setObjectName("confirm")
        confirm.setText(ui_text("保存观察"))
        confirm.setAutoDefault(False)
        buttons.button(W.QDialogButtonBox.Cancel).setText(ui_text("取消"))
        buttons.accepted.connect(self.record)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def record(self):
        try:
            r = self.space.run
            if (
                not r
                or r["id"] != self.uid
                or r["state"] != "running"
                or self.key != fingerprint(self.canvas)
            ):
                raise ValueError(ui_text("记录、画布或连接状态已变化，请关闭并重新核对"))
            values = {
                key: ("unchecked", "match", "mismatch")[box.currentIndex()]
                for key, box in self.items.items()
            }
            msg = ui_text("现场接线 · 一致 {} · 不符 {} · 未核对 {}").format(
                list(values.values()).count("match"),
                list(values.values()).count("mismatch"),
                list(values.values()).count("unchecked"),
            )
            detail = dict(
                run_id=self.uid,
                observed_at=now(),
                source="operator",
                cables=values,
                note=self.note.text(),
                **self.key,
            )
            root = Path(r["directory"])
            file = local(root, "Metadata/wiring_" + uuid4().hex + ".json")
            save(file, detail)
            self.space.update(
                self.uid,
                msg,
                result=str(file),
                wiring=dict(file=str(file.relative_to(root)), sha256=sha(file)),
            )
            self.accept()
            self.tasks.host.note(msg)
        except Exception as exc:
            self.feedback.setText(str(exc))


def review_status(tasks):
    from labflow.topology import read_json

    run = tasks.space.run
    if not run:
        return None
    data = dict(pending=tasks.review is not None, operator_observation=None)
    if run.get("wiring_reviews"):
        entry = run["wiring_reviews"][-1]
        try:
            file = local(Path(run["directory"]), entry["file"])
            if sha(file) != entry["sha256"]:
                raise ValueError(ui_text("现场核对记录被更改"))
            row = read_json(file)
            if row["run_id"] != run["id"]:
                raise ValueError(ui_text("接线记录不属于当前运行"))
            data.update(
                operator_observation=row,
                context_matches=all(row[k] == v for k, v in fingerprint(tasks.canvas).items()),
            )
        except (ValueError, KeyError, OSError, TypeError) as exc:
            data.update(error=str(exc), context_matches=False)
    return data
