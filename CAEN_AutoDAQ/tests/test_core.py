"""Compact MCP, local contracts and archived measurements only."""

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from caen_autodaq.devices.permit import Limits
from caen_autodaq.mcp import core
from labflow import analyzers
from labflow.topology import Operation, read_json
from labflow.workspace import Workspace


def test_bounds():
    limits = Limits(
        minutes=10,
        seconds=60,
        targets=10000,
        starts=10,
        threshold=dict(minimum=10, maximum=100, group=0, writes=4),
        raw_mib=500,
    )
    limits.threshold.check(dict(group=0, threshold=10))
    for bad in [
        dict(group=1, threshold=60),
        dict(group=False, threshold=10),
        dict(group=0, threshold=101),
        dict(group=0, threshold=9),
        dict(group=0, threshold=40, other=0),
    ]:
        with pytest.raises(PermissionError):
            limits.threshold.check(bad)
    for patch in [
        dict(raw_mib=0),
        dict(threshold=dict(group=0, minimum=100, maximum=0, writes=1)),
        dict(threshold=dict(group=0, minimum=10, maximum=100, writes=0)),
    ]:
        with pytest.raises(ValueError):
            Limits.model_validate(dict(limits.model_dump(), **patch))
    with pytest.raises(ValueError):
        Operation(
            label="Unverified",
            policy=dict(effect="output", readback="unavailable", recovery="manual", conditions="Unknown"),
        )


def test_describe(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "settings.json"))
    w = Workspace()
    w.select(tmp_path / "root")
    for group in core.ROUTES:
        for name in core.actions(group):
            assert core.get_capabilities(topic=group, operation=name)["params"]
    for name in ("baseline", "crrc", "trapezoid"):
        assert analyzers.describe(name)[0]["trusted"]
    path = w.path / "AnalysisPlugins/crrc.py"
    path.write_text(path.read_text() + "\nraise RuntimeError('Never import at discovery')\n")
    assert not analyzers.inventory()["plugins"]["crrc"]["trusted"]
    with pytest.raises(PermissionError):
        analyzers.run("crrc", {}, {})
    w.select(w.path)
    assert "Never import" in path.read_text()
    with pytest.raises(ValueError):
        core.get_data("start_acquisition", {})
    with pytest.raises(ValueError):
        core.analyze("__import__", {})


def test_core_desktop(tmp_path, monkeypatch):
    from caen_autodaq.gui import W, Window
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = W.QApplication.instance() or W.QApplication([])
    window = Window()
    window.select_root(tmp_path / "lab")
    window.canvas.new(Path(__file__).parents[1] / "configs/wiring.example.json")
    window.show()

    async def inspect():
        params = StdioServerParameters(
            command=str(Path(__file__).parents[2] / "LabFlow"),
            args=["mcp"],
            env=dict(os.environ, AUTODAQ_PERMISSION="read-only"),
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            assert len((await client.list_tools()).tools) == 10

            async def call(name, args):
                f = asyncio.create_task(client.call_tool(name, args))
                deadline = time.monotonic() + 15
                while not f.done() and time.monotonic() < deadline:
                    app.processEvents()
                    await asyncio.sleep(0.01)
                assert f.done()
                result = await f
                assert not result.isError, result
                return json.loads(result.content[0].text)

            ctx = await call("get_context", {})
            assert ctx["desktop"] and len(ctx["cables"]) == 5 and len(ctx["nodes"]) == 6
            assert ctx["permission"] == "read-only" and ctx["authorization"] is None
            assert (await client.call_tool("record", dict(operation="authorize", params={}))).isError
            assert (await call("get_capabilities", dict(instrument="dt5740")))["actions"]["configure"][
                "contract"
            ]["readback"] == "verify"
            hv = await call("get_capabilities", dict(instrument="n1419"))
            assert hv["capability_report"]["by_effect"]["output"] == ["hv_hold", "hv_enable"]
            assert hv["actions"]["hv_voltage"]["approval"] == "operator"
            state = await call("get_state", {})
            page = await call(
                "wait_for_event", dict(cursor=state["cursor"], timeout_s=0, condition={"state": "alert"})
            )
            assert page["reason"] == "timeout" and not page["matched"]
            src = os.environ.get("AUTODAQ_REAL_H5")
            if not src:
                pytest.skip("requires real archive")
            source = dict(path=src, row=13, trace="samples", sample_rate_hz=500e6)
            part = await call(
                "get_data", dict(operation="trace_window", params=dict(source=source, count=8))
            )
            assert part["next_offset"] == 8 and part["schema"] == "labflow.waveform.v1"
            for name, parameters in [
                ("baseline", dict(pre=512)),
                ("trapezoid", dict(sign=1, pre=512, rise=32, flat=12)),
                ("crrc", dict(sign=1, pre=512)),
            ]:
                res = await call(
                    "analyze",
                    dict(
                        operation="plugin", params=dict(name=name, parameters=parameters, source=source)
                    ),
                )
                assert read_json(Path(res["file"]))["source"]["sha256"] == part["sha256"]
            assert res["result"]["shaper"]["rc"] == 250

    try:
        asyncio.run(inspect())
    finally:
        window.canvas.dirty = False
        window.close()
        app.processEvents()
