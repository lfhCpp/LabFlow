"""Physical endpoints are separate from model descriptions and canvas instances."""

from pathlib import Path

from labflow import assisted
from labflow.devices import Connection, DeviceProfile, catalog, store
from labflow.topology import MONITORS, N14_MODELS, Instrument, read_json
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from ..devices import api
from ..storage import asjson
from .common import action, label
from .found import Found
from .i18n import model_text, ui_text, verification_text
from .workspace_ui import DIALOG_STYLE

PROTOCOLS = {
    "auto": (ui_text("自动 · 网口 / USB / 串口"), ui_text("输入 IP、IP:端口、VISA 或串口路径")),
    "dig2": ("CAEN Dig2 · FELib", ui_text("板卡 IP 或 USB 网络主机名")),
    "caen_usb": ("CAEN USB", ui_text("USB 索引，例如 0")),
    "visa_usb": ("USB · VISA", ui_text("USB0::厂商号::产品号::序列号::INSTR")),
    "visa_tcpip": ("LAN · VXI-11", ui_text("IP 或 VXI-11 资源名")),
    "tcp_socket": ("TCP Socket", ui_text("主机:端口")),
    "serial": ("串口", ui_text("/dev/serial/by-id/... 或 /dev/ttyUSB0")),
}


class DeviceManager(Found, W.QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.setWindowTitle(ui_text("LabFlow · 设备连接管理"))
        self.setStyleSheet(DIALOG_STYLE)
        self.resize(1160, 760)
        outer = W.QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 18)
        outer.setSpacing(14)
        bar = W.QHBoxLayout()
        outer.addLayout(bar)
        bar.addWidget(label(ui_text("设备连接"), True))
        self.status = label()
        self.status.setObjectName("muted")
        bar.addWidget(self.status, 1)
        bar.addWidget(action(ui_text("启动服务"), lambda: self.execute(api.ensure)))
        bar.addWidget(action(ui_text("导入定义或设备"), self.import_file))
        bar.addWidget(action(ui_text("刷新"), self.refresh))
        bar.addWidget(action(ui_text("本机接口与 IP"), self.resources))
        body = W.QHBoxLayout()
        outer.addLayout(body, 1)
        body.setSpacing(18)
        left = W.QVBoxLayout()
        left.setSpacing(9)
        body.addLayout(left, 3)
        self.found_ui(left)
        self.table = W.QTreeWidget()
        self.table.setHeaderLabels([ui_text("编号"), ui_text("连接地址"), ui_text("状态")])
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setColumnWidth(0, 124)
        self.table.setColumnWidth(1, 230)
        self.table.currentItemChanged.connect(self.select)
        left.addWidget(self.table)
        row = W.QHBoxLayout()
        left.addLayout(row)
        self.connect_btn = action(ui_text("连接并核对身份"), lambda: self.link(True))
        self.disconnect_btn = action(ui_text("断开"), lambda: self.link(False))
        row.addWidget(self.connect_btn)
        row.addWidget(self.disconnect_btn)
        row.addStretch()
        row.addWidget(action(ui_text("新建设备"), lambda: self.select(None)))
        self.auto = W.QCheckBox(ui_text("启动时自动连接此网口设备"))
        self.auto.clicked.connect(self.toggle_auto)
        left.addWidget(self.auto)
        self.output = W.QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMaximumHeight(130)
        left.addWidget(self.output)
        border = W.QFrame()
        border.setObjectName("divider")
        border.setFixedWidth(1)
        body.addWidget(border)
        right = W.QWidget()
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(W.QFrame.NoFrame)
        scroll.setWidget(right)
        body.addWidget(scroll, 2)
        self.form = f = W.QFormLayout(right)
        self.controls = {}
        f.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        f.setContentsMargins(1, 0, 2, 8)
        f.setVerticalSpacing(11)
        self.editor_title = label(ui_text("添加设备"), True)
        f.addRow(self.editor_title)
        self.advanced = W.QCheckBox(ui_text("高级设置"))
        for k, title in (
            ("type", ui_text("连接方式")),
            ("address", ui_text("地址")),
            ("instrument", ui_text("仪器定义")),
            ("id", ui_text("设备编号")),
            ("name", ui_text("显示名称")),
            ("serial", ui_text("序列号")),
            ("model", ui_text("实际型号")),
            ("board_address", ui_text("板地址 0–31")),
            ("firmware", ui_text("固件标识")),
            ("timeout_ms", ui_text("超时 ms")),
            ("termination", ui_text("结束符")),
            ("baudrate", ui_text("波特率")),
            ("databits", ui_text("数据位")),
            ("parity", ui_text("校验")),
            ("stopbits", ui_text("停止位")),
        ):
            opts = {
                "instrument": [],
                "type": list(PROTOCOLS),
                "termination": ["LF", "CRLF", "CR"],
                "databits": ["8", "7"],
                "parity": ["N", "E", "O"],
                "stopbits": ["1", "2"],
            }.get(k)
            if opts is not None:
                w = W.QComboBox()
                for v in opts:
                    w.addItem(PROTOCOLS[v][0] if k == "type" else v, v)
            else:
                w = W.QLineEdit()
            self.controls[k] = w
            f.addRow(title, w)
            if k == "instrument":
                w.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
                self.hint = label()
                self.hint.setObjectName("muted")
                f.addRow(self.hint)
                self.probe = action(ui_text("只读识别并添加"), self.identify, True)
                f.addRow(self.probe)
                f.addRow(self.advanced)
        self.controls["type"].currentIndexChanged.connect(self.protocol)
        self.controls["instrument"].currentIndexChanged.connect(self.suggest)
        self.advanced.toggled.connect(self.protocol)
        self.controls["id"].setPlaceholderText(ui_text("英文、数字、下划线或短横线"))
        self.controls["serial"].setPlaceholderText(ui_text("仪器铭牌上的序列号"))
        self.controls["name"].setPlaceholderText(ui_text("自定义设备名称"))
        self.controls["model"].setPlaceholderText(ui_text("SCPI 身份回复的第 2 项"))
        self.controls["firmware"].setPlaceholderText(ui_text("可选，填写后严格匹配"))
        self.bias = W.QTableWidget(4, 4)
        self.bias.setHorizontalHeaderLabels(["V max", "µA max", "V/s max", "+/−"])
        self.bias.setVerticalHeaderLabels(["CH0", "CH1", "CH2", "CH3"])
        self.bias.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        self.bias.setFixedHeight(160)
        f.addRow("通道限值 / HV limits", self.bias)
        self.monitor_box = W.QCheckBox(ui_text("连接后自动监测（仅只读）"))
        self.monitor_box.setChecked(True)
        f.addRow(self.monitor_box)
        self.manual = action(ui_text("保存手动配置"), self.save)
        f.addRow(self.manual)
        helper = label(
            ui_text("VXI-11 填写 IP，TCP 填写 IP:端口。串口和 USB 设备请先核对接口及通信协议。")
        )
        helper.setObjectName("muted")
        f.addRow(helper)
        for button in self.findChildren(W.QPushButton):
            button.setAutoDefault(False)
        self.profiles = {}
        self.items = {}
        self.editing = None

    def suggest(self):
        m = self.host.space.models.get(self.controls["instrument"].currentData())
        driver = m.role if m else None
        self.monitor_box.setVisible(
            bool(m and m.monitor and m.monitor.interval_s and m.monitor.source != "acquisition")
        )
        self.probe.setVisible(
            driver != "plugin" and driver not in MONITORS and (not m or m.id != "mpr16")
        )
        self.form.setRowVisible(self.bias, driver in ("mhv4", "n14xx") and bool(m.operations))
        self.form.setRowVisible(self.controls["board_address"], driver == "n14xx")
        if driver == "caen_dig2":
            if not self.editing:
                self.controls["type"].setCurrentIndex(self.controls["type"].findData("dig2"))
                self.controls["model"].setText(m.id.upper())
            self.hint.setText(ui_text("Dig2 · 填写板卡 IP 或 USB 网络主机名，核对 CUP 与固件类型。"))
            return
        if not self.editing and self.controls["type"].currentData() == "dig2":
            self.controls["type"].setCurrentIndex(self.controls["type"].findData("auto"))
            self.controls["model"].clear()
        if driver == "plugin":
            self.advanced.setChecked(True)
            self.hint.setText(
                "Drivers/" + m.driver + ".py · " + ui_text("支持 VISA、TCP 和串口，按手册设置。")
            )
            return
        if driver in MONITORS:
            self.advanced.setChecked(True)
            if not self.editing:
                c = self.controls
                kind = "tcp_socket" if driver == "n1081b" else "serial"
                c["type"].setCurrentIndex(c["type"].findData(kind))
                c["model"].setText("MHV-4" if driver == "mhv4" else m.id.upper())
                c["termination"].setCurrentIndex(
                    c["termination"].findData("CR" if driver == "mhv4" else "CRLF")
                )
                c["baudrate"].setText("9600")
            self.hint.setText(
                verification_text(m.verification)
                + " · "
                + ui_text("USB 串口 · 核对板地址、波特率及序列号，保存后连接。")
                if driver == "n14xx"
                else ui_text("USB 串口 · 填 USB 序列号，9600 8N1，核对结束符。")
                if driver == "mhv4"
                else ui_text("局域网 IP:8080 · 现场核对序列号，密码文件见接入说明。")
            )
            return
        if m and m.id == "mpr16":
            self.hint.setText(ui_text("仅接线与参数记录，请从画布打开。"))
            return
        self.hint.setText(
            ui_text("未指定型号时自动匹配，未知型号只添加身份查询。")
            if not m
            else (
                ui_text("仅有接线定义。确认支持 SCPI 后可另建只读型号，保留端口。")
                if not m.actions
                else {
                    "dt5740": ui_text("请选择 CAEN USB，填写 USB 索引。"),
                    "scpi": ui_text("支持 VISA、TCP 和串口，按手册设置。"),
                }.get(m.role, ui_text("此驱动支持 VXI-11 或 USB VISA。"))
            )
        )

    def protocol(self):
        t = self.controls["type"].currentData()
        self.controls["address"].setPlaceholderText(PROTOCOLS[t][1])
        more = self.advanced.isChecked()
        for k in ("id", "name", "model", "serial", "firmware"):
            self.form.setRowVisible(self.controls[k], more)
        self.manual.setVisible(more)
        for k in ("baudrate", "databits", "parity", "stopbits"):
            self.form.setRowVisible(self.controls[k], t == "serial" or (more and t == "auto"))
        for k in ("termination", "timeout_ms"):
            self.form.setRowVisible(self.controls[k], more and t != "caen_usb")

    def refresh(self):
        self.rebuild()
        try:
            root, models, self.profiles, errors = catalog()
            box = self.controls["instrument"]
            box.clear()
            box.addItem(ui_text("自动匹配 / 通用 SCPI"), "")
            for k, m in models.items():
                if m.role in ("software", "mcp"):
                    continue
                box.addItem(
                    model_text(m, m.name)
                    + " · "
                    + (m.role if m.actions else ui_text("接线定义"))
                    + " · "
                    + k,
                    k,
                )
            self.table.clear()
            self.items = {}
            for k, p in self.profiles.items():
                item = W.QTreeWidgetItem(self.table, [k, p.connection.address, ""])
                item.setToolTip(0, p.name + " · " + p.serial)
                item.setToolTip(1, p.connection.address)
                self.items[k] = item
            self.select(None)
            self.render_state()
            self.output.setPlainText(
                str(root / "Devices")
                + "\n"
                + (
                    "\n".join(errors)
                    or ui_text(
                        "网口仪器支持 VXI-11 时只需填写 IP。原始 TCP 请加端口。\n不知道 IP 时，查看本机接口与 IP，或查看仪器的 LAN 设置。"
                    )
                )
            )
        except Exception as exc:
            self.output.setPlainText(str(exc))

    def buttons_state(self):
        active = self.editing in self.host.service_state["links"]
        self.connect_btn.setEnabled(bool(self.editing in self.profiles and not active))
        self.disconnect_btn.setEnabled(active)
        self.monitor_box.setEnabled(not active)

    def render_state(self):
        self.buttons_state()
        state = self.host.service_state
        self.status.setText(
            (ui_text("服务在线 · PID ") + str(state["pid"]))
            if state.get("running")
            else ui_text("服务未启动")
        )
        for k, link in state["links"].items():
            if k not in self.items:
                self.items[k] = W.QTreeWidgetItem(self.table, [k, link["address"], ""])
        for k, item in self.items.items():
            link = state["links"].get(k, {})
            item.setText(
                2,
                {"ready": ui_text("已连接"), "unknown": ui_text("待核对"), "busy": ui_text("执行中")}.get(
                    link.get("state"), ui_text("未连接")
                ),
            )
            if link and link.get("state") == "ready":
                info = link.get("monitor", {})
                if info.get("enabled"):
                    item.setText(2, ui_text("自动监测") + f" · {info['interval_s']:g} s")
                elif info.get("reason") == "unsupported" or info.get("source") == "unsupported":
                    item.setText(2, ui_text("不支持回读"))
            if k in self.profiles and not link:
                m = self.host.space.models.get(self.profiles[k].instrument)
                if m and not m.actions:
                    item.setText(2, ui_text("仅登记"))
            if link.get("driver") == "dt5740" and state["caen"].get("active"):
                item.setText(2, ui_text("采集中"))

    def select(self, item, *args):
        if item and hasattr(self, "found"):
            self.found.setCurrentItem(None)
        self.editing = item.text(0) if item else None
        self.buttons_state()
        if item is None:
            self.table.setCurrentItem(None)
        p = self.profiles.get(self.editing)
        self.monitor_box.setChecked(not p or p.auto_monitor)
        self.bias.clearContents()
        if p:
            for ch, lim in p.bias_limits.items():
                for j, val in enumerate((lim.voltage_v, lim.current_ua, lim.ramp_v_s, lim.polarity)):
                    self.bias.setItem(int(ch), j, W.QTableWidgetItem(str(val)))
        values = {"timeout_ms": "3000", "baudrate": "9600"}
        if p:
            values = p.model_dump()
            values.update(values.pop("connection"))
        for k, w in self.controls.items():
            if isinstance(w, W.QComboBox):
                w.setCurrentIndex(max(0, w.findData(str(values.get(k, "")))))
            else:
                w.setText(str(values.get(k, "")))
        self.editor_title.setText(ui_text("设备配置") if p else ui_text("添加设备"))
        self.advanced.setChecked(bool(p))
        self.auto.setEnabled(
            bool(p and p.instrument != "n1081b" and p.connection.type in ("visa_tcpip", "tcp_socket"))
        )
        self.auto.setChecked(bool(p and p.id in assisted.trusted()))
        self.suggest()
        self.protocol()
        if item:
            self.output.setPlainText(asjson(self.host.service_state["links"].get(self.editing, {})))

    def save(self):
        try:
            self.host.canvas.check_edit()
            fields = {
                k: w.currentData() if isinstance(w, W.QComboBox) else w.text().strip()
                for k, w in self.controls.items()
            }
            if fields["id"] in api.status()["links"]:
                raise ValueError(ui_text("请先断开再修改地址"))
            conn = {
                k: fields.pop(k)
                for k in (
                    "type",
                    "address",
                    "timeout_ms",
                    "termination",
                    "baudrate",
                    "parity",
                    "stopbits",
                    "databits",
                )
            }
            for k in ("timeout_ms", "baudrate", "databits", "stopbits"):
                conn[k] = int(conn[k])
            if not fields["instrument"]:
                raise ValueError(ui_text("手动保存需先选择仪器定义，或使用只读识别"))
            board = fields.pop("board_address")
            if fields["instrument"] in N14_MODELS:
                fields["board_address"] = int(board)
            if fields["instrument"] in (*N14_MODELS, "mhv4"):
                limits = {}
                for i in range(4):
                    vals = [
                        self.bias.item(i, j).text().strip() if self.bias.item(i, j) else ""
                        for j in range(4)
                    ]
                    if any(vals):
                        limits[str(i)] = dict(
                            voltage_v=float(vals[0]),
                            current_ua=float(vals[1]),
                            ramp_v_s=int(vals[2]),
                            polarity=vals[3],
                        )
                fields["bias_limits"] = limits
            p = DeviceProfile(
                **fields,
                auto_monitor=self.monitor_box.isChecked(),
                connection=assisted.endpoint(conn.pop("address"), conn.pop("type"), conn),
            )
            target = store(p, replace=self.editing == p.id)
            self.refresh()
            self.table.setCurrentItem(self.items[p.id])
            self.output.setPlainText(ui_text("已保存 · ") + target)
        except Exception as exc:
            self.output.setPlainText(str(exc))

    def toggle_auto(self, checked):
        try:
            key = self.editing
            plan = None
            if checked:
                plan = api.connection_plan(key)
                state = api.status()["links"].get(key, {})
                if (
                    state.get("state") != "ready"
                    or state.get("address") != plan["profile"]["connection"]["address"]
                    or state.get("serial") != plan["profile"]["serial"]
                    or state.get("fingerprint") != assisted.digest(plan)
                ):
                    raise ValueError(ui_text("请先连接并核对身份，再启用自动连接"))
            assisted.remember(key, plan)
            self.host.pending_lan.pop(key, None)
            self.output.setPlainText(
                ui_text("下次启动将尝试连接，等待网线接入。") if checked else ui_text("已取消自动连接")
            )
        except Exception as exc:
            self.auto.setChecked(not checked)
            self.output.setPlainText(str(exc))

    def resources(self):
        data = assisted.candidates()
        choices = {}
        for row in data["neighbors"]:
            choices[row["ip"] + " · " + row["interface"] + ui_text(" · 未核实")] = row["ip"]
        for row in data["serial"]:
            choices[row["path"] + " · " + row["description"]] = row["path"]
        for row in data["usb"]:
            if "candidate" in row:
                choices[row["candidate"] + " · " + row.get("product", "USB")] = row["candidate"]
        self.output.setPlainText(asjson(data))
        if choices:
            choice, ok = W.QInputDialog.getItem(
                self, ui_text("选择候选地址"), data["warning"], list(choices), 0, False
            )
            if ok:
                self.select(None)
                self.controls["address"].setText(choices[choice])
                if choices[choice].startswith("/dev/"):
                    self.controls["type"].setCurrentIndex(self.controls["type"].findData("serial"))

    def import_file(self):
        filename, _ = W.QFileDialog.getOpenFileName(self, ui_text("导入定义或设备"), "", "JSON (*.json)")
        if filename:
            try:
                raw = read_json(Path(filename))
                self.install(raw, "device" if "connection" in raw else "instrument")
            except Exception as exc:
                self.output.setPlainText(str(exc))

    def install(self, raw, kind, remote=False):
        self.host.canvas.check_edit()
        obj = (DeviceProfile if kind == "device" else Instrument).model_validate(raw)
        if remote:
            if not obj.id or (kind == "instrument" and not all(obj.sources or [""])):
                raise ValueError(ui_text("AI 导入需要 id 和来源"))
            self.host.canvas.approve(ui_text("AI 请求导入 · ") + kind, asjson(raw))
        if kind == "device":
            store(obj)
            key = obj.id
        else:
            key = self.host.canvas.add_model(raw)
        self.refresh()
        if kind == "device":
            self.table.setCurrentItem(self.items[key])
        else:
            box = self.controls["instrument"]
            box.setCurrentIndex(box.findData(key))
        self.host.note(ui_text("已导入 · ") + key)
        if remote and kind == "instrument" and obj.idn and obj.queries:
            self.offer_upgrade(obj)
        return dict(id=key, kind=kind)

    def prepare(self, msg):
        cfg = Connection.model_validate(msg["connection"])
        model = msg["instrument"]
        box = self.controls["instrument"]
        if box.findData(model) < 0:
            raise ValueError(ui_text("请先导入仪器定义"))
        self.select(None)
        box.setCurrentIndex(box.findData(model))
        for k, v in cfg.model_dump().items():
            field = self.controls[k]
            if isinstance(field, W.QComboBox):
                field.setCurrentIndex(field.findData(str(v)))
            else:
                field.setText(str(v))
        self.output.setPlainText(ui_text("AI 已代填，尚未访问设备。\n") + asjson(cfg.model_dump()))
        if msg["identify"]:
            return self.identify(True)
        return dict(draft=cfg.model_dump(), instrument=model)

    def identify(self, remote=False, quick=None):
        try:
            self.host.canvas.check_edit()
            c = self.controls
            opts = {k: int(c[k].text()) for k in ("timeout_ms", "baudrate")}
            for k in ("termination", "parity", "databits", "stopbits"):
                v = c[k].currentData()
                opts[k] = int(v) if v.isdecimal() else v
            cfg = assisted.endpoint(c["address"].text(), c["type"].currentData(), opts)
            model = c["instrument"].currentData()
            m = self.host.space.models.get(model)
            if m and (m.role in (*MONITORS, "plugin") or m.id == "mpr16"):
                raise ValueError(self.hint.text())
            if m and (
                (m.role == "dt5740") != (cfg.type == "caen_usb")
                or (m.role == "caen_dig2") != (cfg.type == "dig2")
                or (
                    m.role in ("scope", "generator", "visa_scope", "visa_awg")
                    and not cfg.type.startswith("visa_")
                )
            ):
                raise ValueError(self.hint.text())
            detail = (
                (
                    ui_text("读取 CAEN 板卡信息和配置")
                    if cfg.type in ("caen_usb", "dig2")
                    else ui_text("请确认目标支持 SCPI，将发送 *IDN?。串口打开可能切换控制线。")
                )
                + "\n"
                + asjson(cfg.model_dump())
            )
            if remote:
                self.host.canvas.approve(ui_text("AI 请求只读识别"), detail)
            elif not quick and (
                W.QMessageBox.question(
                    self,
                    ui_text("只读识别"),
                    detail,
                    W.QMessageBox.Yes | W.QMessageBox.No,
                    W.QMessageBox.No,
                )
                != W.QMessageBox.Yes
            ):
                return
            folder = self.host.space.path

            def finish(info):
                self.host.connection_result = dict(state="review", address=cfg.address, identity=info)
                self.host.canvas.check_edit()
                if self.host.space.path != folder:
                    raise ValueError(ui_text("实验目录已变更，请重试"))
                self.last_identity = dict(info, address=c["address"].text().strip())
                self.output.setPlainText(asjson(info))
                p, new = assisted.proposal(cfg, info, model)
                if not quick and model and self.monitor_box.isVisible():
                    p = p.model_copy(update={"auto_monitor": self.monitor_box.isChecked()})
                summary = asjson(p.model_dump()) + (
                    ui_text("\n新建通用只读定义 · ") + new.name if new else ""
                )
                if (
                    quick
                    and quick.get("model")
                    and quick["model"] == info["model"]
                    and quick.get("manufacturer") == info.get("manufacturer")
                    and not model
                ) or (
                    W.QMessageBox.question(
                        self,
                        ui_text("核对身份并保存连接"),
                        summary,
                        W.QMessageBox.Yes | W.QMessageBox.No,
                        W.QMessageBox.No,
                    )
                    == W.QMessageBox.Yes
                ):
                    if new:
                        self.host.canvas.add_model(new.model_dump())
                    store(p)
                    self.refresh()
                    self.table.setCurrentItem(self.items[p.id])
                    plan = api.connection_plan(p.id)
                    if plan["profile"] != p.model_dump():
                        raise ValueError(ui_text("配置已改变，请刷新"))

                    def connected(value):
                        self.host.connection_result = dict(state="connected", device=p.id, identity=info)
                        self.host.poll_devices()
                        self.output.setPlainText(asjson(value))

                    self.host.connection_result = dict(state="connecting", device=p.id)
                    if not self.host.submit(lambda: api.link(p.id, True, plan), connected, fail):
                        raise ValueError(ui_text("设备已保存，请从左侧连接"))
                else:
                    self.host.connection_result = dict(state="cancelled", address=cfg.address)

            def fail(exc):
                self.host.connection_result = dict(
                    state="failed", address=cfg.address, error=str(exc)[:500]
                )
                self.host.note(ui_text("识别或连接失败 · ") + str(exc)[:160])
                self.output.appendPlainText(
                    str(exc) + ui_text("\n请核对仪器的 IP、VXI-11 开关或 TCP 端口，以及串口参数。")
                )

            if not self.host.submit(lambda: api.identify_endpoint(cfg), finish, fail):
                raise ValueError(ui_text("有任务正在执行"))
            self.output.setPlainText(ui_text("正在读取身份 · ") + cfg.address)
            self.host.connection_result = dict(state="identifying", address=cfg.address)
            return dict(pending=True, address=cfg.address)
        except Exception as exc:
            if remote:
                raise
            self.output.setPlainText(str(exc))

    def execute(self, fn):
        def done(value):
            self.host.poll_devices()
            self.output.setPlainText(asjson(value))

        if self.host.submit(fn, done, lambda exc: self.output.setPlainText(str(exc))):
            self.output.setPlainText(ui_text("正在处理…"))

    def link(self, connect):
        key = self.editing
        if not key:
            return self.output.setPlainText(ui_text("请先选择左侧已保存的实物设备"))
        try:
            self.host.canvas.check_edit()
            plan = api.connection_plan(key) if connect else None
            if connect and plan["profile"]["instrument"] in self.host.disabled:
                raise PermissionError(ui_text("插件未启用"))
            if connect and plan["model"]["adapter"] == "plugin":
                from ..devices import plugins

                model = Instrument.model_validate(plan["model"])
                root = self.host.space.path
                state = plugins.describe(root, model)
                if not state["trusted"]:

                    def approve(current):
                        box = W.QMessageBox(self)
                        box.setTextFormat(C.Qt.PlainText)
                        box.setText(
                            ui_text("此 Python 脚本可访问设备和本机文件。仅在审查代码后信任。")
                            + "\n"
                            + current["path"]
                            + "\nSHA256 "
                            + current["sha256"]
                        )
                        box.setDetailedText(
                            model.model_dump_json(indent=2) + "\n" + Path(current["path"]).read_text()
                        )
                        box.setStandardButtons(W.QMessageBox.Yes | W.QMessageBox.No)
                        box.setDefaultButton(W.QMessageBox.No)
                        return box.exec() == W.QMessageBox.Yes

                    plugins.authorize(root, model, state["sha256"], approve)
            if connect and plan["profile"] != self.profiles[key].model_dump():
                raise ValueError(ui_text("配置已更改，请刷新"))
        except Exception as exc:
            return self.output.setPlainText(str(exc))
        if (
            W.QMessageBox.question(
                self,
                ui_text("连接确认"),
                (ui_text("将打开接口并读取身份 · ") if connect else ui_text("断开共享连接 · "))
                + key
                + "\n"
                + self.items[key].text(1),
                W.QMessageBox.Yes | W.QMessageBox.No,
                W.QMessageBox.No,
            )
            == W.QMessageBox.Yes
        ):
            self.execute(lambda: api.link(key, connect, plan))
