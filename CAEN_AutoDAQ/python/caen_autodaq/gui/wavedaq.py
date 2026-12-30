"""Linux desktop. Hardware is owned exclusively by Session."""

import json
import time
from concurrent.futures import ThreadPoolExecutor

import h5py
import numpy as np
import pyqtgraph as pg
import pyqtgraph.exporters
from labflow import process
from labflow.preview import Preview, matrix_summary
from PySide6 import QtCore as C
from PySide6 import QtGui as G
from PySide6 import QtWidgets as W

from ..analysis import batch, crosstalk
from ..analysis.coincidence import correlation, pair
from ..devices.client import RemoteSession
from ..experiments import Session
from ..mcp.bridge import Bridge, request
from ..optimization import scan
from ..storage import asjson, import_root, inspect, rows
from .common import STYLE
from .i18n import LANG, ui_text
from .workbench import Shaping, Study, Waveform


def spin(v, lo=0, hi=1000000):
    w = W.QSpinBox()
    w.setRange(lo, hi)
    w.setValue(v)
    w.setKeyboardTracking(False)
    return w


def button(text, fn):
    b = W.QPushButton(text)
    b.clicked.connect(lambda: fn())
    return b


def arrange(layout, *items):
    for item in items:
        if isinstance(item, str):
            layout.addWidget(W.QLabel(item))
        elif isinstance(item, W.QLayout):
            layout.addLayout(item)
        else:
            layout.addWidget(item)
    return layout


def h(*items):
    return arrange(W.QHBoxLayout(), *items)


def plot(title):
    p = pg.PlotWidget(background="w", title=title)
    p.showGrid(x=True, y=True, alpha=0.13)
    p.setMinimumSize(260, 170)
    p.getPlotItem().hideButtons()
    return p


def lines(p, series):
    p.clear()
    for i, y in enumerate(series):
        p.plot(y, pen=pg.mkPen(["#007e76", "#da6a2a", "#506cc9", "#a759b4"][i % 4], width=1.35))


class Workbench(W.QMainWindow):
    def __init__(self, path=None, *, studio=False, owner=None, offline=False):
        super().__init__()
        self.owner = owner
        self.studio = studio
        self.setWindowTitle(ui_text("Analysis Studio · 离线分析") if studio else "WaveDAQ · CAEN DT5740")
        self.resize(1300, 850)
        self.setStyleSheet(STYLE)
        self.session = owner.session if owner else (Session() if studio else RemoteSession())
        self.pool = ThreadPoolExecutor(1)
        self.job = None
        self.path = None
        self.last = None
        self.last_preview = None
        self.samples = Preview()
        self.capture_path = None
        self.capture_serial = None
        self.report_path = None
        self.bridge = None
        self.busy = False
        center = W.QWidget()
        self.setCentralWidget(center)
        outer = W.QVBoxLayout(center)
        self.status = W.QLabel(ui_text("未连接"))
        self.status.setStyleSheet("color:#00796e;font-weight:bold")
        self.supervised = W.QCheckBox(ui_text("监督模式 · 逐次确认"))
        self.supervised.setVisible(not studio)
        if owner:
            self.supervised.setChecked(owner.supervised.isChecked())
            owner.supervised.toggled.connect(self.supervised.setChecked)
            self.supervised.toggled.connect(owner.supervised.setChecked)
        header = h(
            "<b>Analysis Studio</b>" if studio else "<b>WaveDAQ</b>   /   DT5740",
            self.status,
            self.supervised,
            button(ui_text("载入 Run"), self.choose),
            button(ui_text("导入 ROOT"), self.import_file),
        )
        self.guard_button = button(ui_text("核对设备状态"), self.review_devices)
        self.guard_button.hide()
        header.addWidget(self.guard_button)
        header.setStretch(1, 1)
        outer.addLayout(header)
        body = W.QHBoxLayout()
        outer.addLayout(body, 1)
        side = W.QWidget()
        side.setFixedWidth(330 if LANG == "en" else 290)
        left = W.QVBoxLayout(side)
        left.setContentsMargins(0, 0, 0, 0)
        scroll = W.QScrollArea()
        self.side = scroll
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(side.width() + 20)
        scroll.setWidget(side)
        body.addWidget(scroll)

        def box(name, *items):
            group = W.QGroupBox(name)
            arrange(W.QVBoxLayout(group), *items)
            left.addWidget(group)

        self.usb = spin(0, 0, 255)
        self.duration = spin(30, 1, 86400)
        self.target_events = spin(0, 0, 1000000000)
        self.idle_timeout_s = spin(0, 0, 86400)
        for field in (self.target_events, self.idle_timeout_s):
            field.setSpecialValueText(ui_text("不限"))
        self.group = spin(0, 0, 3)
        self.threshold = spin(0, 0, 4095)
        self.group.valueChanged.connect(self.current_threshold)
        if not studio:
            box(
                ui_text("CAEN DT5740   /   采集"),
                h(
                    "USB",
                    self.usb,
                    button(ui_text("连接"), lambda: self.do("connect", usb=self.usb.value())),
                    button(ui_text("断开"), lambda: self.do("disconnect")),
                ),
                h(ui_text("采集时长  s"), self.duration),
                h(ui_text("目标事件"), self.target_events),
                h(ui_text("空闲超时  s"), self.idle_timeout_s),
                h(
                    button(ui_text("开始存盘"), self.start_capture),
                    button(ui_text("停止"), lambda: self.do("stop")),
                ),
                h(
                    ui_text("组"),
                    self.group,
                ),
                h(
                    ui_text("阈值"),
                    self.threshold,
                    button(
                        ui_text("提交"),
                        lambda: self.do(
                            "configure", group=self.group.value(), threshold=self.threshold.value()
                        ),
                    ),
                ),
            )
        self.trace = W.QComboBox()
        self.trace.addItems(["raw_adc", "trace1", "trace2"])
        self.ch = spin(0, 0, 255)
        self.row = spin(0, 0, 0)
        self.pre = spin(128, 3)
        self.shaping = Shaping()
        self.rise, self.flat, self.tau = self.shaping.rise, self.shaping.flat, self.shaping.pz
        self.sign = W.QComboBox()
        self.sign.addItems([ui_text("正脉冲"), ui_text("负脉冲")])
        self.roi = W.QLineEdit()
        self.roi.setPlaceholderText(ui_text("峰区下限,上限 · 可留空"))
        self.channels = W.QLineEdit("0,1")
        self.cut = spin(25, 1)
        self.win = spin(6)
        self.live_pair = {}
        box(
            ui_text("波形与成形"),
            h(ui_text("通道"), self.ch, ui_text("行"), self.row),
            h(self.trace, self.sign),
            h(ui_text("基线（点）"), self.pre),
            self.shaping,
            self.roi,
            *(
                [h(button(ui_text("运行分析"), self.analyze), button(ui_text("梯形扫描"), self.optimize))]
                if studio
                else []
            ),
        )
        box(
            ui_text("多通道   /   同一触发 · 当前成形"),
            h(ui_text("通道"), self.channels),
            h(ui_text("阈值"), self.cut, ui_text("± 窗"), self.win),
            *(
                [h(button(ui_text("二维符合"), self.coincide), button(ui_text("串扰报告"), self.cross))]
                if studio
                else []
            ),
        )
        left.addStretch()
        self.tabs = W.QTabWidget()
        body.addWidget(self.tabs, 1)
        self.raw = plot("Input  /  sample")
        self.shaped = plot("PC trapezoid  /  sample")
        self.energy = plot("PC height  /  counts")
        self.noise = plot("Baseline PSD")
        dash = W.QWidget()
        grid = W.QGridLayout(dash)
        for i, p in enumerate([self.raw, self.shaped, self.energy, self.noise]):
            grid.addWidget(p, i // 2, i % 2)
        self.tabs.addTab(dash, ui_text("波形与能谱"))
        self.matrix = plot("Coincidence   /   A × B")
        self.delta = plot("Δt   /   samples")
        two = W.QWidget()
        arrange(W.QVBoxLayout(two), self.matrix, self.delta)
        self.tabs.addTab(two, ui_text("二维关联"))
        self.info = W.QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setPlainText(ui_text("设备未连接。型号、固件和设置均待读取。"))
        self.tabs.addTab(self.info, ui_text("设备与固件"))
        manage = W.QWidget()
        self.files = W.QListWidget()
        self.files.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.files.itemDoubleClicked.connect(lambda item: self.load(item.text()))
        arrange(
            W.QVBoxLayout(manage),
            ui_text("选择多个 Run 批处理，双击单个文件回放"),
            self.files,
            h(button(ui_text("添加文件"), self.choose), button(ui_text("分析所选 Run"), self.multiple)),
        )
        self.tabs.addTab(manage, ui_text("Run 与批处理"))
        self.result = W.QPlainTextEdit()
        self.result.setReadOnly(True)
        self.tabs.addTab(self.result, ui_text("分析与报告"))
        self.study = None
        if studio:
            self.tabs.setTabVisible(2, False)
            self.study = Study(self)
            self.waveform = Waveform(self)
            self.tabs.addTab(self.study, ui_text("离线实验"))
            self.tabs.addTab(self.waveform, ui_text("单波形"))
        else:
            self.tabs.setTabVisible(3, False)
            self.tabs.setTabVisible(4, False)
        self.tabs.currentChanged.connect(self.update_side)
        self.log = W.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(100)
        self.log.setMaximumHeight(84)
        self.foot = W.QLabel(ui_text("仅限本机 · 未连接"))
        self.foot.setTextFormat(C.Qt.PlainText)
        self.foot.setWordWrap(True)
        bottom = h(
            self.foot,
            button(ui_text("导出图件"), self.export),
            button(ui_text("打开报告"), self.open_report),
        )
        bottom.setStretch(0, 1)
        if not studio:
            bottom.itemAt(2).widget().hide()
        outer.addLayout(bottom)
        outer.addWidget(self.log)
        self.shaping.changed.connect(self.redraw)
        for widget in [self.ch, self.row, self.pre]:
            widget.valueChanged.connect(self.redraw)
        self.channels.textChanged.connect(self.clear_pair)
        for setting in (self.cut, self.win):
            setting.valueChanged.connect(self.clear_pair)
        for combo in [self.trace, self.sign]:
            combo.currentIndexChanged.connect(self.redraw)
        if not owner and not offline:
            try:
                self.bridge = Bridge()
            except OSError:
                if not studio:
                    raise
        self.monitor = None
        if studio:
            self.status.setText(ui_text("文件分析"))
        if offline:
            self.monitor = ThreadPoolExecutor(1)
            self.pending = None
            self.last_poll = 0
            self.last_events = []
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(180)
        if path:
            self.load(path)

    def review_devices(self):
        from .operation_review import review

        try:
            if self.owner:
                self.owner.canvas.tasks.review_devices()
            else:
                review(self, self.note)
        except Exception as exc:
            self.note(exc)

    def update_side(self):
        self.side.setVisible(self.tabs.currentIndex() < 5 or self.session.state["active"])

    def start_capture(self):
        return self.do(
            "start",
            seconds=self.duration.value(),
            target_events=self.target_events.value() or None,
            idle_timeout_s=self.idle_timeout_s.value() or None,
        )

    def note(self, text):
        if self.owner:
            return self.owner.note(text)
        self.log.appendPlainText(time.strftime("%H:%M:%S  ") + str(text))

    def do(self, action, **kw):
        try:
            return self.dispatch(dict(action=action, **kw), False)
        except Exception as e:
            self.note(e)

    def current_threshold(self):
        value = self.session.state.get("configuration", {}).get(f"g{self.group.value()}_threshold")
        self.threshold.setEnabled(value is not None)
        if value is not None:
            self.threshold.setValue(value)

    def dispatch(self, msg, remote=True):
        action = msg["action"]
        if (
            self.owner
            and (self.owner.busy or self.owner.canvas.task)
            and action not in ("status", "stop")
        ):
            raise RuntimeError(ui_text("请等待当前任务结束"))
        prefix = "AI · " if remote else ""
        if action == "show_wave" and not self.studio:
            self.showNormal()
            self.raise_()
            return {"displayed": True}
        if action == "display_analysis":
            return self.display_snapshot(msg["points"])
        if action == "output_directory":
            return {"directory": None}
        if action == "monitor":
            return dict(status=self.status.text(), events=self.log.toPlainText().splitlines()[-10:])
        if action == "show_canvas" and not self.studio:
            if self.busy:
                raise RuntimeError(ui_text("请等待设备操作确认"))
            from . import Desktop, present

            if self.owner is None:
                Desktop(existing=self)
            present(self.owner)
            return {"displayed": True}
        if self.studio and action not in ("notice", "status"):
            raise PermissionError(ui_text("离线分析不控制设备"))
        if action == "notice":
            text = msg.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                raise ValueError("invalid notice")
            self.note(prefix + " ".join(text.splitlines()))
            return {"displayed": True}
        s = self.session
        if self.owner and action in ("start", "configure"):
            if self.owner.space.run and self.owner.space.run["state"] != "running":
                raise PermissionError(ui_text("记录已暂停"))
            if self.owner.canvas.tasks.token:
                if remote:
                    raise PermissionError(ui_text("请通过授权画布节点操作"))
                self.owner.canvas.tasks.revoke()
        if action == "status":
            return s.status()
        if action == "board":
            return s.require().info()
        if action == "configuration":
            return s.refresh()["configuration"]
        if self.busy:
            raise RuntimeError(ui_text("操作确认中"))
        if action == "connect":
            result = s.connect(int(msg["usb"]))
            self.usb.setValue(int(msg["usb"]))
            self.current_threshold()
            self.info.setPlainText(json.dumps(result, indent=2, ensure_ascii=False))
            self.note(prefix + ui_text("已连接 · 只读"))
            self.tabs.setCurrentIndex(2)
            if self.owner:
                self.owner.canvas.sync()
            return result
        if action not in ("disconnect", "start", "stop", "configure"):
            raise ValueError("unknown action")
        if action == "stop" and not remote:
            self.note(ui_text("请求停止"))
            return s.stop()
        if action != "disconnect" and not self.supervised.isChecked():
            raise PermissionError(ui_text("请先选择监督模式"))
        if action == "disconnect" and remote and not self.supervised.isChecked():
            raise PermissionError(ui_text("监督模式未开启"))
        if not s.state["connected"]:
            raise RuntimeError(ui_text("未连接"))
        serial = s.state["board"]["serial"]
        if action != "stop":
            s.refresh()
        if action == "configure":
            old = s.state["configuration"].get(f"g{msg['group']}_threshold")
            if old is None:
                raise ValueError(ui_text("不支持写入此组"))
            msg["previous"] = old
        self.busy = True
        try:
            if (
                W.QMessageBox.question(
                    self,
                    ui_text("确认设备操作"),
                    prefix
                    + ui_text(
                        "序列号 {}   {}\n请确认设备空闲及当前设置。启动后读取现有缓冲，不清空。"
                    ).format(serial, asjson(msg)),
                    W.QMessageBox.Yes | W.QMessageBox.No,
                    W.QMessageBox.No,
                )
                != W.QMessageBox.Yes
            ):
                raise PermissionError(ui_text("操作已取消"))
        finally:
            self.busy = False
        s.supervised = self.supervised.isChecked()
        if action == "start":
            if self.job:
                raise RuntimeError(ui_text("等待离线任务结束"))
            self.duration.setValue(int(msg["seconds"]))
            self.target_events.setValue(int(msg.get("target_events") or 0))
            self.idle_timeout_s.setValue(int(msg.get("idle_timeout_s") or 0))
            result = s.start(
                int(msg["seconds"]),
                serial,
                target_events=msg.get("target_events"),
                idle_timeout_s=msg.get("idle_timeout_s"),
                topology=self.owner.canvas.snapshot()
                if self.owner and self.owner.canvas.graph.nodes
                else None,
            )
            self.begin_preview(result)
            if not self.studio:
                self.tabs.setCurrentIndex(0)
            self.note(prefix + ui_text("已请求开始采集"))
        elif action == "stop":
            result = s.stop()
            self.note(prefix + ui_text("请求停止"))
        elif action == "configure":
            result = s.threshold(int(msg["group"]), int(msg["threshold"]), serial)
            self.group.setValue(int(msg["group"]))
            self.current_threshold()
            self.note(prefix + ui_text("阈值已回读"))
            self.info.setPlainText(json.dumps(result, indent=2))
        else:
            s.close()
            if self.owner:
                self.owner.unbind_daq()
            result = s.status()
            self.note(prefix + ui_text("已断开"))
            self.info.setPlainText(ui_text("设备未连接"))
        return result

    def clear_pair(self, *args):
        self.live_pair = {}
        self.matrix.clear()
        self.delta.clear()
        self.matrix.setTitle("Coincidence   /   A × B")

    def begin_preview(self, state):
        serial = state.get("board", {}).get("serial")
        new_clock = self.path is not None or (
            self.capture_serial is not None and serial != self.capture_serial
        )
        self.capture_serial = serial
        self.capture_path = state["path"]
        self.path = None
        self.last = None
        self.last_preview = None
        self.samples.reset()
        self.shaping.set_source_clock(state, reset=new_clock)
        self.trace.clear()
        self.trace.addItems(["raw_adc", "trace1", "trace2"])
        if state.get("board", {}).get("firmware") == "DPP-QDC":
            self.trace.setCurrentText("trace1")
        for plot_widget in (self.raw, self.shaped, self.energy, self.noise):
            plot_widget.clear()
        self.clear_pair()
        self.energy.setTitle("PC height · sampled preview")
        self.foot.setText(ui_text("等待本次采集的预览数据"))

    def display_snapshot(self, points=0):
        state = self.session.status()
        if (
            self.studio
            or self.path
            or not state.get("active")
            or state.get("stage") != "running"
            or state.get("path") != self.capture_path
        ):
            return dict(available=False, reason=ui_text("没有正在显示的本次实时采集"))
        if self.session.frame_error:
            return dict(available=False, reason=self.session.frame_error)
        out = self.samples.snapshot(self.capture_path, points)
        if out["available"]:
            out.update(
                coincidence=matrix_summary(self.live_pair),
                raw_events=state.get("events"),
                event_unit=state.get("event_unit"),
                rows=state.get("rows"),
                clock_source="manual"
                if self.shaping.rate.text().strip() and out.get("dt_s")
                else "archive"
                if out.get("dt_s")
                else "unknown",
            )
        return out

    def poll_desktop(self):
        if self.pending and self.pending.done():
            try:
                info = self.pending.result()
                self.status.setText(ui_text("文件分析    /    ") + info["status"])
                events = info["events"]
                overlap = max(
                    k
                    for k in range(len(events) + 1)
                    if self.last_events[len(self.last_events) - k :] == events[:k]
                    and k <= len(self.last_events)
                )
                for line in events[overlap:]:
                    self.log.appendPlainText(line)
                self.last_events = events
            except (OSError, RuntimeError, ValueError, KeyError):
                self.status.setText(ui_text("文件分析    /    桌面未联动"))
            self.pending = None
        if self.pending is None and time.monotonic() - self.last_poll > 1:
            self.last_poll = time.monotonic()
            self.pending = self.monitor.submit(request, "monitor", ipc_timeout=1.5)

    def tick(self):
        if self.bridge:
            self.bridge.poll(self.dispatch)
        state = self.session.status()
        self.guard_button.setVisible(bool(state.get("unconfirmed")))
        if state.get("active") and state.get("stage") == "unknown":
            self.status.setText(ui_text("服务通信异常，采集状态未知，请现场核实"))
            self.foot.setText(str(state.get("error", "")))
            return
        if not self.studio:
            stamp = (
                state.get("connected"),
                state.get("usb"),
                state.get("configuration"),
                state.get("needs_reconnect"),
            )
            if getattr(self, "stamp", None) != stamp:
                self.stamp = stamp
                if state.get("connected"):
                    self.usb.setValue(state["usb"])
                    self.info.setPlainText(asjson(state))
                else:
                    self.info.setPlainText(ui_text("设备未连接"))
                self.current_threshold()
        if state.get("active"):
            if state.get("path") != self.capture_path:
                self.begin_preview(state)
            self.status.setText(
                ui_text("{}   ·   {} 行    {} MB/s").format(
                    state["stage"], f"{state['rows']:,}", f"{state.get('MBps', 0):.2f}"
                )
            )
            if self.last != state["stage"] and state["stage"] == "running":
                self.note(ui_text("开始采集 · ") + state["path"])
            self.session.frame()
            if self.session.frame_error:
                self.foot.setText(self.session.frame_error)
            if (
                self.session.preview
                and self.session.preview is not self.last_preview
                and self.session.frame_source == self.capture_path
            ):
                self.last_preview = self.session.preview
                self.preview()
        elif not self.studio:
            self.status.setText(
                "USB · " + str(state["board"]["serial"]) if state["connected"] else ui_text("设备未连接")
            )
            if state.get("stage") in ("stopped", "failed") and self.last != state["stage"]:
                self.note(
                    (ui_text("异常 · ") + state["error"])
                    if state["error"]
                    else ui_text("已停止 · ") + state["path"]
                )
                if not state["error"]:
                    self.addfile(state["path"])
        if state.get("unconfirmed") or state.get("guard_error"):
            self.status.setText(state.get("guard_error") or ui_text("上次操作未确认，请核实现场状态"))
        if state.get("active") or self.last != state.get("stage"):
            if self.owner:
                self.owner.canvas.sync()
        self.last = state.get("stage")
        if self.monitor:
            self.poll_desktop()
        elif self.studio:
            self.status.setText(ui_text("文件分析"))
        self.update_side()
        if self.study:
            self.study.poll()
        if self.job and self.job.done():
            job = self.job
            self.job = None
            try:
                self.finish(job.result())
            except Exception as e:
                if self.on_failure:
                    self.on_failure(e)
                self.note(e)
                self.foot.setText(ui_text("处理失败，见下方日志"))

    def submit(self, fn, done, failed=None):
        if self.job or self.session.state["active"] or self.busy:
            self.note(ui_text("请等待当前任务或采集结束"))
            return False
        self.foot.setText(ui_text("正在处理 …"))
        self.job = self.pool.submit(fn)
        self.finish = done
        self.on_failure = failed
        return True

    def params(self):
        return dict(
            pre=self.pre.value(),
            rise=self.rise.value(),
            flat=self.flat.value(),
            tau=self.tau.value(),
            sign=1 - 2 * self.sign.currentIndex(),
        )

    def display(self, records, live=False):
        k = self.trace.currentText()
        q = self.params()
        valid = [r for r in records if k in r and r["channel_id"] == self.ch.value()]
        if not valid:
            raise ValueError(ui_text("此行或数据块未找到所选通道与波形"))
        if live:
            valid.reverse()
        x = valid[0][k]
        overlay = [x]
        if "packet_event" in valid[0]:
            try:
                overlay_channels = self.ids()
            except ValueError:
                overlay_channels = []
            r0 = valid[0]
            overlay += [
                r[k]
                for r in records
                if k in r
                and r.get("packet_event") == r0["packet_event"]
                and r.get("packet") == r0.get("packet")
                and r["channel_id"] in overlay_channels
                and r["channel_id"] != self.ch.value()
            ]
        lines(self.raw, overlay)
        shaper = self.shaping.value()
        data = process(x, shaper, pre=q["pre"], sign=q["sign"])
        self.shaped.setTitle(shaper.label + "  /  sample")
        lines(self.shaped, [data["shaped"]])
        return valid

    def preview(self):
        try:
            q = self.params()
            k = self.trace.currentText()
            try:
                ids = self.ids()
            except ValueError:
                ids = []
            if k == "raw_adc" and len(ids) == 2:
                a, b = self.ids()
                by_event = {}
                for r in self.last_preview:
                    if "packet_event" in r and k in r:
                        by_event.setdefault((r.get("packet"), r["packet_event"]), {})[r["channel_id"]] = (
                            r[k]
                        )
                both = [x for x in by_event.values() if a != b and a in x and b in x]
                if both:
                    cfg = (
                        a,
                        b,
                        self.cut.value(),
                        self.win.value(),
                        tuple(q.values()),
                        self.shaping.value(),
                    )
                    if self.live_pair.get("cfg") != cfg:
                        self.live_pair = {"cfg": cfg}
                    chunk = pair(
                        [x[a] for x in both],
                        [x[b] for x in both],
                        threshold=cfg[2],
                        window=cfg[3],
                        shaper=cfg[-1],
                        **q,
                    )
                    for key in ("a", "b", "dt"):
                        self.live_pair[key] = np.concatenate([self.live_pair.get(key, []), chunk[key]])[
                            -10000:
                        ]
                    self.show_pair(
                        dict(
                            **self.live_pair,
                            paired=len(self.live_pair["dt"]),
                            coincident=len(self.live_pair["a"]),
                        ),
                        False,
                    )
            has_wave = any(k in r and r["channel_id"] == self.ch.value() for r in self.last_preview)
            if has_wave:
                self.display(self.last_preview, live=True)
            if not self.samples.add(
                self.capture_path,
                self.session.seq,
                self.last_preview,
                self.ch.value(),
                k,
                q["pre"],
                q["sign"],
                self.shaping.value() if has_wave else None,
            ):
                self.foot.setText(ui_text("当前抽样块没有新选中记录，保留之前的抽样统计"))
                return
            if not has_wave:
                self.raw.clear()
                self.shaped.clear()
            self.energy.setTitle(
                "PC height · sampled preview" if has_wave else "QDC charge · sampled preview"
            )
            self.hist(self.samples.heights)
            self.foot.setText(
                ui_text("实时抽样预览 · 当前保留 {} 条 · 上限 10,000 条，未做有效事件筛选").format(
                    f"{len(self.samples.heights):,}"
                )
            )
        except Exception as e:
            self.samples.reset()
            self.clear_pair()
            self.raw.clear()
            self.shaped.clear()
            self.energy.clear()
            self.foot.setText(str(e))

    def hist(self, v):
        n, b = np.histogram(v, bins=160)
        self.energy.clear()
        self.energy.plot(b, n, stepMode="center", fillLevel=0, brush="#caeee9", pen="#167c76")

    def redraw(self, *args):
        self.samples.reset()
        self.clear_pair()
        if not self.path:
            if self.last_preview:
                self.raw.clear()
                self.foot.setText(ui_text("参数已更改，等待下一批抽样记录"))
                self.shaped.clear()
                self.energy.clear()
            return
        if self.trace.currentText() in ("energy", "charge"):
            self.raw.clear()
            self.shaped.clear()
            self.foot.setText(ui_text("标量谱 · 运行分析可按通道及峰区拟合"))
            return
        self.raw.clear()
        try:
            with h5py.File(self.path, "r") as f:
                j = self.row.value()
                data = rows(f, j, j + 1)
                if not data:
                    raise ValueError(ui_text("空文件"))
                if "packet_event" in data[0]:
                    data = rows(f, max(0, j - 31), j + 32)
                    data = [
                        r
                        for r in data
                        if (r["packet"], r["packet_event"])
                        == (f["events/packet"][j], f["events/packet_event"][j])
                    ]
                self.display(data)
                self.foot.setText(str(self.path))
        except Exception as e:
            self.foot.setText(str(e))
            self.shaped.clear()

    def addfile(self, path):
        if not self.files.findItems(str(path), C.Qt.MatchExactly):
            self.files.addItem(str(path))

    def load(self, path):
        try:
            if self.job:
                raise RuntimeError(ui_text("请等待当前离线任务结束再切换 Run"))
            if self.session.state["active"]:
                raise RuntimeError(ui_text("采集中，请稍后回放"))
            item = inspect(path)
            self.path = None
            self.last_preview = None
            self.capture_path = None
            self.samples.reset()
            self.shaping.set_source_clock(item["metadata"])
            self.addfile(path)
            self.trace.clear()
            self.trace.addItems(item["traces"])
            self.trace.addItems([k for k in ("energy", "charge") if k in item["fields"]])
            self.row.setRange(0, max(0, item["rows"] - 1))
            self.row.setValue(0)
            self.energy.clear()
            self.noise.clear()
            with h5py.File(path, "r") as f:
                if item["rows"]:
                    self.ch.setValue(int(f["events/channel_id"][0]))
                for k in ("energy", "charge"):
                    if k in f["events"]:
                        self.hist(f["events"][k][: min(item["rows"], 100000)])
                        self.energy.setTitle("Recorded " + k + " · preview, all channels")
                        break
            self.path = path
            if self.study:
                self.study.source.setText(str(path))
                self.waveform.source.setText(str(path))
                self.waveform.trace.setText(self.trace.currentText())
                self.waveform.row.setValue(0)
                self.waveform.shaping.set_source_clock(item["metadata"])
            self.redraw()
            self.tabs.setCurrentIndex(0)
            self.note(ui_text("已载入 {} 行 · {}").format(f"{item['rows']:,}", item["traces"]))
        except Exception as e:
            self.note(e)

    def choose(self):
        names = W.QFileDialog.getOpenFileNames(self, ui_text("选择 Run"), "", "HDF5 (*.h5 *.hdf5)")[0]
        for path in names:
            self.addfile(path)
        if names:
            self.load(names[0])

    def import_file(self):
        path = W.QFileDialog.getOpenFileName(self, "CoMPASS Data_R", "", "ROOT (*.root)")[0]
        if path:
            n, ok = W.QInputDialog.getInt(
                self, ui_text("导入"), ui_text("记录数上限，0 为全部"), 4096, 0, 100000000
            )
            if ok:
                self.submit(lambda: import_root(path, self.session.root, n or None), self.load)

    def ids(self):
        return [int(c) for c in self.channels.text().split(",")]

    def analyze(self):
        self.process([self.path] if self.path else [])

    def multiple(self):
        self.process([x.text() for x in self.files.selectedItems()])

    def process(self, paths):
        try:
            if not paths:
                raise ValueError(ui_text("请先选择文件"))
            roi = [float(x) for x in self.roi.text().split(",")] if self.roi.text() else None
            if roi and (len(roi) != 2 or roi[0] >= roi[1]):
                raise ValueError(ui_text("ROI 参数错误"))
            opts = dict(
                channel=self.ch.value(),
                trace=self.trace.currentText(),
                roi=roi,
                bins=64 if roi else 256,
                pre=self.pre.value(),
                sign=1 - 2 * self.sign.currentIndex(),
            )
            if opts["trace"] not in ("energy", "charge"):
                opts.update(shaper=self.shaping.spec(), sample_rate_hz=self.shaping.sample_rate_hz())
            self.submit(lambda: batch(paths, **opts), self.show_result)
        except Exception as e:
            self.note(e)

    def show_result(self, out):
        self.result.setPlainText(json.dumps(json.loads(asjson(out)), indent=2, ensure_ascii=False))
        items = out.get("results", [out])
        item = next((v for v in items if v.get("data")), items[0])
        self.report_path = (
            (out.get("report") if len(items) > 1 else item.get("report"))
            or out.get("report")
            or out.get("path")
            or out.get("index")
        )
        self.foot.setText(str(self.report_path))
        self.tabs.setCurrentIndex(4)
        if item.get("data"):
            with h5py.File(item["data"], "r") as f:
                g = f["analysis"]
                sp = g["spectra"]
                self.energy.clear()
                self.energy.setTitle(
                    "Recorded · offline"
                    if "recorded" in item
                    else item.get("shaping", {}).get("method", "PC") + " · offline"
                )
                self.energy.plot(sp["centers"][:], sp["counts"][:], pen="#007e76")
                if "fit_x" in sp:
                    self.energy.plot(sp["fit_x"][:], sp["fit_y"][:], pen="#da6a2a")
                self.noise.clear()
                if "psd" in g:
                    self.noise.plot(g["psd_frequency"][:], g["psd"][:], pen="#4264a0")

    def optimize(self):
        try:
            roi = [float(x) for x in self.roi.text().split(",")]
            path = self.path
            ch = self.ch.value()
            k = self.trace.currentText()
            pre = self.pre.value()
            sg = self.params()["sign"]
            self.submit(lambda: scan(path, roi, ch, k, pre, sg), self.show_result)
        except Exception:
            self.note(ui_text("请先指定有效峰区"))

    def cross(self):
        try:
            p = self.path
            ids = self.ids()
            pre = self.pre.value()
            self.submit(lambda: crosstalk(p, ids, pre=pre), self.show_result)
        except Exception as e:
            self.note(e)

    def coincide(self):
        try:
            if self.session.state["active"]:
                self.tabs.setCurrentIndex(1)
                return
            a, b = self.ids()
            p = self.path
            opts = dict(
                threshold=self.cut.value(),
                window=self.win.value(),
                shaper=self.shaping.value(),
                **self.params(),
            )
            self.submit(lambda: correlation(p, a, b, **opts), self.show_pair)
        except Exception as e:
            self.note(e)

    def show_pair(self, out, focus=True):
        self.matrix.clear()
        self.delta.clear()
        y, x = np.histogram(out["dt"], bins=100)
        self.delta.plot(x, y, stepMode="center", pen="#007e76")
        v, e, f = np.histogram2d(out["a"], out["b"], bins=128)
        im = pg.ImageItem(np.log1p(v), axisOrder="col-major")
        im.setColorMap(pg.colormap.get("viridis"))
        im.setRect(C.QRectF(e[0], f[0], np.ptp(e), np.ptp(f)))
        self.matrix.addItem(im)
        self.matrix.setTitle(
            ui_text("双命中 {} · 符合 {}   /   ").format(out["paired"], out["coincident"])
            + (ui_text("前 256 组以内") if focus else ui_text("实时抽样 · 分别保留最近 10000 条"))
        )
        if focus:
            self.tabs.setCurrentIndex(1)
            self.foot.setText(ui_text("双命中 {} · 符合 {}").format(out["paired"], out["coincident"]))

    def export(self):
        name = W.QFileDialog.getSaveFileName(self, ui_text("导出图件"), "analysis.png", "PNG (*.png)")[0]
        if name:
            self.tabs.currentWidget().grab().save(name)

    def open_report(self):
        if self.report_path:
            G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(self.report_path))

    def closeEvent(self, e):
        if self.owner:
            e.accept()
            return
        if self.session.state["active"] or self.job or self.busy:
            e.ignore()
            self.note(ui_text("请先停止采集并等待处理结束"))
            return

        try:
            if self.studio:
                self.session.close()
        except Exception as exc:
            self.note(exc)
            e.ignore()
            return
        self.timer.stop()
        if self.monitor:
            self.monitor.shutdown(wait=False, cancel_futures=True)
        self.pool.shutdown()
        if self.bridge:
            self.bridge.close()
        e.accept()
