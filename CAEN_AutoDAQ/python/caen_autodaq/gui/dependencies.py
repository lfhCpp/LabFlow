"""On-demand dependency manager. Installation runs outside Qt and needs a local approval."""

import json
import sys
from pathlib import Path

from labflow.analyzers import library
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from .common import action
from .i18n import ui_text as tr


class Manager(W.QDialog):
    def __init__(self, parent, host, selected):
        super().__init__(parent)
        self.host = host
        self.setWindowTitle(tr("插件依赖"))
        self.resize(700, 500)
        box = W.QVBoxLayout(self)
        self.target = W.QComboBox()
        for key, model in sorted(host.space.models.items()):
            if model.driver:
                self.target.addItem(model.name, key)
        for path in sorted(library().glob("*.py")):
            self.target.addItem(tr("分析插件") + " · " + path.stem, "analysis:" + path.stem)
        self.target.setCurrentIndex(max(0, self.target.findData(selected)))
        box.addWidget(self.target)
        self.table = W.QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels([tr("依赖项"), tr("状态"), tr("版本或详情")])
        self.table.setColumnWidth(0, 210)
        box.addWidget(self.table)
        self.links = W.QLabel()
        self.links.setOpenExternalLinks(True)
        box.addWidget(self.links)
        self.message = W.QPlainTextEdit()
        self.message.setReadOnly(True)
        self.message.setMaximumHeight(90)
        box.addWidget(self.message)
        self.actions = W.QWidget()
        row = W.QHBoxLayout(self.actions)
        row.setContentsMargins(0, 0, 0, 0)
        for op, title in [
            ("check", "重新检测"),
            ("install", "自动安装"),
            ("import", "本地导入"),
            ("export", "导出离线包"),
            ("restore", "离线恢复"),
        ]:
            row.addWidget(action(tr(title), lambda op=op: self.start(op), op == "install"))
        box.addWidget(self.actions)
        self.proc = C.QProcess(self)
        self.proc.finished.connect(self.finish)
        self.proc.errorOccurred.connect(self.error)
        self.running = False
        self.target.currentIndexChanged.connect(lambda: self.start("check"))
        self.start("check")

    def reject(self):
        if not self.running:
            super().reject()

    def start(self, op):
        if self.running or not self.target.currentData():
            return
        key = self.target.currentData()
        args = ["-P", "-m", "labflow", "deps", op, key]
        if op in ("import", "restore", "export"):
            folder = W.QFileDialog.getExistingDirectory(self, tr("选择文件夹"))
            if not folder:
                return
            if op == "export":
                args += ["--output", str(Path(folder) / ("LabFlow-" + key.replace(":", "-")))]
            else:
                args += ["--source", folder]
        change = op in ("install", "import", "restore")
        if op != "check":
            if change:
                try:
                    self.host.canvas.check_edit()
                except ValueError as e:
                    self.message.setPlainText(str(e))
                    return
            msg = {
                "install": "从 PyPI 安装已核对的依赖，必要时编译。不会下载厂商 SDK。",
                "import": "请确认有权使用所选文件。仅导入校验通过的依赖，必要时编译。",
                "restore": "校验离线包并安装依赖，必要时编译。厂商 SDK 需另行提供。",
                "export": "从缓存或 PyPI 获取允许迁移的依赖。不包含厂商 SDK、设备配置或数据。",
            }[op]
            if (
                W.QMessageBox.question(
                    self,
                    tr("插件依赖"),
                    key + "\n" + tr(msg),
                    W.QMessageBox.Yes | W.QMessageBox.No,
                    W.QMessageBox.No,
                )
                != W.QMessageBox.Yes
            ):
                return
            args.append("--apply")
        self.running = True
        self.change = change
        if change:
            self.host.busy = True
        self.target.setEnabled(False)
        self.actions.setEnabled(False)
        if op == "check":
            self.table.clear()
            self.links.clear()
        self.message.setPlainText(tr("正在处理，请稍候…"))
        self.proc.start(sys.executable, args)

    def error(self, err):
        if err == C.QProcess.FailedToStart:
            self.finish(1)

    def finish(self, code):
        self.running = False
        if self.change:
            self.host.busy = False
        self.target.setEnabled(True)
        self.actions.setEnabled(True)
        try:
            data = json.loads(bytes(self.proc.readAllStandardOutput()))
        except ValueError:
            self.message.setPlainText(
                bytes(self.proc.readAllStandardError()).decode(errors="replace")[-1200:]
                or self.proc.errorString()
            )
            return
        self.proc.readAllStandardError()
        if "wheels" in data:
            extra = [*data["separate"], *data["commands"], *data["libraries"]]
            if data["sdk"]:
                extra.append(data["sdk"] + " SDK")
            msg = tr("已导出至 ") + self.proc.arguments()[-2]
            if extra:
                msg += "\n" + tr("需另行提供 ") + ", ".join(extra)
            self.message.setPlainText(msg)
            return
        self.table.clear()
        states = {
            "ready": "就绪",
            "manual": "手动安装",
            "install": "可自动安装",
            "import": "需本地导入",
            "build": "需编译",
        }
        for row in data["checks"]:
            item = W.QTreeWidgetItem(self.table, [row["name"], tr(states[row["action"]]), row["detail"]])
            item.setToolTip(2, row["detail"])
        self.links.setText(
            "　".join(f'<a href="{url}">{url.rstrip("/").split("/")[-1]}</a>' for url in data["official"])
        )
        text = (
            tr("依赖已就绪，未连接实物进行测试。")
            if data["ready"]
            else tr("仍有缺项。请选择本地 SDK 文件夹或按文档安装系统依赖。")
        )
        if data.get("installed_wheels") or data.get("imported"):
            text += " " + tr("请在设备空闲时重启服务和界面。")
        self.message.setPlainText(text)
