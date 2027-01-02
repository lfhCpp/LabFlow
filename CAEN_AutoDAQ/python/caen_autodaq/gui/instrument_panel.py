"""One declarative editor for all instruments. Drivers alone supply live controls."""

from labflow import detectors
from labflow.topology import LIBRARY, MONITORS
from PySide6 import QtWidgets as W

from ..storage import asjson
from .common import action, label
from .i18n import language, model_text, node_name, status_text, ui_text, verification_text
from .workspace_ui import DIALOG_STYLE


class InstrumentPanel(W.QWidget):
    def __init__(self, desktop, node):
        super().__init__()
        self.desktop = desktop
        self.uid = node.id
        self.setStyleSheet(DIALOG_STYLE)
        self.resize(510, 620)
        g = desktop.canvas
        self.kind = node.kind
        self.model = m = g.graph.catalog[node.kind]
        self.adapter = g.adapter(node)
        self.ops = g.actions(node)
        outer = W.QVBoxLayout(self)
        self.title = label("", True)
        self.state = label()
        outer.addWidget(self.title)
        outer.addWidget(self.state)
        self.tabs = W.QTabWidget()
        outer.addWidget(self.tabs)
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        content = W.QWidget()
        scroll.setWidget(content)
        form = W.QFormLayout(content)
        form.setVerticalSpacing(13)
        self.tabs.addTab(scroll, ui_text("参数与备注"))
        self.fields = {}
        self.detector = self.kind in detectors.KINDS
        if not self.detector:
            form.addRow(label(model_text(m, m.name) + "  ·  v" + str(m.revision)))
        if m.note:
            form.addRow(label(model_text(m, m.note)))
        if self.detector:
            self.resize(530, min(755, self.screen().availableGeometry().height() - 60))
            self.tabs.setTabText(0, ui_text("实例与偏压"))
            form.setVerticalSpacing(7)
            controls = W.QHBoxLayout()
            controls.addWidget(action(ui_text("载入实例"), self.load_instance))
            controls.addWidget(action(ui_text("保存实例"), self.save_instance))
            form.addRow(controls)
            self.instance_name = W.QLineEdit()
            self.instance_name.setMaxLength(64)
            form.addRow(ui_text("实例名称"), self.instance_name)
            work = W.QWidget()
            conditions = W.QFormLayout(work)
            extra = W.QScrollArea()
            extra.setWidgetResizable(True)
            extra.setWidget(work)
            self.tabs.addTab(extra, ui_text("工作条件与信号"))
        for f in m.parameters:
            if f.type in ("boolean", "choice"):
                w = W.QComboBox()
                w.addItem(ui_text("未填写"), None)
                for v in [True, False] if f.type == "boolean" else f.choices:
                    w.addItem(
                        (ui_text("是") if v else ui_text("否"))
                        if isinstance(v, bool)
                        else model_text(m, v),
                        v,
                    )
            else:
                w = W.QLineEdit()
                w.setPlaceholderText(
                    {
                        "integer": ui_text("填写整数"),
                        "number": ui_text("填写数值"),
                        "text": ui_text("未填写"),
                    }[f.type]
                )
            target = form
            if self.detector:
                if f.key == "subtype":
                    terms = [ui_text(t) for t in m.search_terms]
                    w.setPlaceholderText(" / ".join(terms))
                    w.setCompleter(W.QCompleter(terms, w))
                if f.key == "polarity":
                    form.addRow(label(ui_text("偏压与保护"), True))
                if f.key not in (*detectors.SAFETY, "working_v", "subtype", "model", "serial"):
                    target = conditions
            target.addRow(label(model_text(m, f.label) + (" *" if f.required else "") + "  " + f.unit), w)
            self.fields[f.key] = w
        self.memo = W.QPlainTextEdit()
        self.memo.setMaximumHeight(94)
        (conditions if self.detector else form).addRow(ui_text("备注"), self.memo)
        self.save = action(ui_text("保存到当前画布"), self.apply, True)
        self.feedback = label(
            ui_text(
                "未填安全限制时禁止自动加压。载入后请核对实物并保存到画布。"
                if self.detector
                else "参数仅用于实验记录，留空表示未知。"
            )
        )
        if self.detector:
            self.feedback.setWordWrap(True)
            outer.addWidget(self.feedback)
            outer.addWidget(self.save)
        else:
            form.addRow(self.save)
            form.addRow(self.feedback)
        self.info = W.QPlainTextEdit()
        self.info.setReadOnly(True)
        self.tabs.addTab(self.info, ui_text("接口与接线"))
        if m.adapter == "mcp" or node.kind in ("app_wavedaq", "app_studio"):
            from .software import SoftwarePanel

            self.software_panel = SoftwarePanel(self)
            self.tabs.insertTab(0, self.software_panel, ui_text("软件 / MCP"))
            self.tabs.setCurrentIndex(0)
        self.commands = {}
        self.buttons = {}
        if self.ops:
            tab = W.QWidget()
            actions = W.QFormLayout(tab)
            scroll = W.QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(tab)
            self.tabs.insertTab(0, scroll, ui_text("控制"))
            self.tabs.setCurrentIndex(0)
            if self.adapter == "dt5740":
                from . import present

                self.add(actions, "seconds", ui_text("采集时长  s"), 1, 86400, 30)
                self.add(actions, "target_events", ui_text("目标事件"), 0, 10**9, 0)
                self.add(actions, "idle_timeout_s", ui_text("空闲超时  s"), 0, 86400, 0)
                for key in ("target_events", "idle_timeout_s"):
                    self.commands[key].setSpecialValueText(ui_text("不限"))
                self.button(actions, "start", ui_text("开始存盘"))
                self.button(actions, "stop", ui_text("停止采集"))
                self.go = action(ui_text("打开 WaveDAQ"), lambda: present(desktop.wave()))
                actions.addRow(self.go)
            self.custom = {}
            if m.operations:
                selector = W.QComboBox()
                pages = W.QStackedWidget()
                actions.addRow(selector)
                actions.addRow(pages)
                selector.currentIndexChanged.connect(pages.setCurrentIndex)
                for key, spec in m.operations.items():
                    page = W.QWidget()
                    fields_form = W.QFormLayout(page)
                    fields_form.setContentsMargins(0, 0, 0, 0)
                    pages.addWidget(page)
                    title = spec.label
                    if " / " in title and m.operations == getattr(LIBRARY.get(m.id), "operations", None):
                        title = title.split(" / ", 1)[int(language() == "en")]
                    selector.addItem(title, key)
                    fields = self.custom[key] = {}
                    for arg in spec.parameters:
                        if arg.type in ("boolean", "choice"):
                            w = W.QComboBox()
                            w.addItems(
                                [""] + (["true", "false"] if arg.type == "boolean" else arg.choices)
                            )
                        else:
                            w = W.QLineEdit()
                            w.setPlaceholderText(
                                f"{arg.minimum:g} … {arg.maximum:g}"
                                if arg.minimum is not None and arg.maximum is not None
                                else arg.type
                            )
                        fields[arg.key] = w
                        fields_form.addRow(arg.label + (" *" if arg.required else "") + " " + arg.unit, w)
                    self.button(fields_form, key, title)
            if self.adapter == "scpi":
                for key in self.model.queries:
                    self.button(actions, key, key + "   ·   " + self.model.queries[key])
            if self.adapter == "n14xx":
                self.level = label(verification_text(m.verification))
                actions.addRow(self.level)
            if "identify" in self.ops:
                self.button(actions, "identify", ui_text("查询身份"))
            if (
                "monitor" not in self.ops
                and "identify" in self.ops
                and self.adapter != "scpi"
                and not (m.monitor and m.monitor.source == "unsupported")
            ):
                self.refresh_status = action(ui_text("读取状态"), self.read_status)
                actions.addRow(self.refresh_status)
            if "monitor" in self.ops:
                self.button(actions, "monitor", ui_text("读取状态"))
            if "capture" in self.ops or "burst" in self.ops:
                scope = self.adapter == "scope"
                self.add(actions, "channel", ui_text("通道"), 1, 4 if scope else 2, 1)
                if scope:
                    self.add(actions, "points", ui_text("采样点数"), 32, 1000000, 10000)
                    self.add(actions, "shots", ui_text("波形数"), 1, 100000, 1)
                    self.go = self.button(actions, "capture", ui_text("采集波形"))
                else:
                    shape = W.QComboBox()
                    shape.addItems(["SIN", "SQU", "RAMP"])
                    actions.addRow(ui_text("波形"), shape)
                    self.commands["shape"] = shape
                    self.add(actions, "hz", ui_text("频率 Hz"), 1.0, 1e6, 1000)
                    self.add(actions, "vpp", ui_text("幅度 Vpp"), 0.02, 1.0, 0.1)
                    self.add(actions, "seconds", ui_text("时长 s"), 0.05, 10.0, 1.0)
                    self.go = self.button(actions, "burst", ui_text("限时输出"))
            if "capture_frame" in self.ops:
                self.inputs = W.QLineEdit("1")
                actions.addRow(ui_text("同步通道（逗号分隔）"), self.inputs)
                self.fresh = W.QCheckBox(ui_text("重新触发一帧"))
                self.fresh.setChecked(True)
                actions.addRow(self.fresh)
                self.button(actions, "capture_frame", ui_text("读取多通道波形"))
            if "upload_waveform" in self.ops:
                self.button(actions, "upload_waveform", ui_text("上传任意波形…"))
            if "capture_events" in self.ops:
                self.add(actions, "events", ui_text("目标触发数"), 1, 1000000, 100)
                self.add(actions, "timeout_s", ui_text("采集时限（秒）"), 1, 3600, 30)
                self.sw = W.QCheckBox(ui_text("逐事件软件触发"))
                actions.addRow(self.sw)
                self.button(actions, "capture_events", ui_text("采集 Scope 波形"))
            self.release = action(ui_text("提前结束输出"), self.release_output)
            actions.insertRow(0, self.release)
            self.release.hide()
            self.abort = action(ui_text("请求取消"), g.tek.cancel_tek)
            if m.operations or self.adapter in (
                "plugin",
                "scope",
                "generator",
                "visa_scope",
                "visa_awg",
                "caen_dig2",
            ):
                actions.addRow(self.abort)
            else:
                self.abort.hide()
            if self.adapter in ("n14xx", "mhv4"):
                raw = self.adapter == "mhv4"
                labels = (
                    ["CH", "RU · raw", "RI · raw", "RP · raw"]
                    if raw
                    else ["CH", "VMON (V)", "IMON (µA)", "POL", "STAT"]
                )
                self.columns = (
                    ("channel", "voltage_raw", "current_raw", "polarity_raw")
                    if raw
                    else ("channel", "VMON_V", "IMON_uA", "polarity", "status")
                )
                self.readings = table = W.QTableWidget(4, len(labels))
                table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
                table.verticalHeader().hide()
                table.setHorizontalHeaderLabels(labels)
                table.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
                table.setFixedHeight(165)
                table.setAlternatingRowColors(True)
                actions.addRow(table)
                self.displayed = None
            if self.adapter == "n14xx":
                self.verify = action(ui_text("记录实机验收"), self.accept_readback)
                self.verify.setToolTip(ui_text("请在五分钟内核对本次读数，超时后重新读取。"))
                actions.addRow(self.verify)
            self.details = W.QPlainTextEdit()
            self.details.setReadOnly(True)
            actions.addRow(self.details)
        self.loaded = None
        self.last = None
        self.sync()

    def add(self, form, key, title, lo, hi, value):
        w = W.QSpinBox() if isinstance(lo, int) else W.QDoubleSpinBox()
        if isinstance(w, W.QDoubleSpinBox):
            w.setDecimals(5)
        w.setRange(lo, hi)
        w.setValue(value)
        self.commands[key] = w
        form.addRow(title, w)

    def button(self, form, op, text):
        b = action(text, lambda: self.run(op), op != "identify")
        self.buttons[op] = b
        form.addRow(b)
        return b

    def run(self, op):
        g = self.desktop.canvas
        try:
            args = (
                {}
                if op == "identify"
                else {k: w.currentText() if k == "shape" else w.value() for k, w in self.commands.items()}
            )
            if self.adapter == "dt5740" and op in ("start", "stop"):
                from .acquisition import dispatch

                state = self.desktop.session.status()
                if not state["connected"] or str(state["board"]["serial"]) != g.bindings.get(self.uid):
                    raise PermissionError(ui_text("设备绑定失效"))
                plan = {k: v or None for k, v in args.items()} if op == "start" else {}
                dispatch(self.desktop, self.desktop, dict(action=op, **plan), remote=False)
                return
            if op in self.model.operations:
                args = {}
                for arg in self.model.operations[op].parameters:
                    field = self.custom[op][arg.key]
                    val = field.currentText() if isinstance(field, W.QComboBox) else field.text().strip()
                    if val:
                        args[arg.key] = {
                            "boolean": lambda v: v == "true",
                            "number": float,
                            "integer": int,
                        }.get(arg.type, str)(val)
                self.model.operations[op].check(args)
            elif op == "capture_frame":
                args = dict(
                    channels=[int(s) for s in self.inputs.text().split(",")], fresh=self.fresh.isChecked()
                )
            elif op == "capture_events":
                args["software_trigger"] = self.sw.isChecked()
            elif op == "upload_waveform":
                args = self.upload_options()
                if args is None:
                    return
            if self.adapter in ("scpi", *MONITORS) and op not in self.model.operations:
                from ..devices.api import call

                key = g.link_id(g.graph.node(self.uid))
                if not key:
                    raise ValueError(ui_text("请先连接设备"))
                if not self.desktop.submit(
                    lambda: call(key, op),
                    lambda r: self.desktop.note(key + " · " + op + ui_text(" 已读取")),
                    self.desktop.note,
                ):
                    raise RuntimeError(ui_text("请等待当前任务完成"))
                return
            g.tek.tek_request(g.graph.node(self.uid), op, args, g.bindings[self.uid], ui_text("手动"))
        except Exception as exc:
            self.desktop.note(exc)

    def read_status(self):
        from ..devices.client import rpc

        g = self.desktop.canvas
        key = g.link_id(g.graph.node(self.uid))
        link = self.desktop.service_state["links"].get(key)
        if not link or link["state"] != "ready":
            return
        self.desktop.submit(
            lambda: rpc("readback", key=key, lease=link["lease"], timeout=50),
            lambda _: self.desktop.note(key + " · " + ui_text("已读取状态")),
            self.desktop.note,
        )

    def upload_options(self):
        path, _ = W.QFileDialog.getOpenFileName(
            self, ui_text("选择波形"), str(self.desktop.space.path), "CSV / HDF5 (*.csv *.h5 *.hdf5)"
        )
        if not path:
            return None
        dialog = W.QDialog(self)
        dialog.setWindowTitle(ui_text("上传任意波形…"))
        form = W.QFormLayout(dialog)
        trace = W.QLineEdit("volts")
        form.addRow(ui_text("列名或波形名"), trace)
        fields = {}
        for key, title, lo, hi in (
            ("channel", ui_text("通道"), 1, 2),
            ("row", ui_text("记录行（从 0 开始）"), 0, 2147483647),
            ("start", ui_text("起点"), 0, 2147483647),
            ("points", ui_text("采样点数"), 0, 1000000),
        ):
            w = W.QSpinBox()
            w.setRange(lo, hi)
            if key == "points":
                w.setSpecialValueText(ui_text("至末尾"))
            form.addRow(title, w)
            fields[key] = w
        rate = W.QLineEdit()
        rate.setPlaceholderText(ui_text("已有时基可留空"))
        form.addRow(ui_text("采样率 Hz"), rate)
        scaling = W.QComboBox()
        for key, title in (
            ("normalized", ui_text("已归一化 ±1")),
            ("peak", ui_text("按绝对峰值缩放")),
            ("span", ui_text("最小到最大映射至 ±1")),
        ):
            scaling.addItem(title, key)
        form.addRow(ui_text("幅度处理"), scaling)
        form.addRow(label(ui_text("会覆盖编辑内存。请关闭所有输出。本操作不启动输出。")))
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if not dialog.exec():
            return None
        params = {k: w.value() for k, w in fields.items()}
        return dict(
            params,
            path=path,
            points=params["points"] or None,
            trace=trace.text().strip(),
            scaling=scaling.currentData(),
            sample_rate_hz=float(rate.text()) if rate.text().strip() else None,
        )

    def accept_readback(self):
        from ..devices.client import rpc

        link = self.displayed
        if not link or not self.verify.isEnabled():
            return
        last = link["last"]
        if (
            W.QMessageBox.question(
                self,
                ui_text("记录实机验收"),
                ui_text("请现场核对型号、序列号、固件、四路读数和单位、联锁及报警。确认全部相符？")
                + "\n"
                + asjson(last),
                W.QMessageBox.Yes | W.QMessageBox.No,
                W.QMessageBox.No,
            )
            != W.QMessageBox.Yes
        ):
            return
        if not self.desktop.submit(
            lambda: rpc(
                "accept_n14xx",
                key=link["id"],
                lease=link["lease"],
                at=last["at"],
                operator_confirmed=True,
            ),
            lambda _: self.desktop.poll_devices(),
            self.desktop.note,
        ):
            self.desktop.note(ui_text("请等待当前任务完成"))

    def release_output(self):
        from ..devices.api import release_output

        try:
            key, uid = self.release_target
            release_output(key, uid)
            self.desktop.note(ui_text("已请求关断，请等待回读"))
        except Exception as exc:
            self.desktop.note(str(exc))

    def field_values(self):
        values = {}
        for f in self.model.parameters:
            w = self.fields[f.key]
            if isinstance(w, W.QComboBox):
                v = w.currentData()
            else:
                v = w.text().strip()
                if not v:
                    continue
                if f.type == "number":
                    v = float(v)
                if f.type == "integer":
                    v = int(v)
            if v is not None:
                values[f.key] = v
        return values

    def read_instance(self):
        return detectors.Instance(
            kind=self.kind,
            name=self.instance_name.text().strip(),
            values=self.field_values(),
            note=self.memo.toPlainText(),
        )

    def save_instance(self):
        try:
            obj = self.read_instance()
            root = self.desktop.space.path
            replace = detectors.location(root, obj.name).exists()
            if (
                replace
                and W.QMessageBox.question(
                    self,
                    ui_text("保存实例"),
                    ui_text("实例已存在，确认覆盖？"),
                    W.QMessageBox.Yes | W.QMessageBox.No,
                    W.QMessageBox.No,
                )
                != W.QMessageBox.Yes
            ):
                return
            detectors.store(root, obj, replace)
            self.feedback.setText(ui_text("已保存实例，未修改画布。"))
        except Exception as exc:
            self.feedback.setText(str(exc)[:200])

    def load_instance(self):
        try:
            root = self.desktop.space.path
            if not root:
                raise ValueError(ui_text("请先选择实验根目录"))
            path, _ = W.QFileDialog.getOpenFileName(
                self, ui_text("载入实例"), str(root / "Detectors"), "JSON (*.json)"
            )
            if not path:
                return
            from pathlib import Path

            selected = Path(path)
            if selected != detectors.location(root, selected.stem):
                raise ValueError(str(root / "Detectors"))
            obj = detectors.load(root, selected.stem, self.kind)
            self.fill(obj)
            self.feedback.setText(ui_text("已载入，请核对参数后保存到画布。"))
        except Exception as exc:
            self.feedback.setText(str(exc)[:200])

    def fill(self, n):
        if self.detector:
            self.instance_name.setText(node_name(n, self.model))
        self.memo.setPlainText(n.note)
        for k, w in self.fields.items():
            if isinstance(w, W.QComboBox):
                w.setCurrentIndex(max(0, w.findData(n.values.get(k))))
            else:
                w.setText(str(n.values.get(k, "")))

    def apply(self):
        try:
            g = self.desktop.canvas
            obj = self.read_instance() if self.detector else None
            values = obj.values if obj else self.field_values()
            graph, _ = g.graph.edit("parameters", id=self.uid, values=values)
            update = {"name": obj.name} if obj else {}
            graph, _ = graph.edit("update", id=self.uid, note=self.memo.toPlainText(), **update)
            g.commit(graph, ui_text("已记录参数 · ") + graph.node(self.uid).name)
            g.focus(self.uid, False)
            self.feedback.setText(ui_text("已更新，请保存画布。"))
        except Exception as exc:
            self.feedback.setText(str(exc)[:200])

    def sync(self):
        g = self.desktop.canvas
        try:
            n = g.graph.node(self.uid)
        except ValueError:
            return False
        if n.kind != self.kind or g.graph.catalog[n.kind] != self.model or self.ops != g.actions(n):
            return False
        self.title.setText(node_name(n, self.model) + "   /   " + n.id)
        self.setWindowTitle(node_name(n, self.model))
        self.state.setText(
            status_text(g.status(n))
            + "   "
            + g.bindings.get(n.id, "")
            + (ui_text("   ·   设备操作需监督确认") if self.ops else ui_text("   ·   参数记录"))
        )
        if self.detector:
            self.title.setText(node_name(n, self.model))
            self.title.setToolTip(n.id)
            self.state.setText(
                ui_text("画布保护参数  {}/{}").format(
                    sum(k in n.values for k in detectors.SAFETY), len(detectors.SAFETY)
                )
            )
        self.save.setEnabled(
            not (
                self.desktop.space.run
                or self.desktop.active
                or self.desktop.busy
                or g.task
                or any(
                    (v.get("output") or {}).get("phase") not in (None, "off")
                    for v in self.desktop.service_state["links"].values()
                )
            )
        )
        if self.loaded != (n.values, n.note, n.name):
            self.loaded = n.values, n.note, n.name
            self.fill(n)
        if self.last is not g.graph:
            self.last = g.graph
            rows = [f"{p.name}   {p.direction}   {p.signal}   {p.note}" for p in self.model.ports]
            rows += ["", ui_text("接线")]
            warnings = g.graph.warnings
            for w in g.graph.cables:
                if n.id in (w.source, w.target):
                    rows.append(
                        f"{w.source}.{w.output} → {w.target}.{w.input}  {w.name} {w.note} "
                        + ", ".join(warnings.get(w.id, []))
                    )
            rows += [
                "",
                ui_text("待核对"),
                *self.model.unknowns,
                "",
                ui_text("资料来源"),
                *self.model.sources,
            ]
            self.info.setPlainText("\n".join(rows))
        if self.ops:
            mine = g.tek_status.get("node") == n.id
            self.abort.setEnabled(bool(mine and g.task))
            for b in self.buttons.values():
                b.setEnabled(
                    bool(
                        g.bindings.get(n.id)
                        and self.desktop.supervised.isChecked()
                        and not g.task
                        and not self.desktop.busy
                        and not self.desktop.active
                    )
                )
            if self.adapter == "dt5740":
                self.buttons["stop"].setEnabled(bool(g.bindings.get(n.id) and self.desktop.active))
            text = (
                asjson(self.desktop.acquisition_status())
                if self.adapter == "dt5740"
                else (asjson(g.tek_status) if mine else ui_text("在画布绑定仪器后操作。"))
            )
            from labflow.panels import current_observation

            link = self.desktop.service_state["links"].get(g.link_id(n))
            observation = current_observation(link) if not self.desktop.service_error else None
            if hasattr(self, "refresh_status"):
                link = self.desktop.service_state["links"].get(g.link_id(n))
                self.refresh_status.setEnabled(
                    bool(link and link["state"] == "ready" and self.buttons["identify"].isEnabled())
                )
                if link and not g.task:
                    if observation:
                        text = asjson(observation)
                    elif link.get("observation"):
                        text = ui_text("读数已过期")
                    elif (
                        link.get("last", {}).get("settings") is not None
                        and link["state"] == "ready"
                        and not self.desktop.service_error
                    ):
                        text = asjson(link["last"])
            if self.adapter in MONITORS:
                link = self.desktop.service_state["links"].get(g.link_id(n))
                ready = link and link["state"] == "ready" and not self.desktop.service_error
                latest = (
                    observation
                    if link and link.get("observation")
                    else (link.get("last") if ready else None)
                )
                if self.adapter == "n14xx":
                    level = (
                        link.get("verification", self.model.verification)
                        if ready
                        else self.model.verification
                    )
                    self.level.setText(verification_text(level))
                    self.verify.setVisible(level != "hardware_verified")
                    self.verify.setEnabled(
                        bool(
                            ready
                            and "monitor" in self.buttons
                            and self.buttons["monitor"].isEnabled()
                            and link.get("last", {}).get("at")
                            and level != "hardware_verified"
                        )
                    )
                if not ready:
                    for button in self.buttons.values():
                        button.setEnabled(False)
                if hasattr(self, "readings") and (
                    link != self.displayed or latest != getattr(self, "latest", None)
                ):
                    self.latest = latest
                    self.displayed = link
                    self.readings.clearContents()
                    rows = (latest or {}).get("settings", {}).get("channels", [])
                    for values in rows:
                        row = values["channel"]
                        for col, k in enumerate(self.columns):
                            item = W.QTableWidgetItem(str(values.get(k, "—")))
                            item.setToolTip(item.text())
                            self.readings.setItem(row, col, item)
                if link:
                    text = asjson(
                        dict(
                            state=link["state"],
                            at=(latest or {}).get("at"),
                            result=latest if ready else None,
                            error=link.get("error"),
                        )
                    )
            out = (link or {}).get("output") or {}
            running = out.get("phase") in ("stable", "settling", "stopping")
            if not running and "hv_adjust" in self.buttons:
                self.buttons["hv_adjust"].setEnabled(False)
            self.release.setVisible(running)
            if running:
                self.release_target = (g.link_id(n), out["id"])
                for name, b in self.buttons.items():
                    if (
                        name != "hv_adjust"
                        or out["phase"] != "stable"
                        or not out.get("detector")
                        or not observation
                        or "step" not in out
                    ):
                        b.setEnabled(False)
                if (
                    "hv_adjust" in self.custom
                    and "step" in out
                    and self.model.operations["hv_adjust"].policy
                    and self.model.operations["hv_adjust"].policy.lifecycle == "adjust"
                ):
                    for field, value in (
                        ("channel", out["channel"]),
                        ("output_id", out["id"]),
                        ("step", out["step"]),
                    ):
                        widget = self.custom["hv_adjust"][field]
                        widget.setReadOnly(True)
                        widget.setText(str(value))
                if hasattr(self, "refresh_status"):
                    self.refresh_status.setEnabled(False)
            if out or (link or {}).get("alert"):
                text = asjson(dict(output=out, alert=link.get("alert"))) + "\n" + text
            if text != self.details.toPlainText():
                self.details.setPlainText(text)
        return True
