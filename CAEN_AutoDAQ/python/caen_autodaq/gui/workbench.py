"""Qt views over the same file-only workflows as the CLI."""

import json
import os
import threading
from concurrent.futures import CancelledError
from functools import partial
from pathlib import Path
from queue import Empty, SimpleQueue

import h5py
import numpy as np
import pyqtgraph as pg
from labflow import Shaper
from labflow.campaign import Campaign, execute, preflight
from labflow.inputs import measure
from labflow.protocol import Protocol
from labflow.waveform import DEFAULT_SHAPING_US, physical_label, recorded_period, sample_period
from PySide6 import QtCore as C
from PySide6 import QtGui as G
from PySide6 import QtWidgets as W

from .i18n import ui_text


def action(label, callback, primary=False):
    b = W.QPushButton(label)
    b.clicked.connect(lambda: callback())
    if primary:
        b.setObjectName("primary")
    return b


def label(text="", metric=False):
    widget = W.QLabel(text)
    widget.setTextFormat(C.Qt.PlainText)
    widget.setWordWrap(True)
    widget.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
    if metric:
        widget.setObjectName("metric")
    return widget


def pick(layout, caption, hint, extensions="*.h5 *.hdf5"):
    edit = W.QLineEdit()
    edit.setPlaceholderText(hint)
    edit.setClearButtonEnabled(True)

    def choose():
        path, _ = W.QFileDialog.getOpenFileName(edit, caption, "", f"Data ({extensions})")
        if path:
            edit.setText(path)

    row = W.QHBoxLayout()
    row.addWidget(label(caption))
    row.addWidget(edit, 1)
    edit.browse = action(ui_text("浏览"), choose)
    row.addWidget(edit.browse)
    layout.addLayout(row)
    return edit


def number(value, lo=0, hi=1000000):
    s = W.QSpinBox()
    s.setRange(lo, hi)
    s.setValue(value)
    s.setKeyboardTracking(False)
    return s


def microseconds(value, zero=None):
    field = W.QDoubleSpinBox()
    field.setDecimals(5)
    field.setRange(0 if zero else 0.00001, 1e6)
    field.setSingleStep(0.05)
    field.setKeyboardTracking(False)
    field.setValue(value)
    field.setSuffix(" μs")
    if zero:
        field.setSpecialValueText(zero)
    return field


class Shaping(W.QWidget):
    changed = C.Signal()

    def __init__(self, dt_input=None):
        super().__init__()
        self.source_dt = None
        self.dt_input = dt_input
        grid = W.QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(4)
        self.kind = W.QComboBox()
        self.kind.addItems([ui_text("梯形"), "CR(PZ) – RC^m"])
        self.mode = W.QComboBox()
        self.mode.addItems(["μs", ui_text("采样点")])
        top = W.QHBoxLayout()
        top.addWidget(self.kind, 1)
        top.addWidget(self.mode)
        grid.addLayout(top, 0, 0, 1, 2)
        self.order = number(4, 1, 16)
        self.cr, self.rc = number(32, 1), number(16, 1)
        self.rise, self.flat = number(32, 1), number(12)
        self.pz = number(0)
        self.pz.setSpecialValueText(ui_text("禁用"))
        self.rate = W.QLineEdit()
        self.rate.setClearButtonEnabled(True)
        self.rate.setToolTip(ui_text("有效采样率，单位 MS/s。留空使用文件时间轴或元数据。"))
        self.rc_us = microseconds(DEFAULT_SHAPING_US)
        self.cr_us = microseconds(0, ui_text("跟随 τ"))
        self.cr_us.setToolTip(ui_text("默认等于每级 RC 的时间常数。设为 0 恢复跟随。"))
        self.pz_us = microseconds(0, ui_text("禁用"))
        self.equivalent = label()
        self.rows = [
            (ui_text("上升（点）"), self.rise, ("trap",)),
            (ui_text("平顶（点）"), self.flat, ("trap",)),
            (ui_text("采样率 MS/s"), self.rate, ("us",)),
            (ui_text("成形 τ · RC"), self.rc_us, ("us",)),
            ("CR", self.cr_us, ("us",)),
            (ui_text("CR（点）"), self.cr, ("samples",)),
            (ui_text("RC（点）"), self.rc, ("samples",)),
            (ui_text("阶数 m"), self.order, ("us", "samples")),
            (ui_text("PZ（点）"), self.pz, ("trap", "samples")),
            ("PZ", self.pz_us, ("us",)),
        ]
        for i, (title, field, _) in enumerate(self.rows, 1):
            grid.addWidget(W.QLabel(title), i, 0)
            grid.addWidget(field, i, 1)
            signal = field.textChanged if field is self.rate else field.valueChanged
            signal.connect(self.refresh)
        grid.addWidget(self.equivalent, len(self.rows) + 1, 0, 1, 2)
        self.kind.currentIndexChanged.connect(self.switch)
        self.mode.currentIndexChanged.connect(self.switch)
        if self.dt_input is not None:
            self.dt_input.textChanged.connect(self.refresh)
        self.set_source_clock({})
        self.switch()

    @property
    def units(self):
        if not self.kind.currentIndex():
            return "trap"
        return "samples" if self.mode.currentIndex() else "us"

    def switch(self):
        self.mode.setVisible(self.units != "trap")
        for i, (_, field, modes) in enumerate(self.rows, 1):
            self.layout().itemAtPosition(i, 0).widget().setVisible(self.units in modes)
            field.setVisible(self.units in modes)
        self.equivalent.setVisible(self.units == "us")
        self.refresh()

    def set_source_clock(self, metadata, reset=True):
        self.source_dt = recorded_period(metadata)
        if reset:
            self.rate.clear()
            if self.dt_input is not None:
                self.dt_input.clear()
        self.rate.setPlaceholderText(
            ui_text("{}（文件）").format(f"{1e-06 / self.source_dt:.9g}")
            if self.source_dt
            else ui_text("留空从文件读取")
            if self.dt_input is not None
            else ui_text("请输入采样率")
        )
        self.refresh()

    def sample_rate_hz(self):
        text = self.rate.text().strip()
        if not text or self.units != "us":
            return None
        try:
            return float(text) * 1e6
        except ValueError as e:
            raise ValueError(ui_text("采样率请填写正数，单位 MS/s")) from e

    def period(self):
        text = self.dt_input.text().strip() if self.dt_input is not None else ""
        manual = sample_period(dt_s=float(text) if text else None, sample_rate_hz=self.sample_rate_hz())
        return recorded_period({"dt_s": self.source_dt}, manual)

    def refresh(self):
        if self.units == "us":
            try:
                dt = self.period()
                if dt:
                    shaper = self.value()
                    points = f"RC {shaper.rc:.8g} · CR {shaper.cr:.8g}"
                    if shaper.pz:
                        points += f" · PZ {shaper.pz:.8g}"
                    tip = ui_text("{} MS/s\u3000·\u3000{} ns/点\n{} 点").format(
                        f"{1e-06 / dt:.9g}", f"{dt * 1000000000.0:.8g}", points
                    )
                elif self.dt_input is not None:
                    tip = ui_text("测量时读取文件时基。未知时请填写采样率或切换采样点。")
                else:
                    tip = ui_text("请填写采样率或切换采样点。")
            except ValueError as exc:
                tip = str(exc)
            self.equivalent.setText(tip)
        self.changed.emit()

    def spec(self):
        if self.units == "us":
            return dict(
                kind="crrc",
                order=self.order.value(),
                shaping_us=self.rc_us.value(),
                cr_us=self.cr_us.value() or self.rc_us.value(),
                pz_us=self.pz_us.value() or None,
            )
        pz = self.pz.value() or None
        if self.units == "samples":
            return dict(
                kind="crrc", order=self.order.value(), cr=self.cr.value(), rc=self.rc.value(), pz=pz
            )
        return dict(kind="trapezoid", rise=self.rise.value(), flat=self.flat.value(), pz=pz)

    def value(self):
        if self.units == "us":
            dt = self.period()
            if dt is None:
                raise ValueError(ui_text("CR-RC 按 μs 成形需要采样率，请输入 MS/s 或切换采样点。"))
            return Shaper.parse(self.spec(), dt_s=dt)
        return Shaper.parse(self.spec())


class Waveform(W.QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        layout = W.QHBoxLayout(self)
        self.inputs = W.QGroupBox(ui_text("波形来源   /   CSV · HDF5"))
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.inputs)
        scroll.setFixedWidth(375)
        scroll.setFrameShape(W.QFrame.NoFrame)
        layout.addWidget(scroll)
        form = W.QVBoxLayout(self.inputs)
        form.setSpacing(4)
        self.source = pick(form, ui_text("文件"), ui_text("单条波形或波形矩阵"), "*.csv *.h5 *.hdf5")
        fields = W.QFormLayout()
        fields.setVerticalSpacing(3)
        form.addLayout(fields)
        self.trace = W.QLineEdit("volts")
        self.time = W.QLineEdit("seconds")
        self.unit = W.QLineEdit()
        self.unit.setPlaceholderText(ui_text("留空使用文件信息"))
        self.dt = W.QLineEdit()
        self.dt.setPlaceholderText(ui_text("可留空或改填下方采样率"))
        self.row = number(0, 0, 2147483647)
        self.pre = number(128, 3)
        self.sign = W.QComboBox()
        self.sign.addItems([ui_text("正脉冲"), ui_text("负脉冲")])
        for name, field in [
            (ui_text("信号列 / 数据集"), self.trace),
            (ui_text("时间列 (s)"), self.time),
            (ui_text("采样间隔 (s)"), self.dt),
            (ui_text("信号单位"), self.unit),
            (ui_text("行号 (从 0 起)"), self.row),
            (ui_text("基线点数"), self.pre),
            (ui_text("极性"), self.sign),
        ]:
            fields.addRow(name, field)
        self.shaping = Shaping(self.dt)
        self.shaping.kind.setCurrentIndex(1)
        self.source.textChanged.connect(lambda: self.shaping.set_source_clock({}))
        for edit in (self.trace, self.time):
            edit.textChanged.connect(lambda: self.shaping.set_source_clock({}, reset=False))
        form.addWidget(self.shaping)
        form.addStretch()
        form.addWidget(action(ui_text("测量并保存"), self.start, True))
        out = W.QVBoxLayout()
        layout.addLayout(out, 1)
        self.stats = label(ui_text("等待测量"), True)
        self.details = label(ui_text("CSV 需要时间与信号列。若使用采样序号，时间列请填 sample。"))
        out.addWidget(self.stats)
        out.addWidget(self.details)
        self.raw, self.shaped = pg.PlotWidget(background="w"), pg.PlotWidget(background="w")
        for p in [self.raw, self.shaped]:
            p.showGrid(x=True, y=True, alpha=0.16)
            out.addWidget(p, 1)
        self.shaped.setXLink(self.raw)
        self.open = action(
            ui_text("查看输出目录"), lambda: G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(self.folder))
        )
        self.open.setEnabled(False)
        out.addWidget(self.open)

    def start(self):
        try:
            path = Path(self.source.text().strip()).expanduser()
            if not path.is_file():
                raise ValueError(ui_text("请选择 CSV 或 HDF5 文件"))
            self.shaping.period()
            job = partial(
                measure,
                path,
                shaper=self.shaping.spec(),
                sample_rate_hz=self.shaping.sample_rate_hz(),
                pre=self.pre.value(),
                sign=1 - 2 * self.sign.currentIndex(),
                trace=self.trace.text().strip(),
                row=self.row.value(),
                time_column=self.time.text().strip(),
                unit=self.unit.text().strip() or None,
                dt_s=float(self.dt.text()) if self.dt.text().strip() else None,
            )
            if self.host.submit(job, self.finish, self.failed):
                self.inputs.setEnabled(False)
                self.open.setEnabled(False)
                self.raw.clear()
                self.shaped.clear()
                self.stats.setText(ui_text("正在测量…"))
                self.details.setText(str(path))
        except Exception as exc:
            self.failed(exc)
            self.host.note(exc)

    def failed(self, exc):
        self.inputs.setEnabled(True)
        self.open.setEnabled(False)
        self.raw.clear()
        self.shaped.clear()
        self.stats.setText(ui_text("测量失败"))
        self.details.setText(str(exc)[:240])

    def finish(self, result):
        self.inputs.setEnabled(True)
        folder = Path(result["output"]).resolve()
        self.folder = str(folder)
        self.open.setEnabled(True)
        ix = np.arange(result["points"])
        dt = result["dt_s"]
        if dt is not None:
            ix = (result.get("time_origin_s", 0) + dt * ix) * 1e6
            if result.get("timebase_source") in ("archive", "HDF5", "time_axis"):
                self.shaping.set_source_clock(result, reset=False)
        peak = int(result["peak_index"])
        edge = result["leading_edge_samples"]
        timing = ui_text("  ·  上升 {} 点").format(f"{edge['rise']:.2f}") if edge else ""
        self.stats.setText(
            ui_text("峰高 {}  ·  峰位 {}  ·  基线 {}  ·  RMS {}").format(
                f"{result['height']:.5g}", peak, f"{result['baseline']:.5g}", f"{result['rms']:.4g}"
            )
            + timing
        )
        shaper = Shaper.parse(result["shaper"])
        method = physical_label(result["shaper_us"]) if result["shaper_us"] else shaper.label
        self.details.setText(
            f"{Path(result['path']).name}   /   {result['trace']} [{result['row']}]   ·   {method}   ·   {result['unit']}"
        )
        with h5py.File(folder / "waveform.h5", "r") as archive:
            for plot, key, title, color in [
                (self.raw, "input", "Input", "#00786e"),
                (self.shaped, "analysis/shaped", method, "#b45328"),
            ]:
                plot.setTitle(title, color="#173550")
                plot.plot(ix, archive[key][:], pen=pg.mkPen(color, width=1.25), autoDownsample=True)
                plot.addItem(
                    pg.LinearRegionItem(
                        [ix[0], ix[result["pre"] - 1]], movable=False, brush="#8bd5c638", pen=None
                    )
                )
                plot.setLabel("bottom", "Time (μs)" if dt else "Sample")
                plot.enableAutoRange()
        self.shaped.plot([ix[peak]], [result["height"]], symbol="o", symbolBrush="#b45328")
        self.host.report_path = str(folder / "waveform.png")
        self.host.foot.setText(self.folder)


class Study(W.QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.progress = SimpleQueue()
        layout = W.QHBoxLayout(self)
        self.inputs = W.QGroupBox(ui_text("实验协议   /   运行前核对数据来源、极性和峰区"))
        layout.addWidget(self.inputs, 5)
        form = W.QVBoxLayout(self.inputs)
        self.source = pick(form, ui_text("输入"), ui_text("已关闭的 Run 归档"))
        self.validation = pick(form, ui_text("验证"), ui_text("可选，留空则在输入中分段"))
        row = W.QHBoxLayout()
        form.addLayout(row)
        self.name = label()
        row.addWidget(self.name, 1)
        row.addWidget(action(ui_text("载入 JSON"), self.choose))
        self.editor = W.QPlainTextEdit()
        self.editor.setLineWrapMode(W.QPlainTextEdit.NoWrap)
        self.editor.setPlaceholderText(ui_text("载入或粘贴实验协议 JSON，可直接修改"))
        self.editor.setStyleSheet("font:13px 'DejaVu Sans Mono'")
        form.addWidget(self.editor, 1)
        self.plan = label()
        form.addWidget(self.plan)
        operations = W.QVBoxLayout()
        layout.addLayout(operations, 6)
        run = W.QGroupBox(ui_text("离线实验   /   不操作设备"))
        operations.addWidget(run)
        controls = W.QVBoxLayout(run)
        self.status = label(ui_text("等待启动"), True)
        controls.addWidget(self.status)
        self.bar = W.QProgressBar()
        self.bar.setValue(0)
        controls.addWidget(self.bar)
        row = W.QHBoxLayout()
        controls.addLayout(row)
        self.launch = action(ui_text("运行实验"), self.start, True)
        self.stop = action(ui_text("取消"), self.cancel)
        self.stop.setEnabled(False)
        row.addWidget(self.launch, 1)
        self.history = action(ui_text("复核历史实验"), self.history_dialog)
        row.addWidget(self.history)
        row.addWidget(self.stop)
        result = W.QGroupBox(ui_text("实验记录"))
        operations.addWidget(result, 1)
        summary = W.QVBoxLayout(result)
        self.outcome = label(ui_text("先在训练段筛选配置，再用独立留出段或单独的验证归档检验结果。"))
        summary.addWidget(self.outcome)
        self.log = W.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(200)
        summary.addWidget(self.log, 1)
        self.open = action(
            ui_text("打开本次实验报告"),
            lambda: G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(self.report)),
        )
        self.open.setEnabled(False)
        buttons = W.QGridLayout()
        summary.addLayout(buttons)
        buttons.addWidget(self.open, 0, 0)
        self.pulse = action(ui_text("前沿与关联"), self.review)
        self.pulse.setEnabled(False)
        buttons.addWidget(self.pulse, 0, 1)
        self.next_run = action(ui_text("后段复验"), lambda: self.repeat(True))
        self.other_run = action(ui_text("另选归档复验"), lambda: self.repeat(False))
        for col, btn in enumerate((self.next_run, self.other_run)):
            btn.setEnabled(False)
            buttons.addWidget(btn, 1, col)
        self.editor.textChanged.connect(self.update_plan)
        root = Path(os.environ.get("AUTODAQ_PROJECT", Path(__file__).resolve().parents[3]))
        self.load(root / "configs/lu-study.json")

    def choose(self):
        filename, _ = W.QFileDialog.getOpenFileName(self, ui_text("实验协议"), "", "JSON (*.json)")
        if filename:
            self.load(Path(filename))

    def load(self, path):
        try:
            self.editor.setPlainText(path.read_text(encoding="utf-8"))
            self.name.setText(path.name + ui_text("   ·   可编辑"))
        except OSError as exc:
            self.plan.setText(str(exc))

    def parse_plan(self):
        text = self.editor.toPlainText()
        content = json.loads(text)
        if isinstance(content, dict) and "training" in content:
            plan = Campaign.model_validate_json(text)
            if preflight(plan)["live"]:
                raise ValueError(ui_text("此处只接受文件计划，实机实验需在受监督的本地终端运行"))
            return plan.protocol, plan
        return Protocol.model_validate_json(text), None

    def update_plan(self):
        try:
            p, plan = self.parse_plan()
            for field in (self.source, self.validation):
                field.setEnabled(plan is None)
                field.browse.setEnabled(plan is None)
            intro = (
                ui_text("使用计划内文件 · {} · 路径以 JSON 为准\n").format(plan.training.kind)
                if plan
                else ""
            )
            self.plan.setText(
                intro
                + ui_text(
                    "训练 {} 行   ·   间隔 {} 行   ·   验证 {} 行\n目标 {} 条有效记录   ·   {} 组候选   ·   ROI {} – {}"
                ).format(
                    f"{p.train_rows:,}",
                    f"{p.gap_rows:,}",
                    f"{p.validation_rows:,}",
                    f"{p.target:,}",
                    len(p.candidates),
                    f"{p.roi[0]:g}",
                    f"{p.roi[1]:g}",
                )
            )
            self.launch.setEnabled(True)
        except Exception as exc:
            self.plan.setText(str(exc)[:150])
            self.launch.setEnabled(False)

    def start(self):
        try:
            from labflow.study import run_study

            protocol, plan = self.parse_plan()
            if plan is not None:
                self.submit(partial(execute, plan), protocol.name)
                return
            source = Path(self.source.text().strip()).expanduser()
            other = self.validation.text().strip()
            validation = Path(other).expanduser() if other else None
            if not source.is_file() or validation and not validation.is_file():
                raise ValueError(ui_text("请选择有效的输入和验证归档"))
            job = partial(run_study, source, protocol, validation_path=validation)
            self.submit(job, ui_text("{}   ·   目标 {}").format(protocol.name, f"{protocol.target:,}"))
        except Exception as exc:
            self.host.note(exc)

    def history_dialog(self):
        folder = W.QFileDialog.getExistingDirectory(
            self, ui_text("选择含 manifest.json 的实验目录"), "results"
        )
        if folder:
            self.load_study(folder)

    def load_study(self, folder):
        from labflow.audit import audit

        def load(cancel, notify):
            path = Path(folder).resolve()
            notify(dict(stage="audit", message=ui_text("核对原始归档、统计和文件清单"), done=0, total=0))
            check = audit(path)
            if cancel.is_set():
                raise CancelledError()
            s = json.loads((path / "summary.json").read_text())
            return dict(
                **check,
                report=str(path / "report.html"),
                decision=s["decision"],
                chosen=s.get("chosen"),
                comparison=s.get("comparison"),
                history=s,
            )

        self.submit(load, ui_text("正在复核已完成实验"))

    def review(self):
        from labflow.pulses import review

        self.submit(
            partial(review, self.current_study), ui_text("提取前沿并对齐，保留原事件编号"), pulse=True
        )

    def repeat(self, later):
        from labflow.replication import replicate

        path = None
        if not later:
            path, _ = W.QFileDialog.getOpenFileName(
                self, ui_text("选择新的验证归档"), "", "HDF5 (*.h5 *.hdf5)"
            )
            if not path:
                return
        self.submit(
            partial(replicate, self.parent_study, validation_path=path, later=later),
            ui_text("锁定原实验设置，核对两次验证数据是否重叠"),
            repeat=True,
        )

    def submit(self, job, title, repeat=False, pulse=False):
        token = threading.Event()
        if self.host.submit(
            partial(job, cancel=token, notify=self.progress.put), self.finish, self.failed
        ):
            self.repeating = repeat
            self.reviewing = pulse
            self.can_repeat = (self.next_run.isEnabled(), self.other_run.isEnabled())
            self.history.setEnabled(False)
            self.pulse.setEnabled(False)
            self.token = token
            self.inputs.setEnabled(False)
            self.open.setEnabled(False)
            self.next_run.setEnabled(False)
            self.other_run.setEnabled(False)
            self.launch.setEnabled(False)
            self.stop.setEnabled(True)
            self.bar.setRange(0, 0)
            self.log.clear()
            self.outcome.setText(title)
            self.status.setText(ui_text("正在启动…"))

    def cancel(self):
        self.token.set()
        self.stop.setEnabled(False)
        self.status.setText(ui_text("正在取消…"))

    def poll(self):
        while True:
            try:
                item = self.progress.get_nowait()
            except Empty:
                return
            self.log.appendPlainText(f"{item['stage']}   ·   {item['message']}")
            if not self.token.is_set():
                self.status.setText(item["stage"])
                self.bar.setRange(0, item["total"])
                self.bar.setValue(item["done"])

    def reset(self):
        self.poll()
        self.inputs.setEnabled(True)
        self.history.setEnabled(True)
        self.update_plan()
        self.stop.setEnabled(False)
        self.bar.setRange(0, 100)

    def failed(self, exc):
        self.reset()
        if self.repeating or self.reviewing:
            self.open.setEnabled(True)
            self.restore_actions()
        self.bar.setValue(0)
        self.status.setText(ui_text("已取消") if self.token.is_set() else ui_text("实验失败"))
        self.log.appendPlainText(str(exc))

    def restore_actions(self):
        self.next_run.setEnabled(self.can_repeat[0])
        self.other_run.setEnabled(self.can_repeat[1])
        self.pulse.setEnabled(True)

    def finish(self, result):
        self.reset()
        self.bar.setValue(100)
        if self.reviewing:
            self.restore_actions()
            self.open.setEnabled(True)
            self.status.setText(
                ui_text("前沿可测 {} / {}\u3000·\u3000已对齐 {}").format(
                    f"{result['timed']:,}", f"{result['valid']:,}", f"{result['aligned']:,}"
                )
            )
            stats = result["rise_samples"]
            self.outcome.setText(
                (
                    ui_text("参考峰区上升时间中位数 {} 点").format(f"{stats['median']:.3f}")
                    if stats
                    else ui_text("无可测前沿")
                )
                + ui_text("\u3000·\u3000共同峰区 {} 条\n下方打开原实验报告，右下角打开前沿报告。").format(
                    f"{result['roi_both']:,}"
                )
            )
            self.log.appendPlainText(result["report"])
            self.host.report_path = result["report"]
            self.host.foot.setText(result["folder"])
            return
        self.current_study = Path(result["folder"])
        summary = result.get("history") or json.loads((self.current_study / "summary.json").read_text())
        if "history" in result:
            self.load(self.current_study / "protocol.json")
            self.editor.setPlainText(json.dumps(summary["plan"], ensure_ascii=False, indent=2))
            self.source.setText(summary["source"]["path"])
            self.validation.setText(
                "" if summary["split"] == "same_file_later_rows" else summary["validation_source"]["path"]
            )
            self.log.appendPlainText(ui_text("清单与源归档核验通过\u3000") + result["manifest_sha256"])
            self.repeating = "replication" in summary
        self.pulse.setEnabled(result["status"] == "completed")
        self.status.setText(
            ui_text("{}   ·   有效 {} / {}").format(
                result["status"], f"{result['valid']:,}", f"{result['target']:,}"
            )
        )
        details = [str(result["decision"])]
        if result.get("chosen"):
            details.append(ui_text("训练选定   ") + result["chosen"])
        comparison = result.get("comparison") or {}
        if comparison.get("status") == "estimated":
            lo, hi = comparison["ci95_pp"]
            for item in summary["paired"]:
                fit = item["fit"]
                details.append(
                    ui_text("{}\u3000{}%\u3000峰区 {} 条").format(
                        item["method"], f"{fit['peaks'][0]['resolution_pct']:.3f}", f"{fit['entries']:,}"
                    )
                )
            details.append(
                ui_text("分辨率差（候选 − 参考） {} 个百分点\n95% 置信区间   [{}, {}]").format(
                    f"{comparison['delta_pp']:+.3f}", f"{lo:+.3f}", f"{hi:+.3f}"
                )
            )
        self.outcome.setText("\n".join(details))
        self.report = str(result["report"])
        if not self.repeating and result["status"] == "completed":
            self.parent_study = Path(result["folder"])
            self.later_possible = (
                summary["split"] == "same_file_later_rows"
                and summary["validation_start"]
                + summary["validation"]["scanned"]
                + summary["plan"]["gap_rows"]
                + result["target"]
                <= summary["source"]["rows"]
            )
            self.next_run.setEnabled(self.later_possible)
            self.other_run.setEnabled(True)
        self.log.appendPlainText(self.report)
        self.open.setEnabled(True)
        self.host.report_path = self.report
        self.host.foot.setText(str(result["folder"]))
