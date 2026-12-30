"""Only an operator at the desktop can record a field check."""

from labflow.operation_guard import acknowledge, pending
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from .i18n import ui_text


def review(parent, note):
    items = pending()
    if not items:
        raise ValueError(ui_text("目前没有待核对的设备操作"))
    dlg = W.QDialog(parent)
    dlg.setWindowTitle(ui_text("现场核对设备状态"))
    layout = W.QFormLayout(dlg)
    choice = W.QComboBox()
    detail = W.QLabel()
    detail.setTextFormat(C.Qt.PlainText)
    detail.setWordWrap(True)
    detail.setMinimumWidth(420)
    serial = W.QLineEdit()
    observation = W.QPlainTextEdit()
    observation.setPlaceholderText(ui_text("记录现场读数、输出状态及采取的措施。"))
    for item in items:
        choice.addItem(f"{item['family']}  /  {item['serial']}   ·   {item['action']}")

    def show(index):
        entry = items[index]
        detail.setText(
            ui_text(
                "{}\n{}\n\n请到现场检查设备，确认采集和输出已停止、设置已核实。记录不会向设备发指令，也不会修复原始数据或恢复旧授权。"
            ).format(entry["created"], entry["directory"])
        )
        serial.clear()
        observation.clear()

    show(0)
    choice.currentIndexChanged.connect(show)
    layout.addRow(ui_text("操作"), choice)
    layout.addRow(detail)
    layout.addRow(ui_text("输入实物序列号"), serial)
    layout.addRow(ui_text("现场情况"), observation)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.Cancel)
    confirm = buttons.addButton(ui_text("已核实并记录"), W.QDialogButtonBox.AcceptRole)
    confirm.setAutoDefault(False)
    buttons.rejected.connect(dlg.reject)
    confirm.clicked.connect(dlg.accept)
    layout.addRow(buttons)
    if dlg.exec():
        item = items[choice.currentIndex()]
        file = acknowledge(item, serial.text().strip(), observation.toPlainText())
        note(ui_text("现场核对 · {} {} · {}").format(item["family"], item["serial"], file))
