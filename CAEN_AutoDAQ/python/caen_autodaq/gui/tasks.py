"""One fold-out under the diagram. Run permissions live only in the device process."""

import time
from concurrent.futures import ThreadPoolExecutor

from labflow import desktop_chat as chat
from labflow.run_analysis import RunAnalysis
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from ..devices.client import rpc
from ..devices.permit import Limits
from ..storage import asjson
from .workspace_ui import button, title


class Tasks(W.QFrame):
    def __init__(self, canvas):
        super().__init__()
        self.canvas = canvas
        self.host = canvas.host
        self.space = self.host.space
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
        self.setMaximumHeight(255)
        col = W.QVBoxLayout(self)
        col.setContentsMargins(12, 6, 12, 9)
        row = W.QHBoxLayout()
        col.addLayout(row)
        self.header = title("实验任务")
        self.header.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        row.addWidget(self.header, 1)
        self.chat_button = button(
            "mcp", "在 Codex 桌面端继续本实验", self.safe(self.chat), "打开 Codex", "secondary"
        )
        row.addWidget(self.chat_button)
        extra = button("more", "会话与实验记录", lambda: None)
        menu = W.QMenu(extra)
        for caption, fn in [
            ("实验交接摘要…", self.briefing),
            ("绑定已有 Codex 会话…", self.bind),
            ("解除会话关联", self.unbind),
            ("重开发送提示", self.reopen),
            ("记录实验事实…", self.remember),
            ("现场核对接线…", self.review_wiring),
            ("核对设备状态…", self.review_devices),
            ("运行历史与报告…", self.reports),
            ("接续中断记录…", self.continue_record),
            ("打开实验目录", self.open_folder),
        ]:
            menu.addAction(caption, self.safe(fn))
        extra.setMenu(menu)
        row.addWidget(extra)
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
        self.status.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        col.addWidget(self.status)
        row = W.QHBoxLayout()
        col.addLayout(row)
        self.plan = button("edit", "建立运行记录，不启动设备", self.safe(self.create), "手写计划")
        self.grant = button("settings", "批准一组固定配置采集或撤销", self.safe(self.authorize), "授权")
        self.pause = button(None, "暂停后停止采集并撤销授权", self.safe(self.toggle), "暂停", "secondary")
        self.finish = button(None, "确认完成本次记录", self.safe(self.complete), "完成", "secondary")
        self.stop = button(
            None,
            "停止共享采集并请求取消仪器任务",
            self.safe(lambda: self.control("stop")),
            "停止实验",
            "stop",
        )
        row.addWidget(self.plan)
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
        self.host.note("任务 · " + str(exc)[:240])
        self.status.setText(str(exc)[:180])
        self.status.setToolTip(str(exc))
        self.setVisible(True)

    def prepare(self):
        if not self.space.path:
            raise ValueError("请选择实验目录")
        j = self.space.journal
        j.ensure(self.space, self.canvas.graph.model_dump(), self.canvas.filename)
        return j

    def briefing(self):
        from labflow.briefing import render

        from .brief_view import view

        dialog = W.QDialog(self)
        dialog.setWindowTitle("实验交接摘要")
        dialog.resize(690, 610)
        layout = W.QVBoxLayout(dialog)
        layout.setContentsMargins(18, 14, 18, 14)
        bar = W.QHBoxLayout()
        stamp = title("", "muted")
        bar.addWidget(title("实验交接"))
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
            stamp.setText("快照   " + data["observed"][:19].replace("T", " ") + " UTC")
            content.setHtml(view(data))
            content.setProperty("snapshotText", render(data))

        def copy():
            W.QApplication.clipboard().setText(content.property("snapshotText"))
            stamp.setText("摘要已复制")

        actions.addWidget(button(None, "重新读取工作台状态", self.safe(refresh), "刷新", "secondary"))
        actions.addStretch()
        actions.addWidget(button(None, "仅复制文本，不发送消息", copy, "复制摘要", "accent"))
        actions.addWidget(button(None, "返回实验", dialog.accept, "关闭", "secondary"))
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
            raise ValueError("请先建立运行记录")
        if self.review is None:
            dlg = WiringReview(self)
            if not dlg.items:
                dlg.deleteLater()
                raise ValueError("没有可核对的实物线缆")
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
            raise ValueError("没有中断记录")
        if proposal is None:
            proposal = review(self.space, self.canvas.snapshot(), self.space.last["id"])
        prompt = (
            f"原记录　{proposal['previous']}　{proposal['previous_progress']}%\n"
            f"目标　{proposal['goal']}\nRaw 文件　{proposal['raw_count']} 个\n"
            + "\n".join(proposal["warnings"])
            + "\n请先核实现场输出和采集已停止。仅建立新计划，原文件保持不变，不恢复设备权限。"
        )
        if proposal.get("requirements"):
            from labflow.acceptance import describe

            prompt += "\n沿用验收条件 · " + describe(proposal["requirements"])
        dlg = W.QMessageBox(self)
        dlg.setWindowTitle("接续中断记录")
        dlg.setTextFormat(C.Qt.PlainText)
        dlg.setText(prompt)
        dlg.setDetailedText(proposal["plan"])
        dlg.setStandardButtons(W.QMessageBox.Yes | W.QMessageBox.No)
        dlg.setDefaultButton(W.QMessageBox.No)
        dlg.button(W.QMessageBox.Yes).setText("已核对，建立新记录")
        dlg.button(W.QMessageBox.No).setText("取消")
        self.host.busy = True
        try:
            if dlg.exec() != W.QMessageBox.Yes:
                raise PermissionError("未确认接续")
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

    def reports(self):
        before = None
        while True:
            page = self.space.journal.history(self.space.run, 20, before)
            rows = page["runs"]
            if not rows:
                raise ValueError("没有更多运行记录")
            states = dict(
                completed="已完成",
                interrupted="中断",
                failed="失败",
                cancelled="已取消",
                running="进行中",
                paused="已暂停",
                stopping="停止中",
            )
            labels = [
                f"{r['id'][4:19]}　{states.get(r['state'], r['state'])}　{r['goal'][:38]}　{r['id'][-8:]}"
                for r in rows
            ]
            if page["before"]:
                labels.append("更早的记录…")
            choice, ok = W.QInputDialog.getItem(
                self, "运行历史", "选择运行，打开报告或运行目录", labels, 0, False
            )
            if not ok:
                return
            idx = labels.index(choice)
            if idx < len(rows):
                row = rows[idx]
                self.host.open_directory(row["index"] or row["directory"])
                return
            before = page["before"]

    def open_folder(self):
        self.host.open_directory(str(self.prepare().folder))

    def submit_chat(self, work, done):
        if self.pending:
            raise RuntimeError("正在核对 Codex 会话")
        self.pending = (self.pool.submit(work), self.space.journal, done)

    def chat(self, task=""):
        j = self.prepare()
        if j.meta.get("pending") and not j.meta.get("thread"):
            self.retry = 0
            if task:
                W.QApplication.clipboard().setText(task)
                raise RuntimeError("首条消息尚未关联，已复制驱动请求，请粘贴到实验会话。")
            self.host.note("等待 Codex 首条消息。已发送但未匹配时可从更多菜单绑定会话链接。")
            return
        self.open_chat(j, task)

    def open_chat(self, j, task):
        if self.pending:
            raise RuntimeError("正在核对 Codex 会话")
        link = chat.url(j.folder, j.meta, task)
        if not j.meta.get("thread"):
            j.commit(pending=True)

        def work():
            if j.meta.get("thread"):
                chat.verify(j.meta["thread"])
            chat.launch(link)

        def opened(_):
            if not j.meta.get("thread"):
                self.retry = 0
                self.host.note("在 Codex 发送预填首条消息后将自动关联")
            else:
                self.host.note("已请求打开实验会话")

        self.submit_chat(work, opened)

    def reopen(self):
        j = self.prepare()
        if j.meta.get("thread"):
            return self.chat()
        if (
            W.QMessageBox.question(
                self,
                "再次打开",
                "仅在还没有发送首条消息时重开，以免产生重复会话。继续？",
                W.QMessageBox.Yes | W.QMessageBox.No,
                W.QMessageBox.No,
            )
            == W.QMessageBox.Yes
        ):
            self.open_chat(j, "")

    def bind(self):
        self.prepare()
        value, ok = W.QInputDialog.getText(
            self, "绑定本机对话", "粘贴 Codex 会话 ID 或 codex://threads/ 链接"
        )
        if ok:
            self.submit_chat(lambda: chat.verify(value), self.bound)

    def bound(self, uid):
        if uid:
            self.space.journal.bind(uid)
            self.host.note("已绑定 Codex · " + uid)

    def unbind(self):
        if self.pending or self.space.run:
            raise ValueError("请先结束运行并等待会话操作完成")
        if (
            W.QMessageBox.question(self, "解除关联", "保留 Codex 对话和实验文件，仅移除关联？")
            == W.QMessageBox.Yes
        ):
            self.prepare().commit(thread=None, pending=False)

    def remember(self):
        text, ok = W.QInputDialog.getMultiLineText(self, "实验记忆", "记录已确认事实、依据和待复查事项")
        if ok:
            self.prepare().append("MEMORY.md", text)

    def create(self):
        dlg = W.QDialog(self)
        dlg.setWindowTitle("建立实验记录")
        dlg.resize(480, 320)
        box = W.QVBoxLayout(dlg)
        goal = W.QLineEdit(self.canvas.graph.context.goal)
        goal.setPlaceholderText("实验目标")
        plan = W.QPlainTextEdit()
        plan.setPlaceholderText("每行一步。建立记录不会启动仪器。")
        plan.setMinimumHeight(126)
        last = self.space.last
        if last:
            goal.setText(last["goal"])
            plan.setPlainText(last["plan"])
        box.addWidget(goal)
        box.addWidget(plan)
        criteria = W.QCheckBox("约定波形研究验收条件")
        box.addWidget(criteria)
        form = W.QWidget()
        opts = W.QFormLayout(form)
        trace = W.QLineEdit()
        trace.setPlaceholderText("归档中的波形字段，例如 samples")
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
            ("留出验证", "holdout"),
            ("另做冻结参数复验", "replicate"),
            ("另一来源归档复验", "separate_archive"),
        ]:
            mode.addItem(name, key)
        interval = W.QCheckBox("需要候选减参考的差值区间")
        interval.setChecked(True)
        opts.addRow("波形字段", trace)
        opts.addRow("通道", channel)
        opts.addRow("每段有效事件下限", count)
        opts.addRow("每个谱峰区计数下限", roi)
        opts.addRow("验证方式", mode)
        opts.addRow(interval)
        criteria.toggled.connect(form.setVisible)
        form.hide()
        box.addWidget(form)
        box.addWidget(button(None, "建立记录", dlg.accept, "建立记录", "accent"))
        if not dlg.exec():
            return
        if not plan.toPlainText().strip() or max(len(plan.toPlainText()), len(goal.text())) > 2000:
            raise ValueError("需填写步骤，目标和计划各限 2000 字")
        self.host.finishable()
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
        self.space.start(self.canvas.snapshot(), goal.text(), plan.toPlainText(), requirements=req)
        if self.host._session:
            self.host.session.root = self.space.raw()
        self.host.note("已建立实验记录")

    def step(self):
        r = self.space.run
        index = self.list.currentRow()
        if not r or index < 0 or r["state"] != "running" or not r.get("steps"):
            return
        names = {
            "进行中": "running",
            "完成": "completed",
            "跳过": "skipped",
            "失败": "failed",
            "待执行": "waiting",
        }
        name, ok = W.QInputDialog.getItem(
            self, "更新步骤", r["steps"][index]["title"], list(names), 0, False
        )
        if ok:
            self.space.update(r["id"], f"步骤 {index + 1} · {name}", step=index, step_status=names[name])
            self.host.note(self.space.run["message"])

    def complete(self):
        self.host.finishable()
        r = self.space.run
        if (
            W.QMessageBox.question(
                self,
                "确认完成",
                "请确认目标已达成且设备已停稳。结束记录？",
                W.QMessageBox.Yes | W.QMessageBox.No,
                W.QMessageBox.No,
            )
            == W.QMessageBox.Yes
        ):
            self.host.finishable()
            self.space.update(r["id"], "现场确认完成", state="completed")
            self.host.after_run()

    def revoke(self):
        token, self.token = self.token, None
        self.permit = None
        if token:
            try:
                rpc("revoke", token=token, timeout=2)
            except Exception as exc:
                self.host.note("本地授权已清除，服务撤销未确认 · " + str(exc))

    def authorize(self):
        if self.token:
            return self.revoke()
        r = self.space.run
        if not r or r["state"] != "running" or not self.host.supervised.isChecked():
            raise PermissionError("请建立记录并开启逐次确认")
        self.host.finishable()
        candidates = {
            self.canvas.link_id(n): n
            for n in self.canvas.graph.nodes
            if self.canvas.adapter(n) == "dt5740" and self.canvas.link_id(n)
        }
        if len(candidates) != 1:
            raise ValueError("请先在画布绑定共享服务的 DT5740")
        key, node = next(iter(candidates.items()))
        lease = self.host.service_state["links"][key]["lease"]
        dlg = W.QDialog(self)
        dlg.setWindowTitle("批准固定配置重复采集 · " + key)
        f = W.QFormLayout(dlg)
        fields = {}
        for k, name, default, high in [
            ("minutes", "授权有效期 (min)", 10, 120),
            ("seconds", "单次最长 (s)", 30, 3600),
            ("targets", "累计目标事件数", 10000, 10000000),
            ("starts", "最多启动次数", 1, 100),
        ]:
            w = W.QSpinBox()
            w.setRange(1, high)
            w.setValue(default)
            fields[k] = w
            f.addRow(name, w)
        f.addRow(W.QLabel("按整块读出，末块可能超出目标。未授权任何参数写入。"))
        f.addRow(button(None, "核对配置", dlg.accept, "核对配置", "accent"))
        if not dlg.exec():
            return
        limits = Limits(**{k: w.value() for k, w in fields.items()})

        def approve(detail):
            self.canvas.approve("授权重复采集", asjson(detail))
            return self.space.run is r and detail["lease"] == lease and detail["key"] == key

        grant = rpc(
            "grant",
            key=key,
            lease=lease,
            run_id=r["id"],
            folder=r["directory"],
            limits=limits.model_dump(),
            confirm=approve,
            timeout=100,
        )
        self.token = grant["token"]
        self.deadline = time.monotonic() + limits.minutes * 60
        self.permit = dict(
            **grant["limits"], node=node.id, key=key, lease=lease, revision=self.canvas.revision()
        )
        self.host.note("固定配置采集授权 · " + asjson(self.permit))

    def acquire(self, params):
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
            raise PermissionError("授权失效")
        try:
            result = rpc("budget_start", token=self.token, run_id=r["id"], params=params, timeout=45)
            self.permit["starts"] -= 1
            self.permit["targets"] -= params["target_events"]
            self.host.session.status()
            self.host.note("已按授权启动 · " + asjson(params))
            return result
        except Exception:
            self.revoke()
            raise

    def toggle(self):
        self.control("resume" if self.space.run["state"] == "paused" else "pause")

    def control(self, action):
        r = self.space.run
        if not r:
            raise ValueError("没有当前记录")
        if action == "resume":
            if r["state"] != "paused":
                raise ValueError("记录未暂停")
            self.host.finishable()
            result = self.space.update(r["id"], "已恢复计划，需重新授权", state="running")
        else:
            if action not in ("pause", "stop"):
                raise ValueError("无效操作")
            self.revoke()
            self.analysis.cancel()
            stopping = action == "stop" or r["state"] == "stopping"
            try:
                result = self.space.update(
                    r["id"],
                    "请求停止" if stopping else "暂停计划并请求停止采集",
                    state="stopping" if stopping else "paused",
                )
            finally:
                svc = self.host.service_state
                try:
                    self.canvas.tek.cancel_tek()
                    if svc.get("task"):
                        rpc("cancel", key=svc["task"], timeout=2)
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
                self.space.run["id"], "记录已取消，未控制的外部程序需另行核对", state="cancelled"
            )
            self.host.after_run()

    def sync(self):
        j = self.space.journal
        if self.pending and self.pending[0].done():
            future, prior, done = self.pending
            self.pending = None
            if prior is j:
                try:
                    done(future.result())
                except Exception as exc:
                    self.error(exc)
        if not self.pending and j.meta.get("pending") and time.monotonic() > self.retry:
            self.retry = time.monotonic() + 15
            self.submit_chat(lambda: chat.locate(j.meta["id"]), self.bound)
        r = self.space.run
        if self.token and (
            not r or time.monotonic() > self.deadline or not self.host.supervised.isChecked()
        ):
            self.revoke()
        if r and r["state"] == "stopping":
            self.settle()
        r = self.space.run
        last = r or self.space.last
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
        self.chat_button.setText(
            "核对中…"
            if self.pending
            else "继续对话"
            if j.meta.get("thread")
            else "等待首条消息"
            if j.meta.get("pending")
            else "打开 Codex"
        )
        self.chat_button.setToolTip(j.meta.get("thread") or "首次请在 Codex 发送预填消息，之后自动关联")
        self.header.setText(last["goal"][:44] if last else "实验任务")
        self.list.clear()
        labels = dict(
            waiting="待执行",
            running="进行中",
            completed="已完成",
            skipped="已跳过",
            failed="失败",
            cancelled="已取消",
            paused="已暂停",
            stopping="待核对停止",
        )
        if last:
            for i, item in enumerate(last.get("steps", [])):
                self.list.addItem(f"{i + 1:02}    {labels[item['status']]}    {item['title']}")
            if not self.list.count():
                self.list.addItem(last["plan"])
        else:
            self.list.addItem("在 Codex 讨论实验目标，或直接新建计划。")
        self.progress.setVisible(bool(last))
        self.progress.setValue(last["progress"] if last else 0)
        info = (
            "双击步骤更新状态"
            if not last
            else (
                labels[last["state"]] if r or last.get("finished") else "上次记录中断，核实设备后新建计划"
            )
            + "   "
            + str(last["progress"])
            + "%   "
            + last["message"]
        )
        if raw.get("state") == "checking":
            info += f" · 核对原始文件 {raw['done']}/{raw['total']}"
        elif raw.get("issues") or raw.get("error"):
            info += " · " + str(raw.get("error") or raw["issues"][0]["reason"])
        elif raw.get("files"):
            info += f" · Raw {raw['files']} 个文件"
        if self.permit:
            info += f" · 剩余 {self.permit['starts']} 次 / 目标 {self.permit['targets']}"
        if analysis:
            progress = analysis["progress"]
            info = (
                "正在取消分析"
                if analysis.get("cancel_requested")
                else "离线分析 · " + progress.get("message", "准备中")
            )
            if progress.get("total") and progress["stage"] in ("training", "validation"):
                info += f" · 已扫描 {progress['done']}/{progress['total']} 行"
        if r and r.get("requirements") and not analysis:
            from labflow.acceptance import evaluate

            result = evaluate(r)
            info = ("验收已满足" if result["met"] else "待验收 · " + result["missing"][0]) + "   " + info
        if self.host.service_error:
            info = "设备待核对 · " + self.host.service_error
        self.status.setText(info)
        self.status.setToolTip(info)
        self.plan.setVisible(not r)
        for w in (self.grant, self.pause, self.finish, self.stop):
            w.setVisible(bool(r))
        self.pause.setText("继续" if r and r["state"] == "paused" else "暂停")
        self.pause.setEnabled(bool(r and r["state"] != "stopping"))
        self.grant.setText("撤销授权" if self.token else "授权")
        self.grant.setEnabled(
            bool(self.token or (r and r["state"] == "running" and not self.host.service_error))
        )
        self.finish.setEnabled(
            bool(r and r["state"] == "running" and not self.analysis.busy and not self.host.service_error)
        )
        self.toggle_button.setText("任务 " + str(last["progress"]) + "%" if r else "实验任务")
