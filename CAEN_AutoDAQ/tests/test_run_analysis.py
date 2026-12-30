"""Reconnect to a running desktop study using independent MCP transports."""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest
from labflow.run_analysis import RunAnalysis, prepare
from labflow.topology import read_json


def test_offline_bounds():
    with pytest.raises(ValueError):
        prepare("study", dict(path="relative", protocol={}))
    with pytest.raises(ValueError):
        prepare("replicate", dict(parent="/tmp", later=True, validation_path="/tmp"))
    with pytest.raises(ValueError):
        prepare("study", dict(path="/tmp", base="/tmp"))
    with pytest.raises(ValueError):
        prepare("start", {})


def test_resume_study(tmp_path, monkeypatch):
    src = os.environ.get("AUTODAQ_REAL_H5")
    if not src:
        pytest.skip("set AUTODAQ_REAL_H5 to the archived CoMPASS experiment")
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from caen_autodaq.gui import W, Window
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    app = W.QApplication.instance() or W.QApplication([])
    window = Window()
    window.select_root(tmp_path / "工作台")
    window.supervised.setChecked(True)
    window.canvas.tasks.prepare()
    run = window.space.start(window.canvas.snapshot(), "重新连接分析任务", "检查历史归档")
    cfg = read_json(Path(__file__).parents[1] / "configs/lu-study.json")
    cfg.update(train_rows=1600, validation_rows=2200, gap_rows=128, target=1000, min_roi_entries=40)
    params = dict(path=src, protocol=cfg)
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "labflow", "mcp", "--portable"],
        env=dict(os.environ, AUTODAQ_PERMISSION="supervised"),
        cwd=tmp_path,
    )

    async def call(c, tool, fail=False, **kw):
        task = asyncio.create_task(c.call_tool(tool, kw))
        end = time.monotonic() + 15
        while not task.done() and time.monotonic() < end:
            app.processEvents()
            await asyncio.sleep(0.015)
        assert task.done()
        reply = await task
        assert bool(reply.isError) == fail, reply.content
        if not fail:
            return json.loads(reply.content[0].text)

    async def perform():
        async with stdio_client(server) as (rx, tx), ClientSession(rx, tx) as client:
            await client.initialize()
            names = {t.name for t in (await client.list_tools()).tools}
            assert {"agent_handoff", "create_run", "record_checkpoint", "run_analysis"} <= names
            assert not names.intersection({"start_study", "plan_experiment", "adopt_experiment_plan"})
            handoff = await call(client, "agent_handoff")
            await call(
                client,
                "record_checkpoint",
                run_id=run["id"],
                version=handoff["version"],
                summary="已确认归档路径",
                pending=["核对验证统计"],
            )
            window_data = await call(
                client, "waveform_window", path=src, row=0, trace="samples", count=16
            )
            assert len(window_data["values"]) == 16 and window_data["dt_s"] is None
            archive = await call(client, "describe_archive", path=src)
            assert archive["dt_s"] is None and "samples" in archive["traces"]
            assert sum(a["rows"] for a in archive["channels"]) == archive["rows"]
            check = await call(client, "preflight_study", **params)
            assert not check["blockers"] and check["validation"]["upper_bound"] >= 1000
            assert check["clock_source"] == "unknown"
            assert sum(check["validation"]["accounting"].values()) == 2200
            blocked = await call(client, "preflight_study", path=src, protocol=dict(cfg, channel=31))
            assert blocked["blockers"] and blocked["validation"]["upper_bound"] == 0
            physical = read_json(Path(__file__).parents[1] / "configs/lu-0.5us.json")
            physical.update(
                train_rows=1600, validation_rows=2200, gap_rows=128, target=1000, min_roi_entries=40
            )
            assumed = await call(client, "preflight_study", path=src, protocol=physical)
            assert assumed["clock_source"] == "protocol" and assumed["filters_samples"][1]["rc"] == 250
            del physical["sample_rate_hz"]
            await call(client, "preflight_study", True, path=src, protocol=physical)

            await call(client, "run_analysis", True, run_id="stale", kind="study", params=params)
            task = await call(client, "run_analysis", run_id=run["id"], kind="study", params=params)
            await call(
                client, "finish_run", True, run_id=run["id"], state="completed", message="不可提前结束"
            )
        async with stdio_client(server) as (rx, tx), ClientSession(rx, tx) as client:
            await client.initialize()
            handoff = await call(client, "agent_handoff")
            assert handoff["record"]["checkpoint"]["pending"] == ["核对验证统计"]
            assert handoff["active_run_id"] == run["id"]
            assert handoff["analysis"]["job_id"] == task["job_id"]
            same = await call(
                client,
                "run_analysis",
                run_id=run["id"],
                kind="study",
                params=params,
                request_id=task["job_id"],
            )
            assert same["reused"] and same["job_id"] == task["job_id"]
            await call(
                client,
                "run_analysis",
                True,
                run_id=run["id"],
                kind="study",
                params={},
                request_id=task["job_id"],
            )
            state = await call(client, "experiment_tasks")
            assert state["analysis"]["job_id"] == task["job_id"]
            end = time.monotonic() + 90
            while time.monotonic() < end:
                result = await call(client, "analysis_status", run_id=run["id"], job_id=task["job_id"])
                if result["state"] != "running":
                    break
                await asyncio.sleep(0.08)
            assert result["state"] in ("completed", "inconclusive"), result
            assert result["audit"]["inputs_checked"] and result["audit"]["valid"] == 1000
            assert result["audit"]["manifest_sha256"]
            quality = result["validation_review"]
            assert (
                Path(quality["report"]).is_file()
                and quality["scanned"] - sum(quality["losses"].values()) == 1000
            )
            assert Path(run["directory"]) / window.space.run["results"][0] == Path(
                result["result"]["report"]
            )
            duplicate = await call(
                client,
                "publish_result",
                run_id=run["id"],
                result=result["result"]["report"],
                message="重复登记",
            )
            assert duplicate["results"] == window.space.run["results"] and len(duplicate["results"]) == 1
            task2 = await call(client, "run_analysis", run_id=run["id"], kind="study", params=params)
            await call(client, "cancel_analysis", run_id=run["id"], job_id=task2["job_id"])
            end = time.monotonic() + 45
            while time.monotonic() < end:
                final = await call(client, "analysis_status", run_id=run["id"], job_id=task2["job_id"])
                if final["state"] != "running":
                    break
            assert final["state"] == "cancelled" and len(window.space.run["results"]) == 1
            await call(
                client, "finish_run", run_id=run["id"], state="completed", message="历史数据分析完成"
            )
            assert RunAnalysis().status(window.space.last, task["job_id"]) == result
            assert (await call(client, "experiment_tasks"))["analyses"][0]["state"] == "cancelled"
            root = Path(run["directory"])
            await call(client, "run_history", True, experiment_id="wrong")
            history = await call(client, "run_history", experiment_id=run["experiment_id"])
            assert history["runs"][0]["index"] == str(root / "Report/LabFlow.html")
            page = (root / window.space.last["index"]).read_text()
            assert "1,000 / 1,000" in page and "取消" in page
            check = await call(client, "audit_run", directory=str(root))
            assert check["studies"][0]["valid"] == 1000 and check["context_verified"]
            assert check["other_jobs"][0]["state"] == "cancelled"
            await call(client, "audit_run", True, directory=str(root), local_only=True)
            receipt = Path(task["directory"]) / "status.json"
            original = receipt.read_bytes()
            receipt.write_bytes(original + b" ")
            await call(client, "audit_run", True, directory=str(root))
            receipt.write_bytes(original)
            quality_file = Path(quality["report"])
            original = quality_file.read_bytes()
            quality_file.write_bytes(original + b" ")
            await call(client, "audit_run", True, directory=str(root))
            quality_file.write_bytes(original)
            req = Path(task["directory"]) / "request.json"
            original = req.read_bytes()
            req.write_bytes(original + b" ")
            await call(client, "audit_run", True, directory=str(root))
            req.write_bytes(original)
            ctx = root / "Metadata/context.json"
            ctx.write_bytes(ctx.read_bytes() + b" ")
            await call(client, "audit_run", True, directory=str(root))

    try:
        asyncio.run(perform())
    finally:
        window.canvas.tasks.analysis.cancel()
        window.canvas.tasks.analysis.pool.shutdown()
        window.canvas.tasks.analysis.collect(window.space)
        if window.space.run:
            window.space.update(run["id"], "测试退出", state="cancelled")
        window.close()
