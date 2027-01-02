"""No transports, simulated hardware, or measurements. Policy and local service only."""

import os
import subprocess
import sys
import threading
import time

import pytest
from caen_autodaq.devices import client, scan
from caen_autodaq.devices.permit import Limits
from caen_autodaq.devices.server import Hub
from caen_autodaq.mcp import core
from labflow import operation_guard
from labflow.topology import LIBRARY

COMMON = dict(node="a", channel=0, current_ua=1, stable_s=1, output_s=30)
RANGE = dict(first_v=2, min_v=1, max_v=4, max_step_v=1, max_points=3)


def test_sequence():
    fixed = scan.Scan(**COMMON, points=[2, 4, 1])
    fixed.check("hv_voltage", dict(channel=0, value=2), -1, None)
    fixed.check("hv_enable", fixed.enable(), -1, None)
    fixed.check("hv_adjust", dict(channel=0, step=0, voltage_v=4), 0, 2)
    for action, args, index in (
        ("hv_voltage", dict(channel=0, value=3), -1),
        ("hv_enable", dict(fixed.enable(), current_ua=2), -1),
        ("hv_enable", fixed.enable(), 0),
        ("hv_adjust", dict(channel=0, step=0, voltage_v=1), 0),
        ("hv_adjust", dict(channel=1, step=0, voltage_v=4), 0),
        ("hv_adjust", dict(channel=0, step=0, voltage_v=4), 1),
        ("hv_adjust", dict(channel=0, step=2, voltage_v=4), 2),
        ("hv_ramp_up", dict(channel=0, value=1), 0),
    ):
        with pytest.raises(PermissionError):
            fixed.check(action, args, index, 2)


def test_range_and_schema():
    rule = scan.Scan(**COMMON, **RANGE)
    rule.check("hv_adjust", dict(channel=0, step=0, voltage_v=3), 0, 2)
    rule.check("hv_adjust", dict(channel=0, step=1, voltage_v=2.1), 1, 3.1)
    for before, after, i in [(2, 3.1, 0), (3.9, 4.1, 1), (1.1, 0.9, 1), (2, 3, 2), (3, 3, 1)]:
        with pytest.raises(PermissionError):
            rule.check("hv_adjust", dict(channel=0, step=i, voltage_v=after), i, before)
    for extra in (
        dict(points=[]),
        dict(points=[1, 1]),
        dict(points=[1, float("nan")]),
        dict(first_v=1),
        dict(RANGE, points=[1]),
        dict(RANGE, max_points=True),
    ):
        with pytest.raises(ValueError):
            scan.Scan(**COMMON, **extra)
    valid = Limits(minutes=1, seconds=1, starts=3, targets=10, scan=rule)
    for patch in [
        dict(threshold=dict(group=0, minimum=1, maximum=2, writes=1)),
        dict(scan=dict(rule.model_dump(), output_s=61)),
    ]:
        with pytest.raises(ValueError):
            Limits.model_validate(dict(valid.model_dump(), **patch))
    assert "scan" in core.get_capabilities(topic="authorization")["params"]["limits"]["properties"]
    assert all(m.emergency_stop for m in LIBRARY.values() if m.adapter == "plugin")
    assert LIBRARY["n1410"].emergency_stop == "none"
    assert LIBRARY["n1470"].emergency_stop == "ramp_off"
    assert LIBRARY["dt5740"].emergency_stop == "stop_capture"
    assert LIBRARY["dg1000z"].emergency_stop == "output_off"


def test_latch_priority_persistence(tmp_path, monkeypatch):
    monkeypatch.setattr(operation_guard, "location", lambda: tmp_path)
    hub = Hub()
    epoch = hub.latch.epoch
    token = threading.Event()
    hub.tasks["policy"] = token
    hub.grant = dict(token="obsolete")
    with hub.gate:
        assert hub.dispatch(dict(op="emergency_stop"), None)["latched"]
    assert hub.grant is None and token.is_set()
    assert Hub().latch.active
    with pytest.raises(PermissionError):
        hub.latch.check(epoch)
    with pytest.raises(PermissionError):
        hub.dispatch(dict(op="local_review", approved=True), None)
    for op, action in [
        ("grant", ""),
        ("budget_start", ""),
        ("caen", "start"),
        ("caen", "threshold"),
        ("call", "hv_adjust"),
        ("call", "hv_enable"),
        ("call", "burst"),
    ]:
        with pytest.raises(PermissionError):
            hub.dispatch(dict(op=op, action=action), None)


def test_idle_service_restart(tmp_path, monkeypatch):
    # Private home AND socket. Never talk to a real running service.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "settings.json"))
    import tempfile

    with tempfile.TemporaryDirectory(dir="/tmp") as run:
        monkeypatch.setenv("XDG_RUNTIME_DIR", run)
        assert client.endpoint().startswith(run + "/")
        for attempt in range(2):
            proc = subprocess.Popen(
                [sys.executable, "-m", "caen_autodaq.devices.server"], env=os.environ.copy()
            )
            try:
                for _ in range(100):
                    if proc.poll() is not None or client.status()["running"]:
                        break
                    time.sleep(0.05)
                state = client.rpc("status")
                assert state["links"] == {} and state["protocol"] == 24
                assert state["emergency"]["latched"] == bool(attempt)
                assert client.rpc("emergency_stop")["latched"]
                with pytest.raises(RuntimeError):
                    client.rpc("budget_start")
                with pytest.raises(RuntimeError):
                    client.rpc("reset", approved=True)
                assert client.rpc("status")["emergency"]["latched"]
                client.rpc("shutdown")
                assert proc.wait(5) == 0
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(5)


def test_heartbeat_and_revocation_without_hardware(tmp_path, monkeypatch):
    monkeypatch.setattr(operation_guard, "location", lambda: tmp_path)
    hub = Hub()
    hub.grant = dict(
        token="lease",
        bias={"key": "policy"},
        heartbeat=time.monotonic() - 1,
        deadline=time.monotonic() + 10,
        idle_deadline=time.monotonic() + 10,
    )
    with pytest.raises(PermissionError):
        hub.dispatch(dict(op="supervisor_alive", token="lease"), None)
    task = threading.Event()
    hub.tasks["policy"] = task
    scan.watch(hub)
    assert hub.grant is None and task.is_set()


def test_no_automatic_exceptions(tmp_path, monkeypatch):
    monkeypatch.setattr(operation_guard, "location", lambda: tmp_path)
    hub = Hub()
    for action in ["hv_adjust", "hv_enable", "hv_voltage", "hv_current", "burst"]:
        with pytest.raises(PermissionError):
            hub.dispatch(dict(op="call", action=action, key="none", scan_token="old"), None)
    assert not {"reset", "local_review", "clear_stop"}.intersection(core.actions("stop"))


def test_declare_stop(tmp_path):
    from labflow.topology import SEEDS, load_definition, read_json
    from labflow.workspace import save

    name = "n1470.instrument.json"
    doc = read_json(SEEDS / name)
    doc.pop("emergency_stop")
    save(tmp_path / name, doc)
    with pytest.raises(ValueError, match="emergency_stop"):
        load_definition(tmp_path / name)
