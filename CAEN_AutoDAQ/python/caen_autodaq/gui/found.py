from labflow import assisted
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from ..devices import api
from .common import action, label
from .i18n import ui_text


class Found:
    def found_ui(self, left):
        line = W.QHBoxLayout()
        left.addLayout(line)
        line.addWidget(label(ui_text("实时发现"), True))
        self.discovery_label = label()
        self.discovery_label.setObjectName("muted")
        line.addWidget(self.discovery_label, 1)
        self.found = W.QTreeWidget()
        self.found.setHeaderLabels([ui_text("型号 / 名称"), ui_text("IP / 地址"), ui_text("来源")])
        self.found.setRootIsDecorated(False)
        self.found.setColumnWidth(0, 200)
        self.found.setColumnWidth(1, 176)
        self.found.setMaximumHeight(150)
        left.addWidget(self.found)
        self.found.currentItemChanged.connect(self.pick)
        row = W.QHBoxLayout()
        left.addLayout(row)
        self.quick = action(ui_text("识别并连接"), self.connect_found, True)
        self.quick.setToolTip(
            ui_text("仅对已确认支持 SCPI 的仪器使用。将发送 *IDN? 并登记核对后的设备。")
        )
        row.addWidget(self.quick)
        row.addWidget(action(ui_text("请 Agent 适配驱动"), self.driver))
        row.addStretch()
        self.found_hint = label()
        self.found_hint.setObjectName("muted")
        left.addWidget(self.found_hint)
        left.addSpacing(6)
        left.addWidget(label(ui_text("已登记设备"), True))
        self.host.discovery.changed.connect(self.rebuild)
        self.rebuild()

    def current_row(self):
        item = self.found.currentItem()
        return item.data(0, C.Qt.UserRole) if item else {}

    def rebuild(self):
        old = self.current_row()
        self.found.blockSignals(True)
        self.found.clear()
        for r in self.host.discovery.rows:
            name = (r["manufacturer"] + " " + r["model"]).strip() or r.get("name", ui_text("未识别"))
            item = W.QTreeWidgetItem(
                self.found, [name, r["address"] or ui_text("需手动配置"), ui_text(r["service"])]
            )
            item.setToolTip(0, name + ui_text(" · 广播信息待核对"))
            item.setData(0, C.Qt.UserRole, r)
            if old == r:
                self.found.setCurrentItem(item)
        self.found.blockSignals(False)
        self.discovery_label.setText(self.host.discovery.status())
        self.quick.setEnabled(bool(self.current_row().get("address")))
        if not self.current_row():
            self.found_hint.setText(ui_text("等待 LXI 广播或接口接入。无广播的设备可在右侧填写地址。"))

    def pick(self, item, *args):
        r = self.current_row()
        self.quick.setEnabled(bool(r.get("address")))
        if not r:
            return
        self.select(None)
        self.controls["address"].setText(r["address"])
        if r["service"] == "串口":
            box = self.controls["type"]
            box.setCurrentIndex(box.findData("serial"))
        matches = [
            m.name
            for m in self.host.space.models.values()
            if m.idn and m.idn.model == r["model"] and m.idn.manufacturer == r["manufacturer"]
        ]
        self.found_hint.setText(
            (
                ui_text("已匹配 ") + " / ".join(matches)
                if matches
                else ui_text("待核对型号，可请 Agent 适配")
            )
            + ui_text(" · 仅对 SCPI 仪器点击连接，将发送 *IDN?")
        )

    def connect_found(self):
        try:
            self.host.canvas.check_edit()
            r = self.current_row()
            if not r.get("address"):
                return
            cfg = assisted.endpoint(r["address"])
            for key, p in self.profiles.items():
                if p.connection.address == cfg.address:
                    self.table.setCurrentItem(self.items[key])
                    if cfg.type == "serial":
                        return self.link(True)
                    plan = api.connection_plan(key)
                    if plan["profile"] != p.model_dump():
                        raise ValueError(ui_text("请刷新设备列表"))
                    return self.execute(lambda key=key, plan=plan: api.link(key, True, plan))
            if r["address"] != self.controls["address"].text().strip():
                raise ValueError(ui_text("当前地址已改变，请使用右侧识别"))
            self.identify(quick=r if cfg.type == "visa_tcpip" else None)
        except Exception as exc:
            self.output.setPlainText(str(exc))

    def driver(self):
        from labflow.driver_request import draft

        try:
            self.host.canvas.check_edit()
        except ValueError as exc:
            return self.output.setPlainText(str(exc))
        row = self.current_row()
        if self.editing in self.profiles and not row:
            profile = self.profiles[self.editing]
            current = self.host.space.models.get(profile.instrument)
            row = dict(
                model=profile.model,
                manufacturer=current.idn.manufacturer if current and current.idn else "",
            )
        info = getattr(self, "last_identity", {})
        if info.get("address") == self.controls["address"].text().strip():
            row = info
        dlg = W.QDialog(self)
        dlg.setWindowTitle(ui_text("Agent · 从官方手册生成驱动"))
        f = W.QFormLayout(dlg)
        vendor = W.QLineEdit(row.get("manufacturer", ""))
        model = W.QLineEdit(row.get("model", ""))
        f.addRow(ui_text("厂商"), vendor)
        f.addRow(ui_text("准确型号"), model)
        goal = W.QLineEdit()
        goal.setMaxLength(300)
        f.addRow(ui_text("需要的功能（可选）"), goal)
        f.addRow(label(ui_text("留空时按仪器主要用途核对。Agent 会列出可读、可控制和缺失的功能。")))
        buttons = W.QHBoxLayout()
        buttons.addWidget(action(ui_text("复制 Agent 请求"), dlg.accept, True))
        open_thread = action(ui_text("打开实验会话"), lambda: dlg.done(2))
        open_thread.setToolTip(ui_text("在 Codex 桌面端继续本实验"))
        buttons.addWidget(open_thread)
        f.addRow(buttons)
        choice = dlg.exec()
        if not choice:
            return
        v, m = vendor.text().strip(), model.text().strip()
        if not v or not m or max(len(v), len(m)) > 64:
            return self.output.setPlainText(ui_text("请填写准确厂商与型号"))
        task = draft(v, m, goal.text().strip())
        if choice == W.QDialog.DialogCode.Accepted:
            W.QApplication.clipboard().setText(task)
            self.output.setPlainText(ui_text("已复制驱动请求，请粘贴到 Agent 对话中。"))
            return
        try:
            self.host.canvas.tasks.chat(task)
            self.output.setPlainText(ui_text("请在实验会话中确认请求。"))
        except Exception as exc:
            self.output.setPlainText(str(exc))

    def offer_upgrade(self, obj):
        from labflow.devices import catalog, store

        _, models, profiles, _ = catalog()
        eligible = {
            key: p
            for key, p in profiles.items()
            if models[p.instrument].idn == obj.idn
            and not models[p.instrument].queries
            and p.model == obj.idn.model
        }
        if not eligible:
            return
        key, ok = W.QInputDialog.getItem(
            self,
            ui_text("将通用设备切换为新驱动"),
            ui_text("仅更新所选记录。已连接时请先断开，稍后手动更改仪器定义。"),
            list(eligible),
            0,
            False,
        )
        if not ok:
            return
        p = eligible[key]
        if key in api.status()["links"] or catalog({key})[2].get(key) != p:
            raise ValueError(ui_text("新驱动已安装。请先断开并刷新，再手动切换仪器定义并保存。"))
        store(p.model_copy(update=dict(instrument=obj.id)), replace=True)
        assisted.remember(key)
        self.refresh()
        self.table.setCurrentItem(self.items[key])
        self.output.setPlainText(ui_text("已切换驱动，请重新连接并核实身份。原画布保留旧定义。"))
