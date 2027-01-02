"""Service-owned stop latch. No instrument I/O on the emergency path."""

import os
import subprocess
import sys
import threading
from uuid import uuid4

from labflow.operation_guard import _folder, _sync, pending
from labflow.workspace import now


class Latch:
    def __init__(self, directory=None):
        self.directory = directory
        self.lock = threading.RLock()
        self.review = threading.Lock()
        self.epoch = uuid4().hex
        self.active = False
        self.error = None
        self.at = None
        try:
            self.directory = directory or _folder()
            self.path = self.directory / "Emergency.lock"
            if os.path.lexists(self.path):
                self.active = True
                self.at = self.path.read_text()[:64]
        except Exception as exc:
            self.active = True
            self.error = str(exc)

    def check(self, epoch=None):
        if self.active or (epoch is not None and epoch != self.epoch):
            raise PermissionError("Emergency stop or stale approval. Check local desktop.")

    def stop(self, hub):
        with self.lock:
            self.active = True
            self.epoch = uuid4().hex
            self.at = now()
            hub.grant = None
            # Signal every owner first. Do not wait for locks, logging or a ramp.
            for key, task in hub.tasks.copy().items():
                if hub.links.get(key, {}).get("operation") != "hv_off":
                    task.set()
            for key, link in hub.links.copy().items():
                row = link.get("output") or {}
                if row.get("phase") in ("settling", "stable"):
                    hub.links[key] = dict(link, output=dict(row, phase="stopping", reason="emergency"))
            board = hub.board.device
            if board:
                board.cancel.set()
            try:
                tmp = self.directory / ("stop-" + self.epoch)
                with tmp.open("x") as stream:
                    stream.write(self.at)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(tmp, self.path)
                _sync(self.directory)
                self.error = None
            except Exception as exc:
                self.error = str(exc)
        for key, link in hub.links.copy().items():
            hub.monitor.event(key, "emergency_stop", capability=link.get("emergency_stop"), at=self.at)
        hub.note("EMERGENCY STOP · 核对关断回读 / Verify actual outputs")
        return self.status(hub)

    def status(self, hub):
        return dict(
            latched=self.active,
            at=self.at,
            error=self.error,
            devices={
                k: dict(
                    capability=v.get("emergency_stop", "undeclared"),
                    phase=(v.get("output") or {}).get("phase"),
                    pending=k in hub.tasks,
                    state=v.get("state"),
                )
                for k, v in hub.links.copy().items()
            }
            if self.active
            else {},
        )

    def request_local_review(self, hub):
        if not self.review.acquire(False):
            raise PermissionError("Review in progress")
        try:
            epoch = self.epoch

            def ready():
                if (
                    not self.active
                    or epoch != self.epoch
                    or self.error
                    or hub.tasks
                    or hub.gate.locked()
                    or hub.board.state.get("active")
                    or hub.board.state.get("needs_reconnect")
                    or pending()
                    or any(
                        (v.get("output") or {}).get("phase") not in (None, "off")
                        or v.get("state") in ("unknown", "busy")
                        or v.get("alert")
                        or v.get("monitor", {}).get("alarm")
                        for v in hub.links.copy().values()
                    )
                ):
                    raise PermissionError(
                        "Wait for stopped tasks and verified OFF. Resolve unknown devices and alarms on site."
                    )

            ready()
            # Do not accept an RPC client's Boolean as operator consent.
            result = subprocess.run(
                [sys.executable, "-m", "caen_autodaq.devices.emergency"],
                stdin=subprocess.DEVNULL,
                timeout=90,
                check=False,
            )
            if result.returncode != 0:
                return dict(cleared=False)
            with self.lock:
                ready()
                self.path.unlink()
                _sync(self.directory)
                self.epoch = uuid4().hex
                self.active = False
                self.at = None
                for key in hub.links.copy():
                    hub.monitor.event(key, "manual_reset")
                hub.note("Emergency latch cleared locally · 未恢复输出或授权")
                return dict(cleared=True)
        finally:
            self.review.release()


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication([])
    box = QMessageBox
    answer = box.question(
        None,
        "LabFlow · 本机解除急停 / Clear stop",
        "已现场确认设备安全，解除急停？不会恢复授权、加压或启动采集。\nEquipment verified safe on site? Clear latch only. No restart.",
        box.Yes | box.No,
        box.No,
    )
    sys.exit(0 if answer == box.Yes else 1)
