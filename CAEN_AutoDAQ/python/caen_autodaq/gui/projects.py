"""Operator workspace, manual context and MCP run coordination."""

import re
import shutil
import subprocess
from pathlib import Path

from PySide6 import QtCore as C
from PySide6 import QtGui as G
from PySide6 import QtWidgets as W

from .common import action, label
from .i18n import ui_text


def resolve_folder(raw):
    raw = raw.strip().strip('"')
    if re.match(r"^[A-Za-z]:[\\\\/]", raw):
        drive = Path("/mnt") / raw[0].lower()
        if not drive.is_mount():
            raise ValueError(ui_text("该盘尚未挂载到 WSL"))
        raw = str(drive / raw[3:].replace(chr(92), "/").lstrip("/"))
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError(ui_text("请填写绝对路径"))
    return path.resolve()


class Projects:
    def open_root(self):
        if not self.space.path:
            return self.choose_root()
        run = self.space.run or self.space.last
        path = run["directory"] if run else str(self.space.path)
        self.open_directory(path)

    def open_directory(self, path):
        if shutil.which("explorer.exe") and shutil.which("wslpath"):
            try:
                location = subprocess.check_output(["wslpath", "-w", path], text=True, timeout=3).strip()
                if C.QProcess.startDetached("explorer.exe", [location])[0]:
                    return
            except (OSError, subprocess.SubprocessError) as exc:
                self.note(exc)
        if not G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(path)):
            self.note(path)

    def choose_root(self):
        dlg = W.QDialog(self)
        dlg.setWindowTitle(ui_text("选择实验根目录"))
        dlg.setMinimumWidth(560)
        outer = W.QVBoxLayout(dlg)
        outer.addWidget(label(ui_text("仪器和实验数据保存在哪里？"), True))
        outer.addWidget(label(ui_text("将在此处创建 Instruments 和 Experiments。已有文件会保留。")))
        line = W.QHBoxLayout()
        outer.addLayout(line)
        edit = W.QLineEdit(str(self.space.path or ""))
        edit.setPlaceholderText(ui_text("E:\\LabFlow   或   /mnt/e/LabFlow"))
        line.addWidget(edit)

        def browse():
            folder = W.QFileDialog.getExistingDirectory(
                dlg, ui_text("选择实验根目录"), str(self.space.path or Path("/mnt"))
            )
            if folder:
                edit.setText(folder)

        line.addWidget(action(ui_text("浏览"), browse))
        feedback = label(ui_text("可以粘贴 Windows 盘符路径，或选择 Linux 文件夹。"))
        outer.addWidget(feedback)

        def apply():
            try:
                self.select_root(resolve_folder(edit.text()))
                dlg.accept()
            except Exception as exc:
                feedback.setText(str(exc))

        row = W.QHBoxLayout()
        row.addStretch()
        row.addWidget(action(ui_text("稍后选择"), dlg.reject))
        row.addWidget(action(ui_text("使用此目录"), apply, True))
        outer.addLayout(row)
        dlg.exec()

    def select_root(self, path):
        self.canvas.check_edit()
        if (
            self.canvas.bindings
            or (self.daq and self.daq.job)
            or (self._session and self.session.state["connected"])
        ):
            raise ValueError(ui_text("切换目录前请先解绑并断开设备，等待任务结束"))
        if self.service_state["links"]:
            raise ValueError(ui_text("请先断开共享连接"))
        if self.job:
            raise ValueError(ui_text("请先等待设备操作完成"))
        from . import local_state

        local_state.remember_view(self.canvas)
        self.space.select(path)
        if self.canvas.dirty:
            self.canvas.draft = None
            local_state.backup(self.canvas)
        self.pending_lan.clear()
        if self.device_manager:
            self.device_manager.close()
        self.canvas.filename = None
        self.refresh_library()
        self.note(ui_text("实验根目录 · ") + str(self.space.path))

    def refresh_library(self):
        if self._session:
            self.session.root = self.space.raw()
        for panel in self.panels.values():
            panel.close()
        self.panels.clear()
        self.canvas.refresh()
        for msg in self.space.errors[:4]:
            self.note(msg)

    def reload_library(self, force=False):
        if self.active or self.busy or self.canvas.task or self.space.run or self.canvas.view.pending:
            return
        try:
            before = self.space.models
            if self.space.reload(force):
                for n in self.canvas.graph.nodes:
                    if n.kind in before and before.get(n.kind) != self.space.models.get(n.kind):
                        self.canvas.bindings.pop(n.id, None)
                self.refresh_library()
                self.note(
                    ui_text("已刷新仪器库 · {} 个型号 · {} 个错误").format(
                        len(self.space.models), len(self.space.errors)
                    )
                )
        except OSError as exc:
            self.location.setText(str(exc))

    def edit_context(self):
        ctx = self.canvas.graph.context
        dlg = W.QDialog(self)
        dlg.setWindowTitle(ui_text("实验信息"))
        dlg.resize(550, 390)
        form = W.QFormLayout(dlg)
        fields = {}
        for k, title in [
            ("goal", ui_text("实验目标")),
            ("valid_event", ui_text("有效事件定义")),
            ("limits", ui_text("允许调整范围")),
            ("stop", ui_text("完成与停止条件")),
        ]:
            w = W.QPlainTextEdit(getattr(ctx, k))
            fields[k] = w
            form.addRow(title, w)
        form.addRow(label(ui_text("留空表示未知。文字说明不会授予设备操作权限。")))
        form.addRow(action(ui_text("保存到画布"), dlg.accept, True))
        if dlg.exec():
            self.canvas.apply("context", **{k: w.toPlainText() for k, w in fields.items()})

    def project_status(self):
        r = self.space.run
        self.end.setVisible(bool(r))
        path = r["directory"] if r else str(self.space.path or ui_text("尚未选择实验根目录"))
        self.location.setToolTip(path)
        self.location.setText(
            self.location.fontMetrics().elidedText(
                path, C.Qt.ElideMiddle, max(200, self.location.width())
            )
        )
        if r:
            self.link.setText(
                f"LabFlow  ·  {r['progress']}%  {r['message'][:30]}  /  "
                + self.link.text().split(" / ")[-1][:24]
            )

    def end_record(self):
        try:
            self.finishable()
            if (
                W.QMessageBox.question(
                    self, ui_text("中止记录"), ui_text("仅结束本次记录，保留文件。确认？")
                )
                == W.QMessageBox.Yes
            ):
                self.space.update(self.space.run["id"], ui_text("现场中止记录"), state="cancelled")
                self.after_run()
        except Exception as exc:
            self.note(exc)

    def finishable(self):
        self.poll_devices()
        if self.canvas.tasks.analysis.busy:
            raise RuntimeError(ui_text("请等待分析和报告核验结束，或先取消分析"))
        if (
            self.service_error
            or self.service_state.get("task")
            or self.service_state.get("busy")
            or self.service_state.get("caen", {}).get("needs_reconnect")
            or self.service_state.get("caen", {}).get("active")
            or any(
                link.get("state") == "unknown" for link in self.service_state.get("links", {}).values()
            )
            or self.busy
            or self.active
            or self.job
            or (self.daq and self.daq.job)
        ):
            raise RuntimeError(ui_text("先停止并核实设备操作"))

    def after_run(self):
        if self.canvas.tasks.review is not None:
            self.canvas.tasks.review.reject()
        self.canvas.tasks.revoke()
        if self._session:
            self.session.root = self.space.raw()
        last = self.space.last
        if last.get("index_error"):
            self.note(ui_text("运行索引未生成 · ") + last["index_error"])
        self.note(ui_text("记录已结束 · ") + str(Path(last["directory"]) / last.get("index", "")))

    def run_command(self, msg):
        op = msg["action"]
        if op == "create_run":
            self.finishable()
            if not self.space.path:
                raise ValueError(ui_text("请选择实验根目录"))
            if self.space.run or msg["revision"] != self.canvas.revision():
                raise ValueError(ui_text("请重新读取上下文，确认无运行中的记录"))
            goal = msg["goal"] or self.canvas.graph.context.goal
            plan = msg["plan"]
            if not all(isinstance(t, str) and len(t) <= 2000 for t in (goal, plan)):
                raise ValueError(ui_text("目标或计划过长"))
            if not self.supervised.isChecked():
                raise PermissionError(ui_text("需桌面监督模式"))
            from labflow.acceptance import Requirements
            from labflow.exchange import proposal

            from .i18n import criteria as describe

            proposed = proposal(goal, plan, msg.get("conditions"))
            req = msg.get("requirements")
            criteria = ""
            if req is not None:
                req = Requirements.model_validate(req).model_dump()
                criteria = ui_text("\n验收 · ") + describe(req)
            conditions = "".join(f"\n{k} · {v}" for k, v in proposed["fields"].items())
            self.canvas.approve(
                ui_text("确认建立实验记录"),
                ui_text("{}\n{}{}{}\n根目录 {}\n接线警告 {} 条。此操作不启动仪器。").format(
                    goal, plan, conditions, criteria, self.space.path, len(self.canvas.graph.warnings)
                ),
            )
            self.finishable()
            if msg["revision"] != self.canvas.revision() or self.space.run:
                raise ValueError(ui_text("实验已变化，请重新读取上下文"))
            self.canvas.tasks.prepare()
            snapshot = self.canvas.snapshot()
            snapshot["planning"] = proposed
            r = self.space.start(snapshot, goal, plan, requirements=req)
            if self._session:
                self.session.root = self.space.raw()
            self.note(ui_text("Agent · 已建立记录 ") + r["id"])
            return r
        if op == "finish_run":
            self.finishable()
            if self.space.run and self.space.run["state"] != "running" and msg["state"] == "completed":
                raise ValueError(ui_text("暂停或停止中不能标记完成"))
        message = msg["message"]
        if not isinstance(message, str) or not 0 < len(message) <= 500:
            raise ValueError(ui_text("请输入不超过 500 字的消息"))
        state = msg["state"] if op == "finish_run" else None
        if op == "finish_run" and state not in ("completed", "cancelled", "failed"):
            raise ValueError(ui_text("状态不可用"))
        record = self.space.update(msg["run_id"], message, msg.get("progress"), state, msg.get("result"))
        if state:
            self.after_run()
        else:
            self.note("Agent · " + message)
        return record
