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


@pytest.mark.parametrize("archive", [False, True])
def test_core_desktop(tmp_path, monkeypatch, archive):
    if archive and not os.environ.get("AUTODAQ_REAL_H5"):
        pytest.skip("requires real archive")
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
            wiring = await call("record", dict(operation="channel_map", params=dict(node="daq")))
            assert wiring["revision"] == ctx["revision"] and wiring["port_groups"]["CH"][0] == "CH0"
            assert (
                await client.call_tool(
                    "execute",
                    dict(
                        action="edit_experiment",
                        params=dict(
                            revision=ctx["revision"],
                            operation="group",
                            params=dict(name="test", members=["det", "daq"]),
                        ),
                    ),
                )
            ).isError
            assert (await client.call_tool("record", dict(operation="authorize", params={}))).isError
            assert (await call("get_capabilities", dict(instrument="dt5740")))["actions"]["configure"][
                "contract"
            ]["readback"] == "verify"
            hv = await call("get_capabilities", dict(instrument="n1419"))
            assert hv["capability_report"]["by_effect"]["output"] == ["hv_hold", "hv_enable", "hv_adjust"]
            assert hv["actions"]["hv_voltage"]["approval"] == "operator"
            state = await call("get_state", {})
            page = await call(
                "wait_for_event", dict(cursor=state["cursor"], timeout_s=0, condition={"state": "alert"})
            )
            assert page["reason"] == "timeout" and not page["matched"]
            if not archive:
                assert len(window.canvas.snapshot()["library"]) == len({n["kind"] for n in ctx["nodes"]})
                found = await call("get_capabilities", dict(topic="models", query="hv_enable", limit=1))
                assert found["total"] == 4 and found["next_offset"] == 1
                one = await call("get_capabilities", dict(instrument="n1419", operation="hv_enable"))
                assert one["contract"]["lifecycle"] == "maintained"
                # Grow only the metadata catalog. No communication plugins or device sessions.
                folder = window.space.path / "Instruments"
                entry = read_json(folder / "amp.instrument.json")
                for i in range(1000):
                    key = f"passive_{i:04}"
                    (folder / (key + ".instrument.json")).write_text(json.dumps(dict(entry, id=key)))
                window.space.reload()
                assert len(window.space.models) >= 1000
                again = await call("get_context", {})
                assert (
                    again["nodes"] == ctx["nodes"]
                    and again["state"]["devices"] == ctx["state"]["devices"]
                )
                sizes = [
                    len(json.dumps(c, ensure_ascii=False, separators=(",", ":")).encode())
                    for c in (ctx, again)
                ]
                print("Canvas context bytes before/after:", sizes)
                assert abs(sizes[0] - sizes[1]) < 100
                assert "passive_" not in json.dumps(again)
                # Request the actual import schema, then reassemble via the same stdio session.
                large = await call("record", dict(operation="driver_contract"))
                if large.get("oversize"):
                    part = await call("get_data", dict(operation="result_page", params=large["params"]))
                    assert part["json_text"].startswith("{") and part["next_offset"]
                return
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
