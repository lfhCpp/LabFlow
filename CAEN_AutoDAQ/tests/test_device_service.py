"""Service, actual clients, and file validation only. No device opens."""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from labflow.devices import Connection, DeviceProfile, catalog, store
from labflow.workspace import Workspace


def test_profile_schema():
    addresses = dict(
        caen_usb="0",
        visa_usb="USB0::0x0000::0x0000::UNASSIGNED::INSTR",
        visa_tcpip="TCPIP0::instrument.invalid::inst0::INSTR",
        tcp_socket="instrument.invalid:5025",
        serial="/dev/ttyUSB0",
    )
    for kind, address in addresses.items():
        c = Connection(type=kind, address=address)
        assert Connection.model_validate_json(c.model_dump_json()) == c
    for kind, address in (
        ("caen_usb", "-1"),
        ("serial", "/tmp/port"),
        ("tcp_socket", "instrument.invalid:70000"),
        ("visa_usb", "ASRL1::INSTR"),
    ):
        with pytest.raises(ValueError):
            Connection(type=kind, address=address)
    from labflow.topology import LIBRARY, Instrument

    doc = LIBRARY["scope"].model_dump()
    doc.pop("monitor", None)
    doc.pop("driver")
    doc.pop("interface")
    doc.pop("operations", None)
    doc.update(adapter="scpi", capabilities=[], queries={"frequency": "FREQ?"})
    assert Instrument.model_validate(doc).actions == ["identify", "frequency"]
    for invalid in ("FREQ 1", "*RST", "FREQ?;OUTP ON", "FREQ?\nOUTP?"):
        with pytest.raises(ValueError):
            Instrument.model_validate(dict(doc, queries={"example": invalid}))


def test_service_clients(tmp_path, monkeypatch):
    from caen_autodaq.devices.client import rpc, status
    from caen_autodaq.gui import W, Window
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    w = Workspace()
    w.select(tmp_path / "实验")
    profile = DeviceProfile(
        id="profile01",
        name="待配置",
        instrument="scope",
        serial="UNASSIGNED",
        connection={"type": "visa_tcpip", "address": "TCPIP0::instrument.invalid::inst0::INSTR"},
    )
    file = Path(store(profile))
    assert catalog()[2][profile.id] == profile
    with pytest.raises(ValueError):
        store(profile)
    assert "ports" not in json.loads(file.read_text())

    def cli(*args):
        return json.loads(subprocess.check_output([sys.executable, "-m", "labflow", *args], timeout=20))

    proc = subprocess.Popen([sys.executable, "-m", "labflow", "service", "run"])
    try:
        for _ in range(120):
            if status()["running"]:
                break
            time.sleep(0.08)
        assert status()["pid"] == proc.pid
        instance = status()["instance"]
        assert cli("devices", "summary")["devices"][profile.id]["state"] == "disconnected"
        assert not cli("devices", "wait", "--seconds", "0")["events"]
        assert cli("service", "start")["instance"] == instance
        assert cli("devices", "list", "--json")["service"]["instance"] == instance
        assert cli("device", "describe", "profile01")["profile"]["serial"] == "UNASSIGNED"
        assert not cli("device", "state", "profile01")["link"]
        assert cli("devices", "validate", str(file))["valid"]
        with pytest.raises(RuntimeError):
            rpc("call", key=profile.id, action="capture")
        app = W.QApplication.instance() or W.QApplication([])
        desk = Window()
        desk.show()
        desk.poll_devices()
        desk.manage_devices()
        app.processEvents()
        manager = desk.device_manager
        assert manager.isVisible() and manager.table.topLevelItemCount() == 1
        manager.table.setCurrentItem(manager.items["profile01"])
        assert manager.controls["type"].currentData() == "visa_tcpip"
        assert desk.canvas.snapshot()["device_service"]["instance"] == instance
        assert desk.close()
        app.processEvents()
        assert status()["instance"] == instance

        async def inspect():
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "labflow", "mcp"], env=dict(os.environ)
            )
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                for name, args in [
                    ("get_lab_state", {}),
                    ("get_state_changes", {"cursor": ""}),
                    ("wait_for_event", {"cursor": "", "timeout_s": 0}),
                    ("get_device_history", {"device": profile.id}),
                ]:
                    response = await client.call_tool(name, args)
                    assert not response.isError and "cursor" in json.loads(response.content[0].text)
                result = await client.call_tool("list_devices", {})
                assert json.loads(result.content[0].text)["service"]["instance"] == instance
                result = await client.call_tool("device_state", {"device": profile.id})
                assert not json.loads(result.content[0].text)["link"]
                assert (
                    await client.call_tool("device_call", {"device": profile.id, "operation": "capture"})
                ).isError

        asyncio.run(inspect())
        assert cli("service", "stop")["stopping"]
        assert proc.wait(timeout=6) == 0
        assert not status()["running"]
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)


def test_offline_endpoint_planning(tmp_path, monkeypatch):
    from caen_autodaq.devices.api import connection_plan
    from labflow.assisted import digest, endpoint, remember, trusted

    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    Workspace().select(tmp_path / "lab")
    lan = endpoint("192.0.2.1")
    assert lan.address == "TCPIP0::192.0.2.1::inst0::INSTR"
    assert endpoint("instrument.invalid:5025").type == "tcp_socket"
    assert endpoint("/dev/ttyACM0").type == "serial"
    with pytest.raises(ValueError):
        endpoint("300.0.0.1")
    with pytest.raises(ValueError):
        endpoint("instrument.invalid:0")
    p = DeviceProfile(
        id="registration", name="登记", instrument="supply", serial="UNASSIGNED", connection=lan
    )
    store(p)
    with pytest.raises(ValueError, match="仅登记"):
        connection_plan(p.id)
    assert trusted() == {}
    plan = dict(profile=p.model_dump())
    remember(p.id, plan)
    assert trusted()[p.id] == digest(plan)
    assert trusted()[p.id] != digest(dict(plan, changed=True))
    remember(p.id)
    assert trusted() == {}
