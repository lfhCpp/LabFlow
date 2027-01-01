"""Desktop policy and confirmation, independent of the optional waveform viewer."""

from PySide6 import QtWidgets as W

from ..devices.acquisition import execute
from ..storage import asjson
from .i18n import ui_text


def dispatch(view, owner, msg, remote=True):
    action = msg["action"]
    local_stop = not remote and action == "stop"
    if view.busy and action not in ("status", "board", "configuration") and not local_stop:
        raise RuntimeError(ui_text("操作确认中"))
    if owner:
        if "dt5740" in owner.disabled and action != "stop":
            raise PermissionError(ui_text("插件未启用"))
        if owner.canvas.task and action not in ("status", "stop"):
            raise RuntimeError(ui_text("请等待当前任务结束"))
        if action in ("start", "configure"):
            if owner.space.run and owner.space.run["state"] != "running":
                raise PermissionError(ui_text("记录已暂停"))
            if owner.canvas.tasks.token:
                if remote:
                    raise PermissionError(ui_text("请通过授权画布节点操作"))
                owner.canvas.tasks.revoke()
    if action == "start" and (view.job or (owner and (owner.job or (owner.daq and owner.daq.job)))):
        raise RuntimeError(ui_text("等待离线任务结束"))
    prefix = "AI · " if remote else ""

    def confirm(serial, plan):
        view.busy = True
        try:
            answer = W.QMessageBox.question(
                view,
                ui_text("确认设备操作"),
                prefix
                + ui_text(
                    "序列号 {}   {}\n请确认设备空闲及当前设置。启动后读取现有缓冲，不清空。"
                ).format(serial, asjson(plan)),
                W.QMessageBox.Yes | W.QMessageBox.No,
                W.QMessageBox.No,
            )
            return answer == W.QMessageBox.Yes and (
                view.supervised.isChecked() or (not remote and action == "disconnect")
            )
        finally:
            view.busy = False

    topology = (
        owner.canvas.snapshot() if action == "start" and owner and owner.canvas.graph.nodes else None
    )
    try:
        result = execute(
            view.session,
            msg,
            supervised=view.supervised.isChecked(),
            approve=confirm,
            topology=topology,
            local=not remote,
        )
    except (RuntimeError, ValueError, PermissionError) as exc:
        if type(exc) not in (ValueError, RuntimeError, PermissionError) or ui_text(str(exc)) == str(exc):
            raise
        raise type(exc)(ui_text(str(exc))) from exc
    if owner and action == "disconnect":
        owner.unbind_daq()
    notes = {
        "connect": "已连接 · 只读",
        "start": "已请求开始采集",
        "stop": "请求停止",
        "configure": "阈值已回读",
        "disconnect": "已断开",
    }
    if action in notes:
        view.note(prefix + ui_text(notes[action]))
    return result
