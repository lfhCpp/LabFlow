import json
import subprocess
import sys
from uuid import uuid4

from labflow import software
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from .common import action, label
from .i18n import ui_text


def register(canvas):
    dlg = W.QDialog(canvas)
    dlg.setWindowTitle(ui_text("添加软件或 MCP 服务"))
    dlg.resize(560, 300)
    f = W.QFormLayout(dlg)
    name = W.QLineEdit()
    kind = W.QComboBox()
    kind.addItems([ui_text("MCP 服务"), ui_text("软件 · 数据流")])
    target = W.QLineEdit()
    target.setPlaceholderText(ui_text("Streamable HTTP 地址或 Linux stdio 启动命令"))
    incoming = W.QLineEdit(ui_text("输入"))
    outgoing = W.QLineEdit(ui_text("输出"))
    kind.currentIndexChanged.connect(lambda i: target.setEnabled(i == 0))
    for title, w in [
        (ui_text("名称"), name),
        (ui_text("类型"), kind),
        (ui_text("服务"), target),
        (ui_text("输入端口"), incoming),
        (ui_text("输出端口"), outgoing),
    ]:
        f.addRow(title, w)
    f.addRow(
        label(
            ui_text("端口用逗号分隔。命令留在本机，导入画布不会运行程序。只使用可信服务，请勿填写密钥。")
        )
    )
    f.addRow(action(ui_text("添加到左侧库"), dlg.accept, True))
    if not dlg.exec():
        return
    try:
        if not canvas.host.space.path:
            raise ValueError(ui_text("请先选择根目录"))
        mode = "mcp" if kind.currentIndex() == 0 else "software"
        obj = software.definition(
            "app_" + uuid4().hex[:12], name.text(), mode, incoming.text(), outgoing.text()
        )
        if mode == "mcp":
            software.parse(target.text().strip())
        canvas.add_model(obj.model_dump())
        if mode == "mcp":
            software.endpoint(obj.id, target.text().strip())
        for i in range(canvas.lib.count()):
            if canvas.lib.item(i).data(C.Qt.UserRole) == obj.id:
                canvas.lib.setCurrentRow(i)
    except Exception as exc:
        canvas.message(exc)


def approve(parent, summary):
    dlg = W.QMessageBox(parent)
    dlg.setWindowTitle(ui_text("核对 MCP 服务和调用 · 仅允许可信目标"))
    dlg.setTextFormat(C.Qt.PlainText)
    dlg.setText(summary[:1200])
    if len(summary) > 1200:
        dlg.setDetailedText(summary)
    dlg.setStandardButtons(W.QMessageBox.Yes | W.QMessageBox.No)
    dlg.setDefaultButton(W.QMessageBox.No)
    return dlg.exec() == W.QMessageBox.Yes


class SoftwarePanel(W.QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.host = panel.desktop
        self.kind = panel.kind
        box = W.QVBoxLayout(self)
        if self.kind in software.BUILTINS:
            box.addWidget(action(ui_text("打开 ") + panel.model.name, self.launch, True))
            box.addStretch()
            return
        self.address = W.QLineEdit(software.endpoint(self.kind))
        self.address.setPlaceholderText(ui_text("Streamable HTTP URL 或 Linux stdio 命令"))
        box.addWidget(self.address)
        box.addWidget(action(ui_text("核对并读取工具列表"), lambda: self.execute(False)))
        self.tools = W.QComboBox()
        self.tools.currentIndexChanged.connect(self.describe)
        box.addWidget(self.tools)
        self.details = W.QPlainTextEdit()
        self.details.setReadOnly(True)
        box.addWidget(self.details)
        self.args = W.QPlainTextEdit("{}")
        self.args.setMaximumHeight(90)
        box.addWidget(self.args)
        box.addWidget(action(ui_text("确认调用所选工具"), lambda: self.execute(True), True))
        self.address.textEdited.connect(lambda _: self.tools.clear())
        box.addWidget(
            label(ui_text("每次操作建立独立 MCP 会话。请先核实服务与参数，勿在地址或命令中填写密钥。"))
        )

    def launch(self):
        if self.kind == "app_wavedaq":
            from . import present

            present(self.host.wave())
        else:
            subprocess.Popen([sys.executable, "-m", "labflow", "studio"], start_new_session=True)

    def describe(self):
        self.details.setPlainText(json.dumps(self.tools.currentData(), ensure_ascii=False, indent=2))
        self.args.setPlainText("{}")

    def execute(self, call):
        try:
            value = self.address.text().strip()
            software.parse(value)
            name = self.tools.currentText() if call else ""
            args = json.loads(self.args.toPlainText()) if call else {}
            if call and (not name or not isinstance(args, dict)):
                raise ValueError(ui_text("请先读取工具并填写 JSON 对象"))
            if self.host.active or self.host.job or self.host.busy:
                raise ValueError(ui_text("请等待当前任务结束"))
            if not approve(
                self, value + "\n" + (name or "tools/list") + "\n" + json.dumps(args, ensure_ascii=False)
            ):
                return
            software.endpoint(self.kind, value)

            def done(result):
                self.host.note(
                    self.panel.model.name
                    + " · "
                    + (name or ui_text("已读取工具"))
                    + " · "
                    + (ui_text("返回错误") if result.get("error") else ui_text("完成"))
                )
                if self.address.text().strip() != value:
                    return
                if call:
                    self.details.setPlainText(json.dumps(result, ensure_ascii=False, indent=2))
                else:
                    self.tools.clear()
                    for k, v in result["tools"].items():
                        self.tools.addItem(k, v)
                    if not self.tools.count():
                        self.details.setPlainText(ui_text("该服务没有声明工具"))

            if self.host.submit(
                lambda: software.run(value, name, args), done, lambda e: self.details.setPlainText(str(e))
            ):
                self.details.setPlainText(ui_text("正在请求…"))
                self.host.note(self.panel.model.name + " · " + (name or ui_text("读取工具")))
        except Exception as exc:
            self.details.setPlainText(str(exc))
