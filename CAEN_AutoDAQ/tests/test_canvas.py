"""Only design documents, real Qt events and real local stdio. No instrument emulation."""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest
from labflow.topology import Instrument, Layout, read_json

CONFIG = Path(__file__).parents[1] / "configs"
EXAMPLE = CONFIG / "wiring.example.json"


def test_layout():
    g = Layout.model_validate(read_json(EXAMPLE))
    assert len(g.nodes) == 6 and len(g.cables) == 5 and not g.snapshot()["physical_wiring_verified"]
    multi, key = g.edit("wire", source="afg", output="CH2", target="osc", input="CH1")
    assert "占用" in str(multi.warnings[key])
    mismatch, key = g.edit("wire", source="afg", output="TRIG OUT", target="osc", input="CH2")
    assert "类型" in str(mismatch.warnings[key])
    reverse, key = g.edit("wire", source="osc", output="CH3", target="daq", input="CH3")
    assert "输出" in str(reverse.warnings[key])
    with pytest.raises(ValueError):
        g.edit("update", id="osc", kind="generator")
    with pytest.raises(ValueError):
        Instrument.model_validate(dict(read_json(CONFIG / "csa.instrument.json"), command="invalid"))
    with pytest.raises(ValueError):
        Layout.model_validate(
            dict(g.model_dump(), custom={"scope": read_json(CONFIG / "csa.instrument.json")})
        )
    pruned, _ = g.edit("remove", id="split")
    assert len(pruned.cables) == 2 and g.revision != pruned.revision


def test_canvas_desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import C, G, W, Window
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from PySide6.QtTest import QTest

    app = W.QApplication.instance() or W.QApplication([])
    window = Window()
    window.show()
    app.processEvents()
    panel = window.canvas
    view = panel.view
    qt = C.Qt

    from caen_autodaq.gui import workspace_ui as ui

    groups = {h.data(qt.UserRole + 2): (h, items) for h, items in panel.lib.sections}
    assert all(i.isHidden() for _, items in groups.values() for i in items)
    header, digitizers = groups["daq"]
    QTest.mouseClick(panel.lib.viewport(), qt.LeftButton, pos=panel.lib.visualItemRect(header).center())
    assert all(not i.isHidden() for i in digitizers)
    assert ui.saved_groups() == {"daq"}
    panel.search.setText("n1471h")
    assert header.isHidden()
    power, devices = groups["hv"]
    assert [i.data(qt.UserRole) for i in devices if not i.isHidden()] == ["n1471h"]
    QTest.mouseClick(panel.lib.viewport(), qt.LeftButton, pos=panel.lib.visualItemRect(power).center())
    assert all(i.isHidden() for i in devices)
    panel.search.clear()
    assert not header.isHidden() and not digitizers[0].isHidden() and devices[0].isHidden()
    assert ui.saved_groups() == {"daq"}
    panel.refresh()
    ui.reveal_model(panel, "n1471h")
    assert (
        not panel.lib.currentItem().isHidden() and panel.lib.currentItem().data(qt.UserRole) == "n1471h"
    )

    def drag(a, b):
        QTest.mousePress(view.viewport(), qt.LeftButton, pos=view.mapFromScene(a))
        QTest.mouseMove(view.viewport(), view.mapFromScene(b), 15)
        QTest.mouseRelease(view.viewport(), qt.LeftButton, pos=view.mapFromScene(b))
        app.processEvents()

    async def rpc():
        server = StdioServerParameters(
            command=sys.executable,
            args=["-m", "labflow", "mcp"],
            env=dict(os.environ, AUTODAQ_PERMISSION="supervised"),
            cwd=tmp_path,
        )
        async with stdio_client(server) as (rx, tx), ClientSession(rx, tx) as client:
            await client.initialize()

            async def invoke(tool, fail=False, **args):
                pending = asyncio.create_task(client.call_tool(tool, args))
                deadline = time.monotonic() + 8
                while not pending.done() and time.monotonic() < deadline:
                    app.processEvents()
                    await asyncio.sleep(0.01)
                assert pending.done()
                result = await pending
                assert bool(result.isError) == fail, result
                if not fail:
                    return json.loads(result.content[0].text)

            window.select_root(tmp_path / "我的实验")
            snapshot = await invoke("get_experiment_context")
            assert snapshot["layout"] == panel.graph.model_dump()
            assert snapshot["bindings"]["daq"]["serial"] is None
            route = await invoke("trace_signal_path", node="daq", port="CH0")
            assert route["revision"] == snapshot["revision"] and route["adjacent"][0]["id"] == "e"
            assert [c["id"] for c in route["cables"]] == ["d", "c", "a", "b"]
            await invoke("focus_experiment_item", node="daq")
            assert panel.selected() == "daq"
            assert panel.activity_log["daq"][-1].endswith("AI · 定位")
            assert "daq" in panel.ai_active
            rev = snapshot["revision"]
            await invoke(
                "operate_instrument",
                True,
                node="daq",
                revision=rev,
                operation="start",
                params={"seconds": 1},
            )
            await invoke(
                "edit_experiment", True, revision=rev, operation="title", params={"name": "新实验"}
            )
            window.supervised.setChecked(True)

            handoff = await invoke("agent_handoff")
            assert handoff["active_run_id"] is None and handoff["revision"] == snapshot["revision"]
            assert handoff["bindings"]["daq"]["serial"] is None
            assert "start" in (await invoke("driver_contract"))["actions"]["dt5740"]

            # Approve only local graph and file record edits, never a device operation.
            def approve():
                box = app.activeModalWidget()
                if isinstance(box, W.QMessageBox) and box.windowTitle() in (
                    "AI 请求导入 · instrument",
                    "确认 AI 编辑",
                    "确认建立实验记录",
                ):
                    box.button(W.QMessageBox.Yes).click()

            timer = C.QTimer()
            timer.timeout.connect(approve)
            timer.start(30)
            try:
                # Exercise the production stdio + review path for metadata only.
                info = await invoke("channel_map", node="daq")
                assert len(info["port_groups"]["CH"]) == 32
                changed = await invoke(
                    "edit_experiment",
                    revision=info["revision"],
                    operation="batch",
                    params=dict(
                        steps=[
                            dict(
                                operation="bundle",
                                params=dict(
                                    source="afg",
                                    target="daq",
                                    outputs=["CH1", "CH2"],
                                    inputs="CH[1:3]",
                                    logical_start=40,
                                ),
                            ),
                            dict(operation="group", params=dict(name="test", members=["det", "pre"])),
                            dict(
                                operation="relation",
                                params=dict(type="monitor_only", name="observe", members=["osc"]),
                            ),
                        ]
                    ),
                )
                assert len(changed["ids"]) == 3
                wires = await invoke("channel_map", bundle=changed["ids"][0])
                assert wires["rows"][1]["logical"] == "41" and wires["revision"] == changed["revision"]
                await invoke(
                    "edit_experiment",
                    True,
                    revision=info["revision"],
                    operation="remove",
                    params=dict(id="osc"),
                )
                panel.undo()
                assert panel.revision() == rev
                offline = await invoke("discover_connections")
                assert "supply" in offline["instruments"]
                doc = read_json(
                    Path(__file__).resolve().parents[1] / "docs/instrument-v1/custom_csa.instrument.json"
                )
                added = await invoke("propose_import", document=doc)
                assert added["id"] == doc["id"]
                await invoke("propose_import", True, document=doc)
                draft = await invoke("prepare_connection", address="192.0.2.1", instrument=doc["id"])
                assert draft["draft"]["type"] == "visa_tcpip"
                manager = window.device_manager
                assert manager.controls["instrument"].count() == 1 + len(window.space.models)
                assert manager.controls["instrument"].currentData() == doc["id"]
                assert manager.controls["address"].text() == draft["draft"]["address"]
                assert (await invoke("connection_progress"))["state"] == "idle"
                assert not manager.profiles
                manager.close()
                rev = (await invoke("get_experiment_context"))["revision"]
                result = await invoke(
                    "edit_experiment", revision=rev, operation="title", params={"name": "新实验"}
                )
                run = await invoke(
                    "create_run",
                    revision=result["revision"],
                    goal="工作台记录联调",
                    plan="检查文件归档，不操作硬件",
                    conditions={"待查依据": "未核实实验日志"},
                )
                state = await invoke("agent_handoff")
                assert state["context_verified"] and state["planning"]["fields"] == {
                    "待查依据": "未核实实验日志"
                }
                kw = dict(
                    run_id=run["id"],
                    version=state["version"],
                    summary="仅核对目录",
                    pending=["核对原始文件"],
                )
                window.supervised.setChecked(False)
                await invoke("record_checkpoint", True, **kw)
                window.supervised.setChecked(True)
                await invoke("record_checkpoint", **kw)
                await invoke("record_checkpoint", True, **kw)
                assert (await invoke("agent_handoff"))["record"]["checkpoint"]["pending"] == kw["pending"]
                folder = Path(run["directory"])
                assert folder.is_relative_to(tmp_path / "我的实验" / "Experiments")
                assert read_json(folder / "Metadata/context.json")["revision"] == result["revision"]
                assert window.session.root == folder / "Raw"
                assert not (await invoke("get_display_analysis"))["available"]
                inventory = await invoke("run_files", run_id=run["id"])
                assert not inventory["entries"] and inventory["run_id"] == run["id"]
                await invoke("request_wiring_review", True, run_id=run["id"], revision="old")
                request = await invoke(
                    "request_wiring_review", run_id=run["id"], revision=result["revision"]
                )
                assert request["pending"]
                review = panel.tasks.review
                assert len(review.items) == 5 and all(
                    box.currentIndex() == 0 for box in review.items.values()
                )
                assert (await invoke("experiment_tasks"))["wiring_review"]["pending"]
                review.reject()
                state = await invoke("experiment_tasks")
                assert (
                    not state["wiring_review"]["pending"]
                    and not state["wiring_review"]["operator_observation"]
                )
                assert state["run"]["id"] == run["id"] and state["authorization"] is None
                handoff = await invoke("experiment_brief")
                assert handoff["run_id"] == run["id"] and handoff["revision"] == result["revision"]
                assert (
                    handoff["connection_count"] == 5
                    and handoff["next_step"] == "检查文件归档，不操作硬件"
                )
                assert all(x["observation"] == "unchecked" for x in handoff["connections"])
                assert not {"authorization", "bindings", "library"} & handoff.keys()
                assert (await invoke("instrument_capabilities", instrument="dt5740"))["actions"][
                    "configure"
                ]["limits"]["group"] == [0, 3]
                assert (await invoke("get_live_waveform"))["available"] is False
                assert (await invoke("get_live_spectrum"))["available"] is False
                await invoke("read_instrument", True, device="not_registered")
                await invoke("set_step", run_id=run["id"], step=0, status="running", message="核对目录")
                assert (await invoke("control_run", run_id=run["id"], control="pause"))[
                    "state"
                ] == "paused"
                await invoke(
                    "set_step", True, run_id=run["id"], step=0, status="completed", message="暂停中"
                )
                assert (await invoke("control_run", run_id=run["id"], control="resume"))[
                    "state"
                ] == "running"
                await invoke("update_progress", run_id=run["id"], progress=30, message="记录检查")
                await invoke("publish_result", True, run_id=run["id"], result="../other", message="越界")
                await invoke(
                    "publish_result",
                    run_id=run["id"],
                    result="Metadata/context.json",
                    message="上下文快照",
                )
                await invoke("finish_run", run_id=run["id"], state="completed", message="文件联调结束")
                record = read_json(folder / "run.json")
                page = (folder / record["index"]).read_text()
                assert "接线清单" in page and "OUT 1" in page and "CH0" in page
                assert record["state"] == "completed" and record["results"] == ["Metadata/context.json"]
                assert "记录检查" in (folder / "Logs/events.jsonl").read_text()
                goal_run = await invoke(
                    "create_run",
                    revision=result["revision"],
                    goal="验收条件联调",
                    plan="核对证据",
                    requirements=dict(
                        trace="samples", channel=0, min_valid=10000, verification="separate_archive"
                    ),
                )
                check = (await invoke("experiment_tasks"))["acceptance"]
                assert not check["met"] and "另一来源" in check["description"]
                await invoke(
                    "finish_run", True, run_id=goal_run["id"], state="completed", message="检查拦截"
                )
                end = await invoke(
                    "finish_run", run_id=goal_run["id"], state="cancelled", message="未采集"
                )
                assert not end["acceptance"]["met"]
                await invoke("create_run", True, revision=result["revision"], goal="检查记录", plan="  ")
                assert not window.space.run
                long = await invoke(
                    "create_run", revision=result["revision"], goal="交接预览", plan="核实归档记录\n" * 15
                )
                assert len(long["steps"]) == 15
                await invoke("finish_run", run_id=long["id"], state="cancelled", message="仅预览")
            finally:
                timer.stop()
            assert result["revision"] != rev and panel.graph.name == "新实验"
            await invoke("edit_experiment", True, revision=rev, operation="remove", params={"id": "daq"})
            assert "画布已更新" in panel.feed.toPlainText()
            assert not window.session.state["connected"]
            panel.filename = str(tmp_path / "reuse-source.json")
            assert panel.save()
            parent = window.space.journal.meta["id"]
            timer.start(30)
            try:
                copy = await invoke(
                    "edit_experiment",
                    revision=panel.revision(),
                    operation="reuse",
                    params={"name": "独立工程"},
                )
            finally:
                timer.stop()
            assert copy["experiment_id"] != parent and copy["reused_from"]["run_id"] == long["id"]
            handoff = await invoke("agent_handoff")
            assert handoff["active_run_id"] is None and handoff["record"] is None
            assert handoff["experiment"]["draft"]["plan"] == long["plan"]
            assert handoff["experiment"]["reference"]["run_id"] == long["id"]
            assert panel.tasks.source_action.isVisible()
            assert handoff["experiment"]["reused_from"]["experiment_id"] == parent
            assert not panel.history and not panel.bindings
            assert not window.space.journal.meta["thread"]

    try:
        assert window.tabs.currentWidget() == panel
        model = panel.add_model(read_json(CONFIG / "csa.instrument.json"))
        assert model in panel.graph.custom
        mime = C.QMimeData()
        mime.setData("application/x-labflow", b"detector_semiconductor")
        center = view.viewport().rect().center()
        pos = center - C.QPoint(160, 0)
        enter = G.QDragEnterEvent(pos, qt.CopyAction, mime, qt.LeftButton, qt.NoModifier)
        app.sendEvent(view.viewport(), enter)
        assert enter.isAccepted()
        drop = G.QDropEvent(C.QPointF(pos), qt.CopyAction, mime, qt.LeftButton, qt.NoModifier)
        app.sendEvent(view.viewport(), drop)
        assert drop.isAccepted()
        detector = panel.graph.nodes[0].id
        panel.add(model, view.mapToScene(center + C.QPoint(165, 0)))
        pre = panel.graph.nodes[1].id
        view.fit()
        drag(view.ports[detector, "OUT"].scenePos(), view.ports[pre, "INPUT"].scenePos())
        assert len(panel.graph.cables) == 1, panel.hint.text()
        before = panel.graph.revision
        point = view.cards[pre].pos() + C.QPointF(50, 45)
        drag(point, point + C.QPointF(20, 65))
        assert before != panel.graph.revision
        assert (
            view.wires[panel.graph.cables[0].id].path().currentPosition()
            == view.ports[pre, "INPUT"].scenePos()
        )
        panel.undo()
        assert before == panel.graph.revision
        panel.filename = str(tmp_path / "project.json")
        assert panel.save()
        panel.new()
        panel.new(str(tmp_path / "project.json"))
        assert panel.graph.revision == before
        panel.new(str(EXAMPLE))
        if os.getenv("LABFLOW_CANVAS_PNG"):
            window.resize(1610, 910)
            app.processEvents()
            view.fit()
            panel.focus("pre", False)
            app.processEvents()
            window.grab().save(os.environ["LABFLOW_CANVAS_PNG"])
        asyncio.run(rpc())
    finally:
        panel.dirty = False
        window.close()


def test_panels(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import C, W, Window
    from PySide6.QtTest import QTest

    app = W.QApplication.instance() or W.QApplication([])
    w = Window(EXAMPLE)
    w.show()
    g = w.canvas
    app.processEvents()
    g.view.fit()

    def double(uid):
        v = g.view
        pos = v.mapFromScene(v.cards[uid].pos() + C.QPointF(50, 32))
        QTest.mouseClick(v.viewport(), C.Qt.LeftButton, pos=pos)
        QTest.mouseDClick(v.viewport(), C.Qt.LeftButton, pos=pos)
        QTest.mouseRelease(v.viewport(), C.Qt.LeftButton, pos=pos)
        app.processEvents()

    try:
        assert w.daq is None
        assert w.findChildren(W.QTabWidget) == [g.tasks.tabs]
        assert g.tasks.tabs.window() is g.tasks and g.tasks.isHidden()
        double("daq")
        w.panels["daq"].go.click()
        d = w.daq
        assert d and d.isVisible() and d.isWindow() and d.session is w.session
        assert d.bridge is None and not d.study
        w.supervised.setChecked(True)
        assert d.supervised.isChecked()
        d.supervised.setChecked(False)
        assert not w.supervised.isChecked()
        d.close()
        assert not d.isVisible() and w.isVisible()
        double("daq")
        w.panels["daq"].go.click()
        assert w.daq is d and d.isVisible()
        for uid in ("osc", "afg"):
            double(uid)
            assert uid in w.panels, g.feed.toPlainText()
            assert w.panels[uid].isVisible() and not w.panels[uid].go.isEnabled()
        w.dispatch(dict(action="notice", text="同步检查"))
        assert "同步检查" in g.feed.toPlainText() and "同步检查" in d.log.toPlainText()
        rev = g.revision()
        w.set_disabled({"dt5740", "scope"})
        assert g.revision() != rev and not d.isVisible() and "osc" not in w.panels
        assert not w.dispatch(dict(action="experiment"))["bindings"]["daq"]["actions"]
        with pytest.raises(PermissionError):
            w.wave()
        w.set_disabled(set())
        assert not w.session.state["connected"]
    finally:
        w.close()
        app.processEvents()


def test_standalone_first(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from concurrent.futures import ThreadPoolExecutor

    from caen_autodaq.gui import W
    from caen_autodaq.gui.wavedaq import Workbench
    from caen_autodaq.mcp.bridge import request

    app = W.QApplication.instance() or W.QApplication([])
    d = Workbench()
    d.show()
    bridge = d.bridge
    studio = Workbench(studio=True, offline=True)
    studio.show()
    try:
        with ThreadPoolExecutor(1) as worker:

            def invoke(action, **kw):
                pending = worker.submit(request, action, ipc_timeout=4, **kw)
                while not pending.done():
                    app.processEvents()
                    time.sleep(0.01)
                return pending.result()

            assert invoke("show_canvas")["displayed"]
            assert d.owner.bridge is bridge and d.bridge is None
            assert d.owner.session is d.session and d.owner.daq is d
            assert invoke("notice", text="跨窗口确认")["displayed"]
            assert not invoke("status")["connected"]
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline and "跨窗口确认" not in studio.log.toPlainText():
                app.processEvents()
                time.sleep(0.01)
            assert "跨窗口确认" in studio.log.toPlainText()
            assert not studio.bridge and "跨窗口确认" in d.log.toPlainText()
    finally:
        studio.close()
        (d.owner or d).close()


def test_distant_nodes(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import W, Window

    app = W.QApplication.instance() or W.QApplication([])
    doc = Layout.model_validate(read_json(EXAMPLE))
    doc, _ = doc.edit("add", kind="detector_semiconductor", x=-35000, y=-16000)
    path = tmp_path / "wide.json"
    path.write_text(doc.model_dump_json())
    w = Window(path)
    w.show()
    app.processEvents()
    v = w.canvas.view
    scale = v.transform().m11()
    assert 0 < scale < 0.12
    v.zoom(1.14)
    assert v.transform().m11() > scale
    assert w.canvas.graph == doc and w._session is None
    w.close()


def test_directory_and_generated_panel(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from caen_autodaq.gui import W, Window
    from labflow.workspace import Workspace

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.show()
    w.select_root(tmp_path / "实验")
    g = w.canvas
    folder = w.space.path / "Instruments"
    try:
        from labflow.topology import LIBRARY

        assert {p.name for p in folder.glob("*.instrument.json")} == {
            k + ".instrument.json" for k in LIBRARY
        }
        spec = read_json(folder / "csa.instrument.json")
        spec.update(id="mycsa", name="自制前放")
        spec["parameters"][0]["required"] = True
        path = folder / "mycsa.instrument.json"
        path.write_text(json.dumps(spec))
        w.watch.timeout.emit()
        assert "mycsa" in g.models()
        g.add("mycsa")
        uid = g.graph.nodes[-1].id
        assert g.snapshot()["missing_parameters"][0]["key"] == "cf"
        w.open_panel(uid)
        p = w.panels[uid]
        p.fields["cf"].setText("0.75")
        p.fields["polarity"].setCurrentIndex(1)
        p.save.click()
        assert g.graph.node(uid).values == {"cf": 0.75, "polarity": "正"}
        assert not g.snapshot()["missing_parameters"]
        spec = read_json(folder / "generator.instrument.json")
        spec.update(id="second", name="第二台信号源")
        source = folder / "second.instrument.json"
        source.write_text(json.dumps(spec))
        w.reload_library()
        g.add("second")
        key = g.graph.nodes[-1].id
        w.open_panel(key)
        assert "hz" in w.panels[key].commands and not w.panels[key].go.isEnabled()
        wid = g.apply("wire", source=key, output="TRIG OUT", target=uid, input="IN")
        assert wid in g.snapshot()["warnings"]
        source.write_text("{")
        w.reload_library()
        assert w.space.errors and not g.actions(g.graph.node(key))
        data = g.graph.model_dump_json()
        assert Layout.model_validate_json(data).warnings == g.graph.warnings
        assert Workspace().path == w.space.path
    finally:
        g.dirty = False
        w.close()
        app.processEvents()


def test_root_paths(tmp_path):
    from caen_autodaq.gui.projects import resolve_folder

    assert resolve_folder(str(tmp_path / "实验")) == tmp_path / "实验"
    with pytest.raises(ValueError):
        resolve_folder("relative")
    if Path("/mnt/e").is_mount():
        assert resolve_folder(r"E:\LabFlow Test\实验") == Path("/mnt/e/LabFlow Test/实验")
