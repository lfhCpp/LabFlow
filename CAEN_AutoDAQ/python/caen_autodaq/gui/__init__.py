"""Canvas shell and local desktop dispatcher. Instrument panels load on demand."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from labflow.workspace import Workspace
from PySide6 import QtCore as C
from PySide6 import QtGui as G
from PySide6 import QtWidgets as W

from ..devices import api
from ..devices.client import RemoteSession
from ..mcp.bridge import Bridge, request
from .canvas import Canvas
from .common import STYLE, action, label
from .i18n import install_qt, model_text, ui_text
from .projects import Projects

__all__ = ["C", "G", "W", "Window", "launch"]


def present(view):
    if view.isMinimized():
        view.showNormal()
    view.show()
    view.raise_()
    view.activateWindow()


class Desktop(Projects, W.QMainWindow):
    def __init__(self, path=None, *, existing=None):
        super().__init__()
        self.setWindowTitle(ui_text("LabFlow   /   实验画布"))
        self.resize(1470, 820)
        self.setStyleSheet(STYLE)
        self.space = Workspace()
        self.service_error = None
        self.service_state = {"links": {}}
        self.device_manager = None
        self.software_result = {"state": "idle"}
        self.connection_result = {"state": "idle"}
        self.daq = None
        self._session = None
        self.panels = {}
        self.disabled = set()
        self._busy = False
        self.pool = ThreadPoolExecutor(1)
        self.job = None
        self.supervised = W.QCheckBox(ui_text("监督模式 · 逐次确认"))
        center = W.QWidget()
        self.setCentralWidget(center)
        outer = W.QVBoxLayout(center)
        from .discovery import Discovery
        from .workspace_ui import header

        header(self, outer)
        self.emergency_review = None
        self.emergency_pool = ThreadPoolExecutor(1)
        self.emergency_shortcut = G.QShortcut(G.QKeySequence("F12"), self)
        self.emergency_shortcut.setContext(C.Qt.ApplicationShortcut)
        self.emergency_shortcut.activated.connect(lambda: self.emergency_action(True))
        self.discovery = Discovery(self)
        self.tabs = W.QStackedWidget()
        outer.addWidget(self.tabs, 1)
        self.canvas = Canvas(self)
        self.tabs.addWidget(self.canvas)
        if existing is None:
            self.bridge = Bridge()
        else:
            self.bridge, existing.bridge = existing.bridge, None
            self.daq = existing
            self._session = existing.session
            existing.owner = self
            self.supervised.setChecked(existing.supervised.isChecked())
            existing.supervised.toggled.connect(self.supervised.setChecked)
            self.supervised.toggled.connect(existing.supervised.setChecked)
            self.note(ui_text("已接入现有 WaveDAQ 会话"))
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(150)
        from labflow.assisted import trusted

        try:
            self.pending_lan = trusted()
        except Exception as exc:
            self.pending_lan = {}
            self.note(str(exc))
        self.lan_timer = C.QTimer(self)
        self.lan_timer.timeout.connect(self.try_lan)
        self.lan_timer.start(15000)
        C.QTimer.singleShot(1200, self, self.try_lan)
        if path:
            self.canvas.new(str(path))
            self.canvas.filename = None
        self.canvas.view.setFocus()
        self.sync()
        for msg in self.space.errors[:4]:
            self.note(msg)

    @property
    def session(self):
        if self._session is None:
            self._session = RemoteSession(self.space.raw())
        return self._session

    @property
    def active(self):
        return bool(self._session and self.session.state["active"])

    def acquisition_status(self):
        if not self._session:
            return {"loaded": False}
        state = self.session.status()
        return {
            k: state[k] for k in ("connected", "active", "rows", "stage", "MBps", "error") if k in state
        }

    @property
    def busy(self):
        return self._busy or bool(self.daq and self.daq.busy)

    @busy.setter
    def busy(self, value):
        self._busy = value

    def plugins(self):
        dlg = W.QDialog(self)
        dlg.setWindowTitle(ui_text("插件管理 · 当前会话"))
        layout = W.QVBoxLayout(dlg)
        layout.addWidget(label(ui_text("仪器控制插件    /    关闭后保留接线")))
        from ..devices import plugins

        checks = {}
        items = W.QTreeWidget()
        items.setRootIsDecorated(False)
        items.setHeaderLabels([ui_text("型号"), "Drivers/", ui_text("状态"), ui_text("急停能力")])
        items.setColumnWidth(0, 245)
        items.setColumnWidth(1, 185)
        dlg.resize(730, 560)
        for key, m in sorted(self.space.models.items()):
            if not m.actions or not m.driver:
                continue
            status = ui_text("待核对")
            if self.space.path:
                try:
                    detail = plugins.describe(self.space.path, m)
                    if detail["trusted"]:
                        status = ui_text("已信任")
                except Exception as exc:
                    status = str(exc)
            stop_label = {
                "ramp_off": ui_text("受管高压关断"),
                "stop_capture": ui_text("停止采集"),
                "output_off": ui_text("关闭受管输出"),
                "cancel_task": ui_text("仅取消任务"),
                "none": ui_text("不支持急停"),
            }.get(m.emergency_stop, ui_text("未声明"))
            item = W.QTreeWidgetItem(items, [model_text(m, m.name), m.driver + ".py", status, stop_label])
            item.setToolTip(0, key + " · " + ", ".join(m.actions))
            item.setToolTip(2, status)
            item.setCheckState(0, C.Qt.Unchecked if key in self.disabled else C.Qt.Checked)
            checks[key] = item
        for error in self.space.errors:
            W.QTreeWidgetItem(items, [error])
        layout.addWidget(items)

        def dependencies():
            from .dependencies import Manager

            key = next((k for k, item in checks.items() if item is items.currentItem()), "")
            Manager(dlg, self, key).exec()

        layout.addWidget(action(ui_text("插件依赖"), dependencies))
        layout.addWidget(action(ui_text("重新扫描"), lambda: (dlg.reject(), self.reload_library(True))))
        layout.addWidget(
            action(ui_text("导入仪器 JSON"), lambda: (dlg.reject(), self.canvas.import_dialog()))
        )
        layout.addWidget(action(ui_text("应用"), dlg.accept, True))
        if dlg.exec():
            try:
                self.set_disabled({k for k, b in checks.items() if b.checkState(0) != C.Qt.Checked})
            except Exception as exc:
                self.note(exc)

    def set_disabled(self, disabled):
        self.canvas.check_edit()
        if any(link["instrument"] in disabled for link in self.service_state["links"].values()):
            raise RuntimeError(ui_text("请先在连接管理断开仪器"))
        if self.job or (self.daq and self.daq.job):
            raise RuntimeError(ui_text("请等待任务结束"))
        if "dt5740" in disabled and self._session and self.session.state["connected"]:
            raise RuntimeError(ui_text("请先断开采集卡"))
        if any(n.kind in disabled and n.id in self.canvas.bindings for n in self.canvas.graph.nodes):
            raise RuntimeError(ui_text("请先解除设备绑定"))
        if "dt5740" in disabled and self.daq:
            self.daq.hide()
        self.disabled = set(disabled)
        self.canvas.refresh()
        self.sync()
        self.note(
            ui_text("已启用 · ")
            + str(sum(bool(m.actions) and k not in disabled for k, m in self.canvas.models().items()))
        )

    def note(self, text):
        self.canvas.note(text)
        try:
            self.space.log(text)
        except OSError as exc:
            self.canvas.note(ui_text("日志写入失败 ") + str(exc))
        if self.daq:
            self.daq.log.appendPlainText(self.canvas.events[-1])
        self.sync()

    def unbind_daq(self):
        for n in self.canvas.graph.nodes:
            if self.canvas.adapter(n) == "dt5740":
                self.canvas.bindings.pop(n.id, None)
        self.canvas.selection()

    def wave(self):
        if "dt5740" in self.disabled:
            raise PermissionError(ui_text("插件未启用"))
        if self.daq is None:
            from .wavedaq import Workbench

            self.daq = Workbench(owner=self)
        return self.daq

    def open_panel(self, uid):
        g = self.canvas
        try:
            n = g.graph.node(uid)
            if n.kind in self.disabled:
                raise PermissionError(ui_text("插件未启用"))
            from .instrument_panel import InstrumentPanel

            if uid not in self.panels:
                self.panels[uid] = InstrumentPanel(self, n)
            panel = self.panels[uid]
            self.sync()
            present(panel)
        except Exception as exc:
            self.note(exc)

    def dispatch(self, msg):
        op = msg["action"]
        try:
            from ..devices.client import rpc
            from ..storage import asjson

            if "_agent_session" in msg:
                from labflow.agents import check_scope

                check_scope(self.space.journal.meta, msg["_agent_session"])
            tasks = self.canvas.tasks
            run = self.space.run
            analysis = tasks.analysis
            record = run or self.space.last
            if op == "detector_review":
                return self.canvas.tek.detector_review(msg)
            if op == "core_scope":
                self.poll_devices()
                return dict(
                    root=str(self.space.path),
                    revision=self.canvas.revision(),
                    nodes=[
                        dict(
                            kind=n.kind,
                            serial=self.canvas.bindings.get(n.id),
                            device=self.canvas.link_id(n),
                        )
                        for n in self.canvas.graph.nodes
                    ],
                )
            if op == "channel_map":
                from labflow.wiring import mapping

                return dict(
                    revision=self.canvas.revision(), **mapping(self.canvas.graph, **msg["filters"])
                )
            if op == "core_context":
                from labflow.briefing import brief
                from labflow.exchange import version
                from labflow.wiring import overview

                self.poll_devices()
                snapshot = self.canvas.snapshot()
                state = self.dispatch({"action": "task_state"})
                result = brief(snapshot, state)
                result.update(
                    desktop=True,
                    root=snapshot["workspace"]["root"],
                    active_run_id=run["id"] if run else None,
                    version=version(run) if run else None,
                    supervised=self.supervised.isChecked(),
                    emergency=self.service_state.get("emergency"),
                    authorization=tasks.public_permit(),
                    missing_parameters=snapshot["missing_parameters"],
                    detectors=snapshot["detectors"],
                    warnings=dict(list(snapshot["warnings"].items())[:20]),
                    warning_count=len(snapshot["warnings"]),
                    nodes=[
                        dict(
                            id=n.id,
                            kind=n.kind,
                            name=n.name,
                            values=n.values,
                            note=n.note,
                            **snapshot["bindings"][n.id],
                        )
                        for n in self.canvas.graph.nodes
                    ],
                    cables=[w for w in snapshot["layout"]["cables"] if not w.get("bundle")],
                    **overview(self.canvas.graph),
                    task=snapshot["tek_task"],
                )
                if self.space.journal.meta.get("reused_from"):
                    result["reused_from"] = self.space.journal.meta["reused_from"]
                result.pop("devices", None)
                result.pop("connections", None)
                review = state["wiring_review"]
                if review and review.get("operator_observation") and self.canvas.graph.bundles:
                    from collections import Counter

                    detail = review["operator_observation"]
                    review = dict(
                        review,
                        operator_observation=dict(
                            detail, cables=dict(Counter(detail["cables"].values()))
                        ),
                    )
                result["wiring_review"] = review
                return result
            if op == "run_permission":
                if msg["revoke"]:
                    tasks.revoke()
                    return dict(authorization=None)
                proposal = msg["proposal"]
                if (
                    not run
                    or set(proposal) != {"run_id", "revision", "limits"}
                    or proposal["run_id"] != run["id"]
                    or proposal["revision"] != self.canvas.revision()
                    or tasks.token
                    or self.busy
                    or self.service_error
                ):
                    raise PermissionError("Check run, revision and current authorization")
                tasks.authorize(proposal["limits"])
                return dict(authorization=tasks.public_permit())
            if op == "agent_handoff":
                from labflow.exchange import handoff

                self.poll_devices()
                result = handoff(self.canvas.snapshot(), self.dispatch({"action": "task_state"}))
                if self.space.journal.meta.get("reused_from"):
                    result["experiment"]["reference"] = self.space.journal.reference()
                return result
            if op == "record_checkpoint":
                from labflow.exchange import checkpoint

                if self.busy or not self.supervised.isChecked():
                    raise PermissionError(ui_text("需桌面监督且无确认进行中"))
                result = checkpoint(
                    self.space, msg["run_id"], msg["version"], msg["summary"], msg["pending"]
                )
                self.note(ui_text("Agent · 已更新交接记录"))
                return result
            if op in ("analysis_start", "analysis_status", "analysis_cancel"):
                if not record or msg["run_id"] != record["id"]:
                    raise ValueError(ui_text("请核对当前实验和运行编号"))
                if op == "analysis_status":
                    return analysis.status(record, msg["job_id"])
                if not run or not self.supervised.isChecked():
                    raise PermissionError(ui_text("需要当前记录与桌面监督"))
                if op == "analysis_cancel":
                    if not analysis.busy or msg["job_id"] != analysis.state["job_id"]:
                        raise ValueError(ui_text("没有匹配的进行中分析"))
                    return analysis.cancel()
                if self.busy:
                    raise ValueError(ui_text("请先完成桌面确认"))
                result = analysis.start(self.space, msg["kind"], msg["params"], msg.get("request_id"))
                if not result.get("reused"):
                    self.note(ui_text("开始离线分析 · ") + msg["kind"])
                return result
            if op == "display_analysis":
                if not self.daq:
                    return dict(available=False, reason=ui_text("WaveDAQ 面板未打开"))
                return self.daq.display_snapshot(msg["points"])
            if op == "run_files":
                if not record or record["id"] != msg["run_id"]:
                    raise ValueError(ui_text("请核对当前运行编号"))
                if run:
                    self.poll_raw(True)
                return self.space.raw_tracker.page(record, msg["offset"], msg["limit"])
            if op in ("recovery_review", "continue_record"):
                from labflow.recovery import review

                proposal = review(self.space, self.canvas.snapshot(), msg["previous"])
                if op == "recovery_review":
                    return proposal
                if not self.supervised.isChecked() or self.busy:
                    raise PermissionError(ui_text("请启用监督并等待当前操作完成"))
                if any(proposal[k] != msg[k] for k in ("record_sha256", "experiment_id", "revision")):
                    raise ValueError(ui_text("实验、画布或旧记录已改变"))
                return tasks.continue_record(proposal)
            if op == "run_history":
                if not self.space.journal.meta or self.space.journal.meta["id"] != msg["experiment_id"]:
                    raise ValueError(ui_text("请先核实当前实验编号"))
                return self.space.journal.history(run, msg["limit"], msg.get("before"))
            if op == "wiring_review":
                if not run or run["id"] != msg["run_id"] or msg["revision"] != self.canvas.revision():
                    raise ValueError(ui_text("请重新核对实验和画布"))
                if not self.supervised.isChecked() or self.busy:
                    raise PermissionError(ui_text("请开启桌面监督并等待当前确认结束"))
                return tasks.review_wiring()
            if op == "brief":
                from labflow.briefing import brief

                self.poll_devices()
                state = self.dispatch({"action": "task_state"})
                return brief(self.canvas.snapshot(), state)
            if op == "task_state":
                from labflow.acceptance import evaluate
                from labflow.evidence import history
                from labflow.exchange import recorded

                from .wiring_review import review_status

                return dict(
                    experiment=self.space.journal.snapshot(True),
                    run=run,
                    planning=recorded(record),
                    emergency=self.service_state.get("emergency"),
                    authorization=tasks.public_permit(),
                    acceptance=evaluate(record),
                    wiring_review=review_status(tasks),
                    raw_inventory=self.space.raw_tracker.progress,
                    analyses=history(record, analysis.state.get("job_id") if analysis.busy else None)[
                        :50
                    ],
                    analysis=analysis.snapshot()
                    if record and analysis.state.get("run_id") == record["id"]
                    else None,
                    service_error=self.service_error,
                    unconfirmed=self.service_state.get("unconfirmed", []),
                )
            if op in ("task_control", "task_step", "task_memory", "screenshot"):
                if not self.supervised.isChecked() or self.busy:
                    raise PermissionError(ui_text("需桌面监督且无确认进行中"))
                if op == "screenshot":
                    key = msg["device"]
                    link = self.service_state["links"][key]
                    if link["driver"] != "scope" or not any(
                        self.canvas.link_id(n) == key for n in self.canvas.graph.nodes
                    ):
                        raise ValueError(ui_text("请绑定支持的示波器"))
                    folder = (Path(run["directory"]) if run else tasks.prepare().folder) / "Figures"

                    def approve_screen(plan):
                        self.canvas.approve(
                            ui_text("保存仪器截图"),
                            ui_text("示波器当前存储目录将新增一个 PNG 文件，保留原文件。\n")
                            + asjson(plan),
                        )
                        return True

                    return rpc(
                        "screenshot",
                        key=key,
                        lease=link["lease"],
                        folder=str(folder),
                        timeout=100,
                        confirm=approve_screen,
                    )
                if op == "task_memory":
                    if msg["experiment_id"] != self.space.journal.meta.get("id"):
                        raise ValueError(ui_text("实验已变化"))
                    self.canvas.approve(ui_text("记录实验事实"), msg["text"])
                    self.space.journal.append("MEMORY.md", msg["text"])
                    return dict(saved=True)
                if not run or run["id"] != msg["run_id"]:
                    raise ValueError(ui_text("记录已失效"))
                if op == "task_control":
                    return tasks.control(msg["control"])
                if run["state"] != "running":
                    raise ValueError(ui_text("任务暂停或停止中"))
                result = self.space.update(
                    run["id"], msg["message"], step=msg["step"], step_status=msg["status"]
                )
                self.note("Agent · " + msg["message"])
                return result
            if (
                run
                and run["state"] != "running"
                and (
                    op in ("start", "configure", "software_action", "connect")
                    or (op in ("instrument", "device_command") and msg.get("operation") != "stop")
                )
            ):
                raise PermissionError(ui_text("计划已暂停或正在停止"))
            if op == "software_progress":
                return self.software_result
            if op == "software_action":
                from labflow import software

                from ..storage import asjson
                from .software import approve

                if self.busy or self.active or self.job or not self.supervised.isChecked():
                    raise PermissionError(ui_text("请启用监督模式并等待当前任务完成"))
                n = self.canvas.graph.node(msg["node"])
                if self.canvas.graph.catalog[n.kind].adapter != "mcp":
                    raise ValueError(ui_text("需要 MCP 软件节点"))
                value = software.endpoint(n.kind)
                software.parse(value)
                name, args = msg["tool"], msg["params"]
                self.busy = True
                try:
                    if not approve(
                        self, n.name + " · " + value + "\n" + (name or "tools/list") + "\n" + asjson(args)
                    ):
                        raise PermissionError(ui_text("未授权 MCP 请求"))
                finally:
                    self.busy = False

                def completed(result):
                    self.software_result = dict(node=n.id, state="completed", result=result)
                    self.canvas.operation(n.id, (name or "tools/list") + " ✓")
                    self.note(n.name + ui_text(" · MCP 请求结束"))

                def failed(exc):
                    self.software_result = dict(node=n.id, state="failed", error=str(exc))
                    self.canvas.operation(n.id, (name or "tools/list") + " ⚠")
                    self.note(n.name + ui_text(" · MCP 调用失败"))

                if not self.submit(lambda: software.run(value, name, args), completed, failed):
                    raise ValueError(ui_text("后台忙"))
                self.software_result = dict(state="pending", node=n.id)
                self.canvas.operation(n.id, (name or "tools/list") + " …")
                self.note(n.name + " · " + (name or "tools/list"))
                return self.software_result
            if op == "live_devices":
                return dict(status=self.discovery.status(), candidates=self.discovery.rows)
            if op == "connection_progress":
                return self.connection_result
            if op in ("prepare_connection", "propose_import"):
                if self.job or W.QApplication.activeModalWidget():
                    raise ValueError(ui_text("有任务正在执行或等待确认"))
                self.canvas.check_edit()
                if not self.supervised.isChecked() or not self.space.path:
                    raise PermissionError(ui_text("请先选择根目录并启用监督模式"))
                self.manage_devices()
                if op == "prepare_connection":
                    return self.device_manager.prepare(msg)
                return self.device_manager.install(msg["document"], msg["kind"], True)
            if op == "device_link":
                self.canvas.check_edit()
                if not self.supervised.isChecked():
                    raise PermissionError(ui_text("请启用监督模式"))
                plan = api.connection_plan(msg["key"]) if msg["connect"] else None
                if plan and plan["profile"]["instrument"] in self.disabled:
                    raise PermissionError(ui_text("插件未启用"))
                profile = plan["profile"] if plan else api.status()["links"].get(msg["key"], msg["key"])
                self.canvas.approve(
                    ui_text("设备连接确认"),
                    (ui_text("连接并核对身份") if msg["connect"] else ui_text("断开"))
                    + " · "
                    + str(profile),
                )
                return api.link(msg["key"], msg["connect"], plan)
            if op == "device_command":
                self.poll_devices()
                g = self.canvas
                node = next(
                    (n for n in g.graph.nodes if g.link_id(n) == msg["key"] and n.id in g.bindings), None
                )
                if node is None:
                    raise PermissionError(ui_text("请先在画布绑定此设备"))
                return g.remote(
                    dict(
                        action="instrument",
                        node=node.id,
                        revision=g.revision(),
                        operation=msg["operation"],
                        params=msg["params"],
                    )
                )
            if op in ("create_run", "update_progress", "publish_result", "finish_run"):
                return self.run_command(msg)
            if op == "output_directory":
                return {"directory": self.space.run["directory"] if self.space.run else None}
            if op == "monitor":
                return dict(status=self.link.text(), events=self.canvas.events[-10:])
            if op == "show_connections":
                C.QTimer.singleShot(0, self.manage_devices)
                return {"displayed": True}
            if op == "show_canvas":
                present(self)
                return {"displayed": True}
            if op == "show_wave":
                present(self.wave())
                return {"displayed": True}
            if op == "notice":
                text = msg["text"]
                if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                    raise ValueError("invalid notice")
                self.note("AI · " + " ".join(text.splitlines()))
                return {"displayed": True}
            if op == "cancel_tek":
                return self.canvas.tek.cancel_tek()
            if op in ("experiment", "edit_experiment", "focus", "instrument", "tek_status"):
                return self.canvas.remote(msg)
            if op == "status":
                return self.session.status()
            from .acquisition import dispatch

            return dispatch(self, self, msg)
        except Exception as exc:
            self.note(ui_text("AI · 请求未执行 · ") + str(exc)[:180])
            raise

    def stop_capture(self):
        from .acquisition import dispatch

        try:
            dispatch(self, self, {"action": "stop"}, remote=False)
        except Exception as exc:
            self.note(str(exc))

    def submit(self, fn, done, failed):
        if self.busy or self.job or (self.daq and self.daq.job):
            return False
        self.job = self.pool.submit(fn)
        self.done, self.failed = done, failed
        return True

    def sync(self):
        running = self._session and self.session.state["active"]
        self.stop.setVisible(bool(running))
        state = self.session.state if self._session else {}
        status = ui_text("已连接" if state.get("connected") else "就绪")
        if running:
            status = (
                ui_text("服务通信异常，采集状态未知，请现场核实")
                if state.get("stage") == "unknown"
                else ui_text("{}   ·   {} 行    {} MB/s").format(
                    state["stage"], f"{state['rows']:,}", f"{state.get('MBps', 0):.2f}"
                )
            )
        if self.canvas.task:
            status = ui_text("执行中 · ") + self.canvas.tek_status["operation"]
        svc = self.service_state
        detail = (
            ui_text("服务在线 · {} 台").format(len(svc["links"]))
            if svc.get("running")
            else ui_text("服务待启动")
        )
        if self.service_error:
            self.link.setText(ui_text("设备待核对 · ") + self.service_error[:55])
        else:
            self.link.setText("MCP    " + detail + "      " + status)
        self.link.setToolTip(self.service_error or "")
        self.project_status()
        if svc.get("emergency", {}).get("latched"):
            self.link.setText(self.emergency_summary(svc))
        self.canvas.tasks.sync()
        for key, p in list(self.panels.items()):
            if not p.sync():
                p.close()
                p.deleteLater()
                del self.panels[key]

    def manage_devices(self):
        if not self.space.path:
            self.choose_root()
        if not self.space.path:
            return
        from .manager import DeviceManager

        if self.device_manager is None:
            self.device_manager = DeviceManager(self)
        self.device_manager.refresh()
        present(self.device_manager)

    def try_lan(self):
        from labflow.assisted import digest, trusted

        if (
            self.service_error
            or not self.pending_lan
            or self.job
            or self.busy
            or self.space.run
            or self.active
            or self.canvas.task
            or W.QApplication.activeModalWidget()
        ):
            return
        key = next(iter(self.pending_lan))
        token = self.pending_lan.pop(key)
        try:
            plan = api.connection_plan(key)
            if (
                plan["profile"]["instrument"] in self.disabled
                or plan["model"].get("interface") == "n1081b"
                or token != digest(plan)
                or token != trusted().get(key)
                or plan["profile"]["connection"]["type"] not in ("visa_tcpip", "tcp_socket")
            ):
                raise ValueError(ui_text("授权或定义已变化，请重新核对"))

            def failed(exc):
                if "身份核对失败" not in str(exc):
                    self.pending_lan[key] = token
                self.note(key + ui_text(" · 自动连接失败 · ") + str(exc)[:140])

            if not self.submit(lambda: api.link(key, True, plan), lambda _: self.poll_devices(), failed):
                self.pending_lan[key] = token
        except Exception as exc:
            self.note(key + " · " + str(exc))

    @staticmethod
    def emergency_summary(svc):
        parts = [ui_text("急停已锁存，请核对关断状态")]
        if svc["emergency"].get("error"):
            parts.append(ui_text("锁存写盘失败"))
        if svc.get("caen", {}).get("connected"):
            parts.append("DAQ " + str(svc["caen"].get("stage", "?")))
        for key, v in svc["emergency"]["devices"].items():
            status = "?" if v["state"] == "unknown" else ("…" if v["pending"] else v["phase"])
            if status:
                parts.append(key + " " + status)
        return " · ".join(parts)

    def emergency_action(self, force=False):
        from ..devices.client import rpc

        try:
            if not force and self.service_state.get("emergency", {}).get("latched"):
                if not self.emergency_review:
                    self.emergency_review = self.emergency_pool.submit(rpc, "local_review", timeout=95)
                return
            self.link.setText(ui_text("急停请求中，核实现场输出"))
            api.emergency_stop()
            self.canvas.tasks.revoke()
            self.canvas.tek.cancel_tek()
            self.poll_devices()
        except Exception as exc:
            self.note(str(exc))
            self.link.setText(ui_text("急停未确认，请现场关断"))
            W.QMessageBox.critical(
                self, ui_text("急停"), ui_text("急停未确认，请现场关断") + "\n" + str(exc)
            )

    def poll_devices(self):
        if self.emergency_review and self.emergency_review.done():
            done, self.emergency_review = self.emergency_review, None
            try:
                done.result()
            except Exception as exc:
                self.note(str(exc))
                self.link.setText(str(exc))
                W.QMessageBox.warning(self, ui_text("解除急停"), str(exc))

        try:
            current = api.status()
        except Exception as exc:
            self.service_error = str(exc)
            if self.canvas.tasks.token:
                self.canvas.tasks.revoke()
            self.link.setText(ui_text("服务通信异常 · ") + str(exc))
            self.canvas.sync()
            return
        old = self.service_state
        previous_error = self.service_error
        self.service_state = current
        locked = current.get("emergency", {}).get("latched")
        self.emergency.setText(ui_text("解除急停") if locked else ui_text("急停"))
        self.emergency.setToolTip(
            self.emergency_summary(current)
            if locked
            else ui_text("停止受管输出与采集，锁存至人工解除") + " · F12"
        )
        if locked and self.canvas.tasks.token:
            self.canvas.tasks.revoke()
        self.canvas.tasks.heartbeat()
        self.service_error = current.get("guard_error")
        if current.get("unconfirmed"):
            self.service_error = ui_text("操作结果未知，请在任务菜单核对设备状态")
            if current["unconfirmed"] != old.get("unconfirmed"):
                self.note(self.service_error)
        if self.canvas.tasks.token and (
            self.service_error or current.get("instance") != old.get("instance")
        ):
            self.canvas.tasks.revoke()
        if old.get("instance") and current.get("instance") != old["instance"]:
            self.note(ui_text("设备服务已切换或断开，原授权失效，请核实现场"))
        for k in current["links"]:
            self.pending_lan.pop(k, None)
        for k, previous in old["links"].items():
            if current["links"].get(k, {}).get("lease") != previous["lease"]:
                for node in self.canvas.graph.nodes:
                    if (
                        node.kind == previous["instrument"]
                        and self.canvas.bindings.get(node.id) == previous["serial"]
                    ):
                        self.canvas.bindings.pop(node.id, None)
                        self.note(ui_text("连接已变化，请重新绑定 ") + node.name)
        if old.get("caen", {}).get("connected") and not current["caen"]["connected"]:
            self.unbind_daq()
        if current["caen"]["connected"] and not self._session:
            self.session.status()
        if old != current or previous_error != self.service_error:
            for event in current.get("events", []):
                if event not in old.get("events", []):
                    self.note(event["message"])
            if self.device_manager and self.device_manager.isVisible():
                self.device_manager.render_state()
            self.canvas.sync()
            self.canvas.selection()

    def poll_raw(self, force=False):
        svc = self.service_state
        idle = not (
            self.service_error
            or self.active
            or self.job
            or self.canvas.task
            or self.busy
            or svc.get("busy")
            or svc.get("task")
            or svc.get("caen", {}).get("active")
            or (self.daq and self.daq.job)
        )
        self.space.raw_tracker.poll(self.space.run, idle, force)

    def tick(self):
        self.poll_devices()
        self.canvas.update_feedback()
        self.canvas.sync_readings()
        self.poll_raw()
        try:
            message = self.canvas.tasks.analysis.collect(self.space)
            if message:
                self.note(message)
        except Exception as exc:
            self.note(ui_text("分析归档失败 · ") + str(exc)[:200])
        self.bridge.poll(self.dispatch)
        if self.job and self.job.done():
            job, self.job = self.job, None
            try:
                self.done(job.result())
            except Exception as exc:
                self.failed(exc)
        self.sync()

    def closeEvent(self, e):
        if any(
            (v.get("output") or {}).get("phase") in ("stable", "settling", "stopping")
            for v in self.service_state["links"].values()
        ):
            self.note(ui_text("请先关断持续输出并核对回读"))
            return e.ignore()
        if self.space.run:
            self.note(ui_text("请先结束本次记录"))
            return e.ignore()
        if self.busy or self.job or self.active or (self.daq and self.daq.job):
            self.note(ui_text("请先停止并等待任务结束"))
            return e.ignore()
        if not self.canvas.discard():
            return e.ignore()
        from . import local_state

        local_state.remember_view(self.canvas)
        local_state.retire(self.canvas)
        if self.device_manager:
            self.device_manager.close()
        self.canvas.tasks.revoke()
        self.space.raw_tracker.close()
        self.canvas.tasks.analysis.pool.shutdown(wait=False, cancel_futures=True)
        self.emergency_pool.shutdown(wait=False, cancel_futures=True)
        self.canvas.tasks.pool.shutdown(wait=False, cancel_futures=True)
        self.discovery.close()
        self.timer.stop()
        self.bridge.close()
        self.pool.shutdown()
        if self.daq:
            self.daq.timer.stop()
            self.daq.pool.shutdown()
            self.daq.close()
        for p in self.panels.values():
            p.close()
        e.accept()


def Window(path=None):
    if path and not str(path).lower().endswith(".json"):
        from .wavedaq import Workbench

        return Workbench(path, studio=True)
    return Desktop(path)


def activate(action):
    try:
        request(action, ipc_timeout=4)
    except (OSError, RuntimeError) as error:
        raise SystemExit(
            ui_text("已有工作台占用会话。请先保存旧画布并退出旧版，再启动新版。({})").format(error)
        ) from None


def launch(path=None, mode="gui"):
    import os

    os.environ["LABFLOW_DESKTOP_OUTPUT"] = "1"
    app = W.QApplication([])
    install_qt(app)
    if mode in ("gui", "connections") and (not path or str(path).lower().endswith(".json")):
        try:
            w = Desktop(path)
        except BlockingIOError:
            activate("show_canvas")
            if mode == "connections":
                activate("show_connections")
            if path:
                print(ui_text("画布已运行。为保护当前编辑，请在画布内打开文件。"))
            return 0
    else:
        from .wavedaq import Workbench

        try:
            w = Workbench(path, studio=mode != "wavedaq", offline=mode != "wavedaq")
        except BlockingIOError:
            activate("show_wave")
            return 0
    w.show()
    if mode == "connections":
        C.QTimer.singleShot(0, w.manage_devices)
    elif isinstance(w, Desktop) and not w.space.path and app.platformName() != "offscreen":
        C.QTimer.singleShot(0, w.choose_root)
    return app.exec()
