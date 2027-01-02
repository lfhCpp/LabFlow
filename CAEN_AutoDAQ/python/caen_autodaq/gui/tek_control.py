"""Shared instrument job lifecycle for manual controls and MCP."""

import threading

from PySide6 import QtCore as C

from ..storage import asjson, unique
from .i18n import ui_text


class TekControl(C.QObject):
    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.host = canvas.host
        self.ask.connect(self.authorize_tek)

    ask = C.Signal(object)

    @C.Slot(object)
    def authorize_tek(self, packet):
        plan, done, token = packet
        try:
            if not token.is_set():
                self.canvas.approve(ui_text("确认仪器操作"), asjson(plan))
                packet.append(True)
                self.host.note(
                    self.actor + ui_text(" · 已批准 ") + plan["action"] + " · " + plan["serial"]
                )
        except PermissionError:
            pass
        finally:
            done.set()

    def detector_review(self, msg):
        from labflow.detectors import constraints, guarded

        g = self.canvas
        task = g.tek_status
        node = g.graph.node(task["node"])
        link = self.host.service_state["links"].get(msg["key"], {})
        if not (
            (
                msg.get("scan_token") is None
                or (
                    self.actor == "AI"
                    and msg["scan_token"] == g.tasks.token
                    and g.tasks.permit.get("scan")
                    and g.tasks.permit["revision"] == g.revision()
                )
            )
            and g.task
            and not g.task.is_set()
            and self.host.supervised.isChecked()
            and not self.host.service_error
            and task["state"] == "running"
            and task["operation"] == msg["operation"]
            and task["params"] == msg["params"]
            and task["revision"] == g.revision()
            and guarded(g.adapter(node), task["operation"])
            and g.link_id(node) == msg["key"]
            and link.get("lease") == msg["lease"]
            and link.get("serial") == msg["serial"]
            and str(self.host.space.path) == msg["root"]
            and sum(g.link_id(n) == msg["key"] for n in g.graph.nodes) == 1
        ):
            raise PermissionError("Review the active channel, binding and wiring")
        return dict(
            revision=g.revision(),
            node=node.id,
            channels=constraints(
                g.graph, node.id, msg["operation"], msg["params"], automatic=self.actor == "AI"
            ),
        )

    def tek_request(self, node, op, params, serial, actor="AI"):

        from labflow import tek
        from labflow.campaign import Burst, Scope
        from labflow.instruments import REQUESTS

        if self.host.space.run and self.host.space.run["state"] != "running":
            raise PermissionError(ui_text("实验已暂停"))
        if self.host.active or self.host.busy or self.canvas.task or op not in self.canvas.actions(node):
            raise RuntimeError(ui_text("任务忙或未授权动作"))
        self.actor = actor
        if self.host.job or not self.host.supervised.isChecked():
            raise PermissionError(ui_text("需要桌面监督模式且无后台任务"))
        driver = self.canvas.adapter(node)
        key = self.canvas.link_id(node)
        lease = self.host.service_state["links"].get(key, {}).get("lease")
        if not key and (
            op in self.canvas.graph.catalog[node.kind].operations
            or op in REQUESTS
            or driver not in ("scope", "generator")
        ):
            raise ValueError(ui_text("请先在连接管理中连接设备"))
        if not key and tek._config(driver, True)["serial"] != serial:
            raise PermissionError(ui_text("配置与绑定不符"))
        if op in self.canvas.graph.catalog[node.kind].operations:
            params = self.canvas.graph.catalog[node.kind].operations[op].check(params)
        elif op in REQUESTS:
            params = REQUESTS[op].model_validate(params).model_dump()
        elif op == "capture":
            spec = Scope.model_validate(dict(**params, kind="scope"))
            params = spec.model_dump(exclude={"kind"})
        elif op == "burst":
            params = Burst.model_validate(params).model_dump()
            tek._burst_plan(**params, offset_v=0)
        elif params:
            raise ValueError(ui_text("无需参数"))
        from labflow.detectors import constraints, guarded

        if guarded(driver, op):
            if self.host.service_state.get("protocol", 0) < 24:
                raise PermissionError(ui_text("当前高压保护需要设备服务协议 24，请在空闲时重启服务"))
            constraints(self.canvas.graph, node.id, op, params, automatic=actor == "AI")
        tasks = self.canvas.tasks
        grant = None
        if tasks.token and tasks.permit.get("scan") and op in ("hv_voltage", "hv_enable", "hv_adjust"):
            if (
                actor != "AI"
                or tasks.permit["revision"] != self.canvas.revision()
                or tasks.permit["scan"]["node"] != node.id
            ):
                raise PermissionError("Revoke scan before manual changes")
            from ..devices.scan import Scan

            progress = self.host.service_state.get("scan")
            if progress and progress["run"] == self.host.space.run["id"]:
                Scan.model_validate(tasks.permit["scan"]).check(
                    op, params, progress["point"], progress["target_v"]
                )
            grant = tasks.token
        else:
            self.canvas.approve(
                actor + ui_text(" · 访问仪器"),
                ui_text("{} · {}\n{} {}\n允许查询仪器？采集和输出将在读回设置后另行确认。").format(
                    node.name, serial, op, asjson(params)
                ),
            )
        token = threading.Event()
        topology = self.canvas.snapshot()

        def confirm(plan):
            if grant or plan["serial"] != serial:
                return False
            done = threading.Event()
            packet = [plan, done, token]
            self.ask.emit(packet)
            return done.wait(90) and len(packet) == 4 and not token.is_set()

        def work():
            if token.is_set():
                raise InterruptedError(ui_text("已取消"))
            from ..devices.client import tek_action

            if op == "identify":
                return tek_action(
                    driver, op, self.host.space.raw(), {}, confirm, token, key, serial, lease
                )
            dest = unique(self.host.space.raw(), "canvas")
            (dest / "experiment.json").write_text(asjson(topology), encoding="utf8")
            return dict(
                tek_action(driver, op, dest, params, confirm, token, key, serial, lease, grant),
                topology=str(dest / "experiment.json"),
            )

        def finish(result):
            self.canvas.task = None
            self.canvas.abort.hide()
            self.canvas.tek_status.update(state="completed", result=result)
            self.canvas.operation(node.id, op + " ✓", actor)
            self.host.note(
                ui_text("{} · {} · {} 完成").format(actor, node.name, op)
                + (ui_text(" · 已回读关断") if op == "burst" else "")
            )
            self.canvas.sync()

        def failed(error):
            self.canvas.task = None
            self.canvas.abort.hide()
            self.canvas.tek_status.update(state="failed", error=str(error))
            self.canvas.operation(node.id, op + " ⚠", actor)
            self.host.note(ui_text("{} · {} · {} 未完成，请核查现场状态").format(actor, node.name, op))
            self.canvas.sync()

        if not self.host.submit(work, finish, failed):
            raise RuntimeError(ui_text("后台任务忙"))
        self.canvas.task = token
        self.canvas.abort.setEnabled(True)
        self.canvas.abort.show()
        self.canvas.tek_status = dict(
            node=node.id,
            operation=op,
            state="running",
            params=params,
            actor=actor,
            revision=topology["revision"],
        )
        self.canvas.operation(node.id, op + " …", actor)
        self.host.note(ui_text("{} · {} · {} 已提交").format(actor, node.name, op))
        self.canvas.sync()
        return self.canvas.tek_status

    def cancel_tek(self):
        if self.canvas.task:
            self.canvas.task.set()
            self.host.note(ui_text("已请求取消，请核对仪器状态"))
        return self.canvas.tek_status
