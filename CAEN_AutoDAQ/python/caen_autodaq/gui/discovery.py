"""Nonblocking, session-scoped discovery. No instrument session is opened."""

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from labflow import lxi_browser
from labflow.devices import discover
from PySide6 import QtCore as C

from .i18n import ui_text


def browser_command():
    script = str(Path(lxi_browser.__file__).resolve())
    if os.getenv("WSL_DISTRO_NAME"):
        try:

            def output(*argv):
                return (
                    subprocess.check_output(argv, timeout=3, stderr=subprocess.DEVNULL).decode().strip()
                )

            appdata = output(
                "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
                "-NoProfile",
                "-Command",
                "$env:LOCALAPPDATA",
            )
            python = Path(output("wslpath", "-u", appdata)) / "LabFlow/Discovery/Scripts/python.exe"
            if python.is_file():
                return str(python), ["-I", output("wslpath", "-w", script)], "Windows"
        except (OSError, subprocess.SubprocessError, UnicodeError):
            pass
    return sys.executable, [script], "WSL" if os.getenv("WSL_DISTRO_NAME") else "Linux"


def local_devices():
    data = discover()
    rows = []
    for p in data["serial"]:
        rows.append(dict(address=p["path"], model=p["description"], service="串口", manufacturer=""))
    for u in data["usb"]:
        if u.get("product") and "root hub" not in u["product"].lower():
            addr = (
                "USB0::0x{idVendor}::0x{idProduct}::{serial}::INSTR".format(**u)
                if u.get("serial")
                else ""
            )
            rows.append(dict(address=addr, model=u["product"], service="USB", manufacturer=""))
    return rows


def combine(records):
    result = {}
    for row in records:
        key = row["address"] or row["model"]
        if key not in result:
            result[key] = row.copy()
        else:
            old = result[key]
            for k in ("model", "manufacturer"):
                old[k] = old[k] or row[k]
            if row["service"] not in old["service"]:
                old["service"] += " / " + row["service"]
    return list(result.values())


class Discovery(C.QObject):
    changed = C.Signal()

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.rows = []
        self.lan = []
        self.local = []
        self.platform = ui_text("启动中")
        self.last = 0
        self.browser = C.QProcess(self)
        self.browser.readyReadStandardOutput.connect(self.read)
        self.pool = ThreadPoolExecutor(1)
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.setInterval(1800)
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen" and not os.getenv("LABFLOW_NO_DISCOVERY"):
            self.command = self.pool.submit(browser_command)
            self.devices = self.pool.submit(local_devices)
            self.timer.start()
        else:
            self.platform = ui_text("已暂停")

    def tick(self):
        if self.command.done() and self.browser.state() == C.QProcess.NotRunning:
            exe, args, self.platform = self.command.result()
            self.browser.start(exe, args)
        if self.devices.done():
            try:
                self.local = self.devices.result()
            except Exception:
                self.local = []
            self.devices = self.pool.submit(local_devices)
        if time.monotonic() - self.last > 12:
            self.lan = []
        self.publish()

    def read(self):
        while self.browser.canReadLine():
            self.lan = json.loads(bytes(self.browser.readLine()))
            self.last = time.monotonic()
        self.publish()

    def publish(self):
        rows = combine(self.lan + self.local)
        if self.host.device_manager:
            self.host.device_manager.discovery_label.setText(self.status())
        if rows != self.rows:
            self.rows = rows
            self.host.note(ui_text("实时发现 · ") + str(len(rows)) + ui_text(" 个候选接口"))
            self.changed.emit()
        self.host.find_devices.setText(
            ui_text("设备连接  ({})").format(len(rows)) if rows else ui_text("设备连接")
        )
        self.host.find_devices.setToolTip(self.status())

    def status(self):
        if self.platform == ui_text("已暂停"):
            return ui_text("离线模式")
        return self.platform + (
            ui_text(" · LXI 监听中")
            if time.monotonic() - self.last < 12
            else ui_text(" · 未收到监听心跳")
        )

    def close(self):
        self.timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        if self.browser.state() != C.QProcess.NotRunning:
            self.browser.closeWriteChannel()
            if not self.browser.waitForFinished(2300):
                self.browser.kill()
                self.browser.waitForFinished(800)
