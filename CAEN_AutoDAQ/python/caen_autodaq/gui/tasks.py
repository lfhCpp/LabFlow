"""Modeless task window. Run permissions live only in the device process."""

import time
from concurrent.futures import ThreadPoolExecutor

from labflow import agents
from labflow.run_analysis import RunAnalysis
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from ..devices.client import rpc
from ..devices.permit import Limits
from ..storage import asjson
from .experiment import ExperimentDialog
from .i18n import ui_text
from .workspace_ui import button, title


class Tasks(ExperimentDialog):
    def __init__(self, canvas):
        super().__init__(canvas)
        self.token = None
        self.permit = None
        self.deadline = 0
        self.last = None
        self.pool = ThreadPoolExecutor(1)
        self.analysis = RunAnalysis()
        self.review = None
        self.pending = None
        self.retry = 0
        self.setObjectName("activities")
        col = W.QVBoxLayout(self.current)
        col.setContentsMargins(8, 16, 8, 8)
        self.header = title("")
        self.header.setWordWrap(True)
        self.header.setTextFormat(C.Qt.PlainText)
        col.addWidget(self.header)
        extra = button("more", ui_text("会话与实验记录"), lambda: None)
        menu = W.QMenu(extra)
        self.plan = menu.addAction(ui_text("手写计划"), self.safe(self.create))
        self.chat_action = menu.addAction(ui_text("打开 Agent"), self.safe(self.chat))
        self.providers = menu.addMenu(ui_text("选择 Agent"))
        self.choices = {}
        for name, adapter in agents.adapters().items():
            choice = self.providers.addAction(
                adapter.label, self.safe(lambda name=name: self.choose_agent(name))
            )
            choice.setCheckable(True)
            self.choices[name] = choice
        self.bind_action = menu.addAction(ui_text("绑定已有会话…"), self.safe(self.bind))
        self.unlink_action = menu.addAction(ui_text("解除会话关联"), self.safe(self.unbind))
        self.reopen_action = menu.addAction(ui_text("重开发送提示"), self.safe(self.reopen))
        menu.addSeparator()
        for caption, fn in [
            (ui_text("实验交接摘要…"), self.briefing),
            (ui_text("记录实验事实…"), self.remember),
            (ui_text("现场核对接线…"), self.review_wiring),
            (ui_text("核对设备状态…"), self.review_devices),
            (ui_text("接续中断记录…"), self.continue_record),
            (ui_text("打开实验目录"), self.open_folder),
        ]:
            menu.addAction(caption, self.safe(fn))
        self.source_action = menu.addAction(ui_text("查看复用来源…"), self.safe(self.show_reference))
        self.source_action.setVisible(False)
        extra.setMenu(menu)
        self.tabs.setCornerWidget(extra)
        self.list = W.QListWidget()
        self.list.setMinimumHeight(65)
        self.list.itemDoubleClicked.connect(self.safe(self.step))
        col.addWidget(self.list, 1)
        self.progress = W.QProgressBar()
        self.progress.setFixedHeight(5)
        self.progress.setTextVisible(False)
        self.progress.setStyleSheet(
            "QProgressBar{background:#e3e9f2;border:none} QProgressBar::chunk{background:#285ed7}"
        )
        col.addWidget(self.progress)
        self.status = title("", "muted")
        self.status.setWordWrap(True)
        self.status.setTextFormat(C.Qt.PlainText)
        self.status.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        col.addWidget(self.status)
        row = W.QHBoxLayout()
        col.addLayout(row)
        self.grant = button(
            "settings", ui_text("批准一组固定配置采集或撤销"), self.safe(self.authorize), ui_text("授权")
        )
        self.pause = button(
            None,
            ui_text("暂停后停止采集并撤销授权"),
            self.safe(self.toggle),
            ui_text("暂停"),
            "secondary",
        )
        self.finish = button(
            None, ui_text("确认完成本次记录"), self.safe(self.complete), ui_text("完成"), "secondary"
        )
        self.stop = button(
            None,
            ui_text("停止共享采集并请求取消仪器任务"),
            self.safe(lambda: self.control("stop")),
            ui_text("停止实验"),
            "stop",
        )
        row.addStretch()
        for b in [self.grant, self.pause, self.finish, self.stop]:
            row.addWidget(b)
        self.hide()

    def safe(self, fn):
        def invoke(*args):
            try:
                fn()
            except Exception as exc:
                self.error(exc)

        return invoke

    def error(self, exc):
        self.host.note(ui_text("任务 · ") + str(exc)[:240])
        self.show()
        self.feedback.setText(str(exc)[:180])
        self.feedback.setToolTip(str(exc))
        self.feedback.show()

    def prepare(self):
        if not self.space.path:
            raise ValueError(ui_text("请选择实验目录"))
        j = self.space.journal
        j.ensure(self.space, self.canvas.graph.model_dump(), self.canvas.filename)
        return j

    def briefing(self):
        from labflow.briefing import render

        from .brief_view import view
        from .i18n import LANG

        dialog = W.QDialog(self)
        dialog.setWindowTitle(ui_text("实验交接摘要"))
        dialog.resize(690, 610)
        layout = W.QVBoxLayout(dialog)
        layout.setContentsMargins(18, 14, 18, 14)
        bar = W.QHBoxLayout()
        stamp = title("", "muted")
        bar.addWidget(title(ui_text("实验交接")))
        bar.addStretch()
        bar.addWidget(stamp)
        layout.addLayout(bar)
        content = W.QTextBrowser()
        content.setOpenLinks(False)
        content.setOpenExternalLinks(False)
        content.setReadOnly(True)
        content.setStyleSheet(
            "QTextBrowser {background:#ffffff; padding:5px 10px; color:#24354a; border:1px solid #dbe2eb;}"
        )
        layout.addWidget(content)
        actions = W.QHBoxLayout()
        layout.addLayout(actions)

        def refresh():
            data = self.host.dispatch({"action": "brief"})
            stamp.setText(ui_text("快照   ") + data["observed"][:19].replace("T", " ") + " UTC")
            content.setHtml(view(data))
            content.setProperty(
                "snapshotText",
                render(data)
                if LANG == "zh"
                else content.toPlainText()
                + "\nExperiment ID: "
                + str(data["experiment_id"])
                + "\nRevision: "
                + data["revision"],
            )

        def copy():
            W.QApplication.clipboard().setText(content.property("snapshotText"))
            stamp.setText(ui_text("摘要已复制"))

        actions.addWidget(
            button(None, ui_text("重新读取工作台状态"), self.safe(refresh), ui_text("刷新"), "secondary")
        )
        actions.addStretch()
        actions.addWidget(
            button(None, ui_text("仅复制文本，不发送消息"), copy, ui_text("复制摘要"), "accent")
        )
        actions.addWidget(button(None, ui_text("返回实验"), dialog.accept, ui_text("关闭"), "secondary"))
        refresh()
        dialog.exec()
        dialog.deleteLater()

    def review_devices(self):
        from .operation_review import review

        self.revoke()
        review(self, self.host.note)
        self.host.poll_devices()

    def review_wiring(self):
        from .wiring_review import WiringReview

        if not self.space.run or self.space.run["state"] != "running":
            raise ValueError(ui_text("请先建立运行记录"))
        if self.review is None:
            dlg = WiringReview(self)
            if not dlg.items:
                dlg.deleteLater()
                raise ValueError(ui_text("没有可核对的实物线缆"))
            self.review = dlg

            def release():
                self.review = None
                dlg.deleteLater()

            dlg.finished.connect(release)
        self.review.show()
        self.review.raise_()
        self.review.activateWindow()
        return dict(pending=True, run_id=self.review.uid)

    def continue_record(self, proposal=None):
        from labflow.recovery import review

        self.host.finishable()
        if not self.space.last:
            raise ValueError(ui_text("没有中断记录"))
        if proposal is None:
            proposal = review(self.space, self.canvas.snapshot(), self.space.last["id"])
        prompt = (
            ui_text("原记录\u3000{}\u3000{}%\n目标\u3000{}\nRaw 文件\u3000{} 个\n").format(
                proposal["previous"],
                proposal["previous_progress"],
                proposal["goal"],
                proposal["raw_count"],
            )
            + "\n".join(proposal["warnings"])
            + ui_text("\n请先核实现场输出和采集已停止。仅建立新计划，原文件保持不变，不恢复设备权限。")
        )
        if proposal.get("requirements"):
            from .i18n import criteria as describe

            prompt += ui_text("\n沿用验收条件 · ") + describe(proposal["requirements"])
        dlg = W.QMessageBox(self)
        dlg.setWindowTitle(ui_text("接续中断记录"))
        dlg.setTextFormat(C.Qt.PlainText)
        dlg.setText(prompt)
        dlg.setDetailedText(proposal["plan"])
        dlg.setStandardButtons(W.QMessageBox.Yes | W.QMessageBox.No)
        dlg.setDefaultButton(W.QMessageBox.No)
        dlg.button(W.QMessageBox.Yes).setText(ui_text("已核对，建立新记录"))
        dlg.button(W.QMessageBox.No).setText(ui_text("取消"))
        self.host.busy = True
        try:
            if dlg.exec() != W.QMessageBox.Yes:
                raise PermissionError(ui_text("未确认接续"))
        finally:
            self.host.busy = False
        self.host.poll_devices()
        self.host.finishable()
        self.revoke()
        result = self.space.continue_record(self.canvas.snapshot(), proposal)
        if self.host._session:
            self.host.session.root = self.space.raw()
        self.host.note(result["message"])
        return result

    def show_reference(self):
        journal = self.space.journal
        ref = journal.reference()
        if not ref:
            return
        dlg = W.QDialog(self)
        dlg.setWindowTitle(ui_text("查看复用来源…"))
        dlg.resize(620, 440)
        col = W.QVBoxLayout(dlg)
        col.addWidget(title(ui_text("历史参考 · 不代表本次实验结果")))
        report = W.QPlainTextEdit()
        report.setReadOnly(True)
        from labflow.acceptance import describe

        draft = journal.meta.get("draft", {})
        lines = [ui_text("来源") + "  " + journal.meta["reused_from"]["name"]]
        if ref.get("unavailable"):
            lines.append(ui_text("参考记录不可用"))
        else:
            if ref.get("directory"):
                lines.extend(
                    [
                        ui_text("运行") + "  " + str(ref.get("reference_run_id") or ref.get("run_id")),
                        ref["directory"],
                    ]
                )
            for field, heading in [("goal", "目标"), ("plan", "计划")]:
                if draft.get(field):
                    lines.extend(["", ui_text(heading), draft[field]])
            if draft.get("requirements"):
                lines.extend(["", ui_text("研究验收"), describe(draft["requirements"])])
            if ref.get("analyses") or ref.get("results"):
                lines.extend(["", ui_text("分析与报告")])
                for job in ref["analyses"]:
                    lines.append(" · ".join(str(job.get(k) or "—") for k in ("kind", "state", "job_id")))
                    if job.get("unverified"):
                        lines.append(ui_text("待核对"))
                    elif job.get("protocol"):
                        lines.append(asjson(job["protocol"]))
                lines.extend(str(path) for path in ref["results"])
        report.setPlainText("\n".join(lines))
        col.addWidget(report)
        dlg.exec()

    def open_folder(self):
        self.host.open_directory(str(self.prepare().folder))

    def choose_agent(self, name):
        if name not in agents.adapters():
            raise ValueError(ui_text("请选择可用的 Agent"))
        if self.pending or self.space.run:
            self.last = None
            raise ValueError(ui_text("请先结束运行并等待会话操作完成"))
        j = self.prepare()
        j.commit(agent=name)
        self.retry = 0
        self.last = None
        self.sync()

    def submit_chat(self, work, done):
        if self.pending:
            raise RuntimeError(ui_text("正在核对 Agent 会话"))
        j = self.space.journal
        self.pending = (self.pool.submit(work), j, agents.selected(j.meta), done)

    def chat(self, task=""):
        j = self.prepare()
        name = agents.selected(j.meta)
        thread, pending = agents.session(j.meta, name)
        if pending and not thread:
            self.retry = 0
            if task:
                W.QApplication.clipboard().setText(task)
                raise RuntimeError(ui_text("首条消息尚未关联，已复制驱动请求，请粘贴到实验会话。"))
            self.host.note(ui_text("请发送首条消息或手动绑定已有会话"))
            return
        self.open_chat(j, task)

    def open_chat(self, j, task):
        name = agents.selected(j.meta)
        adapter = agents.adapters()[name]
        thread, _ = agents.session(j.meta, name)
        folder, experiment = j.folder, j.meta["id"]

        def opened(key):
            if not thread:
                if key:
                    self.bound(key)
                elif adapter.locate:
                    j.set_session(name, pending=True)
                    self.retry = 0
                    self.host.note(ui_text("请发送首条消息或手动绑定已有会话"))
                    return
            if task and getattr(adapter, "clipboard", False):
                W.QApplication.clipboard().setText(" ".join(task.splitlines()))
                self.host.note(ui_text("已复制驱动请求，请粘贴到 Agent 对话中。"))
            else:
                self.host.note(ui_text("已请求打开实验会话"))

        self.submit_chat(lambda: adapter.launch(folder, experiment, thread, task), opened)

    def reopen(self):
        j = self.prepare()
        if (
            W.QMessageBox.question(
                self,
                ui_text("再次打开"),
                ui_text("仅在还没有发送首条消息时重开，以免产生重复会话。继续？"),
                W.QMessageBox.Yes | W.QMessageBox.No,
                W.QMessageBox.No,
            )
            == W.QMessageBox.Yes
        ):
            self.open_chat(j, "")

    def bind(self):
        if self.space.run or self.pending:
            raise ValueError(ui_text("请先结束运行并等待会话操作完成"))
        j = self.prepare()
        adapter = agents.adapters()[agents.selected(j.meta)]
        value, ok = W.QInputDialog.getText(self, ui_text("绑定本机对话"), adapter.hint)
        if ok and j is self.space.journal:
            self.submit_chat(lambda: adapter.verify(j.folder, value), self.bound)

    def bound(self, uid):
        if uid:
            j = self.space.journal
            name = agents.selected(j.meta)
            j.bind(uid, name)
            self.host.note(agents.adapters()[name].label + " · " + uid)

    def unbind(self):
        if self.pending or self.space.run:
            raise ValueError(ui_text("请先结束运行并等待会话操作完成"))
        j = self.prepare()
        name = agents.selected(j.meta)
        if (
            W.QMessageBox.question(
                self, ui_text("解除关联"), ui_text("仅解除当前 Agent 关联，保留对话和实验文件？")
            )
            == W.QMessageBox.Yes
            and j is self.space.journal
            and not self.space.run
        ):
            j.set_session(name)

    def remember(self):
        text, ok = W.QInputDialog.getMultiLineText(
            self, ui_text("实验记忆"), ui_text("记录已确认事实、依据和待复查事项")
        )
        if ok:
            self.prepare().append("MEMORY.md", text)

    def create(self):
        dlg = W.QDialog(self)
        dlg.setWindowTitle(ui_text("建立实验记录"))
        dlg.resize(480, 320)
        box = W.QVBoxLayout(dlg)
        if self.save_info.isEnabled():
            self.save_context()
        goal = self.canvas.graph.context.goal
        if not goal.strip():
            self.tabs.setCurrentWidget(self.info)
            self.fields["goal"].setFocus()
            raise ValueError(ui_text("请填写目标"))
        revision = self.canvas.revision()
        plan = W.QPlainTextEdit()
        plan.setPlaceholderText(ui_text("每行一步。建立记录不会启动仪器。"))
        plan.setMinimumHeight(126)
        last = self.space.last
        if last:
            plan.setPlainText(last["plan"])
        draft = self.space.journal.meta.get("draft", {}) if not last else {}
        if draft:
            plan.setPlainText(draft.get("plan", ""))
        summary = title(goal)
        summary.setTextFormat(C.Qt.PlainText)
        summary.setWordWrap(True)
        box.addWidget(summary)
        box.addWidget(plan)
        criteria = W.QCheckBox(ui_text("约定波形研究验收条件"))
        box.addWidget(criteria)
        form = W.QWidget()
        opts = W.QFormLayout(form)
        trace = W.QLineEdit()
        trace.setPlaceholderText(ui_text("归档中的波形字段，例如 samples"))
        channel = W.QSpinBox()
        channel.setRange(0, 65535)
        count = W.QSpinBox()
        count.setRange(1, 1000000000)
        count.setValue(10000)
        roi = W.QSpinBox()
        roi.setRange(1, 1000000000)
        roi.setValue(1)
        mode = W.QComboBox()
        for name, key in [
            (ui_text("留出验证"), "holdout"),
            (ui_text("另做冻结参数复验"), "replicate"),
            (ui_text("另一来源归档复验"), "separate_archive"),
        ]:
            mode.addItem(name, key)
        interval = W.QCheckBox(ui_text("需要候选减参考的差值区间"))
        interval.setChecked(True)
        opts.addRow(ui_text("波形字段"), trace)
        opts.addRow(ui_text("通道"), channel)
        opts.addRow(ui_text("每段有效事件下限"), count)
        opts.addRow(ui_text("每个谱峰区计数下限"), roi)
        opts.addRow(ui_text("验证方式"), mode)
        opts.addRow(interval)
        criteria.toggled.connect(form.setVisible)
        form.hide()
        if draft.get("requirements"):
            from labflow.acceptance import Requirements

            req = Requirements.model_validate(draft["requirements"])
            trace.setText(req.trace)
            channel.setValue(req.channel)
            count.setValue(req.min_valid)
            roi.setValue(req.min_roi_entries)
            mode.setCurrentIndex(mode.findData(req.verification))
            interval.setChecked(req.require_interval)
            criteria.setChecked(True)
        box.addWidget(form)
        box.addWidget(button(None, ui_text("建立记录"), dlg.accept, ui_text("建立记录"), "accent"))
        if not dlg.exec():
            return
        if not plan.toPlainText().strip() or max(len(plan.toPlainText()), len(goal)) > 2000:
            raise ValueError(ui_text("需填写步骤，目标和计划各限 2000 字"))
        self.host.finishable()
        if self.canvas.revision() != revision:
            raise ValueError(ui_text("实验已变化，请重新读取上下文"))
        self.prepare()
        req = None
        if criteria.isChecked():
            req = dict(
                trace=trace.text().strip(),
                channel=channel.value(),
                min_valid=count.value(),
                min_roi_entries=roi.value(),
                verification=mode.currentData(),
                require_interval=interval.isChecked(),
            )
        self.space.start(self.canvas.snapshot(), goal, plan.toPlainText(), requirements=req)
        if self.host._session:
            self.host.session.root = self.space.raw()
        self.host.note(ui_text("已建立实验记录"))

    def step(self):
        r = self.space.run
        index = self.list.currentRow()
        if not r or index < 0 or r["state"] != "running" or not r.get("steps"):
            return
        names = {
            ui_text("进行中"): "running",
            ui_text("完成"): "completed",
            ui_text("跳过"): "skipped",
            ui_text("失败"): "failed",
            ui_text("待执行"): "waiting",
        }
        name, ok = W.QInputDialog.getItem(
            self, ui_text("更新步骤"), r["steps"][index]["title"], list(names), 0, False
        )
        if ok:
            self.space.update(
                r["id"],
                ui_text("步骤 {} · {}").format(index + 1, name),
                step=index,
                step_status=names[name],
            )
            self.host.note(self.space.run["message"])

    def complete(self):
        self.host.finishable()
        r = self.space.run
        if (
            W.QMessageBox.question(
                self,
                ui_text("确认完成"),
                ui_text("请确认目标已达成且设备已停稳。结束记录？"),
                W.QMessageBox.Yes | W.QMessageBox.No,
                W.QMessageBox.No,
            )
            == W.QMessageBox.Yes
        ):
            self.host.finishable()
            self.space.update(r["id"], ui_text("现场确认完成"), state="completed")
            self.host.after_run()

    def revoke(self):
        token, self.token = self.token, None
        self.permit = None
        if token:
            try:
                rpc("revoke", token=token, timeout=2)
            except Exception as exc:
                self.host.note(ui_text("本地授权已清除，服务撤销未确认 · ") + str(exc))

    def public_permit(self):
        if not self.permit:
            return None
        return dict(
            {k: v for k, v in self.permit.items() if k != "lease"},
            remaining_seconds=max(0, int(self.deadline - time.monotonic())),
        )

    def authorize(self, proposal=None):
        if self.token:
            return self.revoke()
        r = self.space.run
        if not r or r["state"] != "running" or not self.host.supervised.isChecked():
            raise PermissionError(ui_text("请建立记录并开启逐次确认"))
        self.host.finishable()
        candidates = {
            self.canvas.link_id(n): n
            for n in self.canvas.graph.nodes
            if self.canvas.adapter(n) == "dt5740" and self.canvas.link_id(n)
        }
        if len(candidates) != 1:
            raise ValueError(ui_text("请先在画布绑定共享服务的 DT5740"))
        key, node = next(iter(candidates.items()))
        lease = self.host.service_state["links"][key]["lease"]
        if self.host.service_state.get("protocol", 0) < 19:
            raise PermissionError("Restart idle device service for run limits")
        revision = self.canvas.revision()
        if proposal is not None:
            limits = Limits.model_validate(proposal)
        else:
            dlg = W.QDialog(self)
            dlg.setWindowTitle(ui_text("批准固定配置重复采集 · ") + key)
            f = W.QFormLayout(dlg)
            fields = {}
            for k, name, default, high in [
                ("minutes", ui_text("授权有效期 (min)"), 10, 120),
                ("seconds", ui_text("单次最长 (s)"), 30, 3600),
                ("targets", ui_text("累计目标事件数"), 10000, 10000000),
                ("starts", ui_text("最多启动次数"), 1, 100),
            ]:
                w = W.QSpinBox()
                w.setRange(1, high)
                w.setValue(default)
                fields[k] = w
                f.addRow(name, w)
            f.addRow(W.QLabel(ui_text("按整块读出，末块可能超出目标。未授权任何参数写入。")))
            f.addRow(button(None, ui_text("核对配置"), dlg.accept, ui_text("核对配置"), "accent"))
            if not dlg.exec():
                return
            limits = Limits(**{k: w.value() for k, w in fields.items()})

        bias = None
        if limits.scan:
            from ..devices.scan import binding

            if self.host.service_state.get("protocol", 0) < 24:
                raise PermissionError("Restart idle device service for protocol 24")
            bias = binding(self.canvas, limits.scan)

        def approve(detail):
            if detail["limits"] != limits.model_dump():
                return False
            title = (
                ui_text("允许限定范围内的阈值写入和采集") if limits.threshold else ui_text("授权重复采集")
            )
            summary = ui_text("整包停止，可能超额。结束后保留末次配置。")
            if limits.scan:
                spec = limits.scan
                title = ui_text("批准本次高压扫描和采集")
                bounds = (
                    str(spec.points)
                    if spec.points
                    else f"{spec.min_v}–{spec.max_v} V · Δ ≤ {spec.max_step_v} V"
                )
                summary = (
                    ui_text("本次范围内不再逐点确认。请现场值守。")
                    + "\n"
                    + f"{bias['key']} CH{spec.channel} → {key}   ·   {bounds}   ·   {spec.count} pts\n{spec.current_ua} µA   ·   {spec.output_s} s   ·   {limits.starts} runs   ·   {limits.targets} events\n"
                    + summary
                )
            self.canvas.approve(title, summary + "\n" + asjson(detail))
            if (
                revision != self.canvas.revision()
                or self.host.service_error
                or not self.host.supervised.isChecked()
            ):
                return False
            return self.space.run is r and detail["lease"] == lease and detail["key"] == key

        grant = rpc(
            "grant",
            key=key,
            lease=lease,
            run_id=r["id"],
            folder=r["directory"],
            limits=limits.model_dump(),
            bias=bias,
            confirm=approve,
            timeout=100,
        )
        self.token = grant["token"]
        self.deadline = time.monotonic() + limits.minutes * 60
        self.permit = dict(
            **grant["limits"], node=node.id, key=key, lease=lease, revision=self.canvas.revision()
        )
        self.next_heartbeat = 0
        self.host.note(ui_text("授权重复采集") + " · " + asjson(self.public_permit()))

    def heartbeat(self):
        if not self.token or not self.permit.get("scan") or time.monotonic() < self.next_heartbeat:
            return
        self.next_heartbeat = time.monotonic() + 1
        try:
            if (
                self.host.service_state.get("emergency", {}).get("latched")
                or self.permit["revision"] != self.canvas.revision()
                or not self.host.supervised.isChecked()
            ):
                raise PermissionError("Scan supervision changed")
            self.permit["progress"] = rpc("supervisor_alive", token=self.token, timeout=1)
        except Exception as exc:
            self.revoke()
            self.host.note(str(exc))

    def acquire(self, params, operation="start"):
        r = self.space.run
        if (
            not self.token
            or not r
            or r["state"] != "running"
            or self.host.service_error
            or not self.host.supervised.isChecked()
            or self.permit["revision"] != self.canvas.revision()
        ):
            self.revoke()
            raise PermissionError(ui_text("授权失效"))
        try:
            config = operation == "configure"
            result = rpc(
                "budget_configure" if config else "budget_start",
                token=self.token,
                run_id=r["id"],
                params=params,
                timeout=45,
            )
            if config:
                self.permit["threshold"]["writes"] -= 1
            else:
                self.permit["starts"] -= 1
                self.permit["targets"] -= params["target_events"]
            self.host.session.status()
            self.host.note(operation + " · " + asjson(params))
            return result
        except Exception:
            self.revoke()
            raise

    def toggle(self):
        self.control("resume" if self.space.run["state"] == "paused" else "pause")

    def control(self, action):
        r = self.space.run
        if not r:
            raise ValueError(ui_text("没有当前记录"))
        if action == "resume":
            if r["state"] != "paused":
                raise ValueError(ui_text("记录未暂停"))
            self.host.finishable()
            result = self.space.update(r["id"], ui_text("已恢复计划，需重新授权"), state="running")
        else:
            if action not in ("pause", "stop"):
                raise ValueError(ui_text("无效操作"))
            self.revoke()
            self.analysis.cancel()
            stopping = action == "stop" or r["state"] == "stopping"
            try:
                result = self.space.update(
                    r["id"],
                    ui_text("请求停止") if stopping else ui_text("暂停计划并请求停止采集"),
                    state="stopping" if stopping else "paused",
                )
            finally:
                svc = self.host.service_state
                try:
                    self.canvas.tek.cancel_tek()
                    for key in svc.get("tasks", [svc["task"]] if svc.get("task") else []):
                        try:
                            rpc("cancel", key=key, timeout=2)
                        except (OSError, RuntimeError) as exc:
                            self.host.note(str(exc))
                finally:
                    if self.host.active or svc.get("caen", {}).get("active"):
                        self.host.session.stop()
            if stopping:
                self.settle()
        self.host.note(result["message"])
        return self.space.run or self.space.last

    def settle(self):
        if self.space.run and self.space.run["state"] == "stopping":
            svc = self.host.service_state
            if (
                self.analysis.busy
                or self.host.service_error
                or svc.get("caen", {}).get("active")
                or svc.get("busy")
                or svc.get("task")
                or self.host.active
                or self.host.job
                or self.host.busy
                or (self.host.daq and self.host.daq.job)
            ):
                return
            if svc.get("caen", {}).get("needs_reconnect") or any(
                link["state"] == "unknown" for link in svc["links"].values()
            ):
                return
            self.space.update(
                self.space.run["id"], ui_text("记录已取消，未控制的外部程序需另行核对"), state="cancelled"
            )
            self.host.after_run()

    def sync(self):
        j = self.space.journal
        if self.pending and self.pending[0].done():
            future, prior, provider, done = self.pending
            self.pending = None
            if prior is j and provider == j.meta.get("agent", agents.DEFAULT):
                try:
                    done(future.result())
                except Exception as exc:
                    self.error(exc)
        name = j.meta.get("agent", agents.DEFAULT)
        adapter = agents.adapters().get(name) if isinstance(name, str) else None
        thread, waiting = agents.session(j.meta, name) if adapter else (None, False)
        if not self.pending and waiting and adapter.locate and time.monotonic() > self.retry:
            self.retry = time.monotonic() + 15
            self.submit_chat(lambda: adapter.locate(j.meta["id"]), self.bound)
        r = self.space.run
        if self.token and (
            not r
            or r["state"] != "running"
            or time.monotonic() > self.deadline
            or not self.host.supervised.isChecked()
            or self.permit["revision"] != self.canvas.revision()
            or self.host.service_state["links"].get(self.permit["key"], {}).get("lease")
            != self.permit["lease"]
        ):
            self.revoke()
        if r and r["state"] == "stopping":
            self.settle()
        r = self.space.run
        last = r
        if self.isVisible():
            self.refresh_context()
        analysis = self.analysis.snapshot() if self.analysis.busy else {}
        raw = self.space.raw_tracker.progress
        signature = (
            self.host.service_error,
            raw,
            analysis,
            id(j),
            j.meta.copy(),
            id(last),
            bool(self.pending),
            str(self.permit),
        )
        if signature == self.last:
            return
        self.last = signature
        self.source_action.setVisible(bool(j.meta.get("reused_from")))
        for key, choice in self.choices.items():
            choice.setChecked(name == key)
        idle = not self.pending and not r
        self.providers.setEnabled(idle)
        self.bind_action.setEnabled(bool(adapter and idle and not thread))
        self.unlink_action.setEnabled(bool(adapter and idle and (thread or waiting)))
        self.reopen_action.setVisible(waiting)
        self.chat_action.setEnabled(bool(adapter and not self.pending))
        caption = (
            ui_text("核对中…")
            if self.pending
            else ui_text("继续对话")
            if thread
            else ui_text("等待首条消息")
            if waiting
            else ui_text("打开 Agent")
        )
        self.chat_action.setText(
            caption + " · " + adapter.label if adapter else ui_text("请选择可用的 Agent")
        )
        self.chat_action.setToolTip(thread or "")
        self.header.setText(last["goal"][:80] if last else ui_text("暂无运行中的实验"))
        self.header.setToolTip(last["goal"] if last else "")
        self.list.clear()
        labels = dict(
            waiting=ui_text("待执行"),
            running=ui_text("进行中"),
            completed=ui_text("已完成"),
            skipped=ui_text("已跳过"),
            failed=ui_text("失败"),
            cancelled=ui_text("已取消"),
            paused=ui_text("已暂停"),
            stopping=ui_text("待核对停止"),
        )
        if last:
            for i, item in enumerate(last.get("steps", [])):
                self.list.addItem(f"{i + 1:02}    {labels[item['status']]}    {item['title']}")
            if not self.list.count():
                self.list.addItem(last["plan"])
        self.list.setVisible(bool(last))
        self.progress.setVisible(bool(last))
        self.progress.setValue(last["progress"] if last else 0)
        info = f"{labels[r['state']]}   {r['progress']}%   {r['message']}" if r else ""
        if not r and self.space.last and not self.space.last.get("finished"):
            info = ui_text("上次记录中断，请在更多菜单核对并接续")
        if raw.get("state") == "checking":
            info += ui_text(" · 核对原始文件 {}/{}").format(raw["done"], raw["total"])
        elif raw.get("issues") or raw.get("error"):
            info += " · " + str(raw.get("error") or raw["issues"][0]["reason"])
        elif raw.get("files"):
            info += ui_text(" · Raw {} 个文件").format(raw["files"])
        if self.permit:
            info += ui_text(" · 剩余 {} 次 / 目标 {}").format(
                self.permit["starts"], self.permit["targets"]
            )
        if self.permit and self.permit.get("progress"):
            state = self.permit["progress"]
            spec = self.permit["scan"]
            info += f"  ·  {state['point'] + 1}/{len(spec['points'] or []) or spec['max_points']}  ·  {state['remaining_s']} s"
        if analysis:
            progress = analysis["progress"]
            info = (
                ui_text("正在取消分析")
                if analysis.get("cancel_requested")
                else ui_text("离线分析 · ") + progress.get("message", ui_text("准备中"))
            )
            if progress.get("total") and progress["stage"] in ("training", "validation"):
                info += ui_text(" · 已扫描 {}/{} 行").format(progress["done"], progress["total"])
        if r and r.get("requirements") and not analysis:
            from labflow.acceptance import evaluate

            result = evaluate(r)
            info = (
                (ui_text("验收已满足") if result["met"] else ui_text("待验收 · ") + result["missing"][0])
                + "   "
                + info
            )
        if self.host.service_error:
            info = ui_text("设备待核对 · ") + self.host.service_error
        self.status.setVisible(bool(info))
        self.status.setText(info)
        self.status.setToolTip(info)
        self.plan.setVisible(not r)
        for w in (self.grant, self.pause, self.finish, self.stop):
            w.setVisible(bool(r))
        self.pause.setText(ui_text("继续") if r and r["state"] == "paused" else ui_text("暂停"))
        self.pause.setEnabled(bool(r and r["state"] != "stopping"))
        self.grant.setText(ui_text("撤销授权") if self.token else ui_text("授权"))
        self.grant.setEnabled(
            bool(self.token or (r and r["state"] == "running" and not self.host.service_error))
        )
        self.finish.setEnabled(
            bool(r and r["state"] == "running" and not self.analysis.busy and not self.host.service_error)
        )
        self.toggle_button.setText(ui_text("实验") + (f"  {r['progress']}%" if r else ""))
