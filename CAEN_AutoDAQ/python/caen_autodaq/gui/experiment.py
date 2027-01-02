"""Single modeless experiment window. The canvas owns editable context."""

from datetime import datetime

from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from .i18n import ui_text
from .workspace_ui import button, title


class ExperimentDialog(W.QDialog):
    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.host = canvas.host
        self.space = self.host.space
        self.setWindowTitle(ui_text("实验"))
        self.resize(640, 460)
        self.setMinimumWidth(520)
        box = W.QVBoxLayout(self)
        box.setContentsMargins(16, 10, 16, 12)
        self.tabs = W.QTabWidget()
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setStyleSheet("""
        QTabWidget::pane {border:0;border-top:1px solid #dae2ee}
        QTabBar::tab {padding:10px 16px;color:#53657c;background:white;border-bottom:2px solid transparent}
        QTabBar::tab:selected {color:#235aca;border-bottom-color:#285ed7}
        QPlainTextEdit {border:1px solid #dbe2eb;border-radius:4px;padding:4px}
        QPlainTextEdit:focus {border-color:#7397f3}
        """)
        box.addWidget(self.tabs)
        self.info = W.QWidget()
        self.current = W.QWidget()
        self.history_page = W.QWidget()
        self.tabs.addTab(self.info, ui_text("实验信息"))
        self.tabs.addTab(self.current, ui_text("当前运行"))
        self.tabs.addTab(self.history_page, ui_text("历史记录"))
        self.feedback = title("", "muted")
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(C.Qt.PlainText)
        self.feedback.hide()
        box.addWidget(self.feedback)
        self.source = None
        self.was_running = False
        self.history_key = None
        form = W.QGridLayout(self.info)
        form.setContentsMargins(6, 18, 6, 6)
        form.setSpacing(10)
        self.fields = {}
        for i, (key, text) in enumerate(
            [
                ("goal", ui_text("实验目标")),
                ("valid_event", ui_text("有效事件定义")),
                ("limits", ui_text("允许调整范围")),
                ("stop", ui_text("完成与停止条件")),
            ]
        ):
            editor = W.QPlainTextEdit()
            editor.setTabChangesFocus(True)
            editor.setMinimumHeight(44)
            self.fields[key] = editor
            label = title(text)
            label.setBuddy(editor)
            form.addWidget(label, i, 0, C.Qt.AlignTop)
            form.addWidget(editor, i, 1)
            form.setRowStretch(i, 1)
            editor.document().modificationChanged.connect(self.changed)
        footer = W.QHBoxLayout()
        note = title(ui_text("留空表示未知。文字说明不会授予设备操作权限。"), "muted")
        note.setWordWrap(True)
        footer.addWidget(note, 1)
        self.save_info = button(
            None, ui_text("保存到画布"), self.safe(self.save_context), ui_text("保存到画布"), "accent"
        )
        footer.addWidget(self.save_info)
        form.addLayout(footer, 4, 0, 1, 2)
        layout = W.QVBoxLayout(self.history_page)
        self.records = W.QTreeWidget()
        self.records.setRootIsDecorated(False)
        self.records.setAlternatingRowColors(True)
        self.records.setHeaderLabels([ui_text("开始时间"), ui_text("状态"), ui_text("实验目标")])
        self.records.setColumnWidth(0, 176)
        self.records.setColumnWidth(1, 92)
        self.records.itemActivated.connect(self.safe(self.open_record))
        layout.addWidget(self.records)
        self.empty = title(ui_text("暂无实验记录"), "muted")
        self.empty.setAlignment(C.Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        row = W.QHBoxLayout()
        layout.addLayout(row)
        self.more = button(
            None,
            ui_text("更早的记录…"),
            self.safe(lambda: self.load_records(self.before)),
            ui_text("更早的记录…"),
        )
        row.addWidget(self.more)
        row.addStretch()
        self.open_report = button(
            "folder",
            ui_text("选择运行，打开报告或运行目录"),
            self.safe(self.open_record),
            ui_text("打开报告或目录"),
            "secondary",
        )
        row.addWidget(self.open_report)
        self.tabs.currentChanged.connect(self.safe(self.tab_changed))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_context()
        self.tabs.setCurrentWidget(self.current if self.space.run else self.info)

    def tab_changed(self):
        if self.tabs.currentWidget() is self.history_page:
            self.load_records()

    def changed(self):
        dirty = any(e.document().isModified() for e in self.fields.values())
        if dirty:
            self.feedback.hide()
        self.save_info.setEnabled(dirty and not self.space.run)
        self.tabs.setTabText(0, ui_text("实验信息") + (" *" if dirty else ""))

    def refresh_context(self):
        ctx = self.canvas.graph.context
        source = (self.space.journal, getattr(self.canvas, "project_epoch", 0), ctx.model_dump())
        running = bool(self.space.run)
        if self.source != source:
            self.source = source
            for key, e in self.fields.items():
                e.setPlainText(getattr(ctx, key))
            self.feedback.hide()
            self.changed()
        if running != self.was_running:
            for e in self.fields.values():
                e.setReadOnly(running)
            self.changed()
        if (
            running
            and not self.was_running
            and self.isVisible()
            and self.tabs.currentWidget() is self.info
        ):
            self.tabs.setCurrentWidget(self.current)
        self.was_running = running
        run = self.space.run or {}
        key = (self.space.journal, run.get("id"), run.get("state"))
        if self.history_key != key:
            self.history_key = key
            if self.tabs.currentWidget() is self.history_page:
                self.safe(self.load_records)()

    def save_context(self):
        if self.source != (
            self.space.journal,
            getattr(self.canvas, "project_epoch", 0),
            self.canvas.graph.context.model_dump(),
        ):
            self.refresh_context()
            raise ValueError(ui_text("实验已变化，请重新读取上下文"))
        graph, _ = self.canvas.graph.edit(
            "context",
            installed=self.canvas.models(),
            **{k: e.toPlainText() for k, e in self.fields.items()},
        )
        self.canvas.commit(graph, ui_text("实验目标已更新"))
        self.source = None
        self.refresh_context()
        self.feedback.setText(ui_text("实验目标已更新"))
        self.feedback.show()

    def load_records(self, before=None):
        if not before:
            self.records.clear()
        page = self.space.journal.history(self.space.run, 20, before)
        states = dict(
            completed=ui_text("已完成"),
            interrupted=ui_text("中断"),
            failed=ui_text("失败"),
            cancelled=ui_text("已取消"),
            running=ui_text("进行中"),
            paused=ui_text("已暂停"),
            stopping=ui_text("停止中"),
        )
        for r in page["runs"]:
            item = W.QTreeWidgetItem(
                self.records,
                [
                    datetime.fromisoformat(r["started"]).astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                    states.get(r["state"], r["state"]),
                    r["goal"],
                ],
            )
            item.setData(0, C.Qt.UserRole, r["index"] or r["directory"])
            item.setToolTip(0, r["id"])
            item.setToolTip(2, r["goal"])
        self.before = page["before"]
        self.more.setVisible(bool(self.before))
        available = bool(self.records.topLevelItemCount())
        self.empty.setVisible(not available)
        self.records.setVisible(available)
        self.open_report.setVisible(available)
        if available and not before:
            self.records.setCurrentItem(self.records.topLevelItem(0))

    def open_record(self):
        item = self.records.currentItem()
        if item:
            self.host.open_directory(item.data(0, C.Qt.UserRole))
