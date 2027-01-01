"""Pure policy math, locks and local event delivery. No instrument emulation."""

import threading

import pytest
from caen_autodaq.devices.outputs import CurrentWatch
from caen_autodaq.devices.plugins import load_reviewed
from caen_autodaq.devices.server import Hub
from caen_autodaq.mcp import core
from labflow.telemetry import append, wait
from labflow.topology import LIBRARY, SEEDS, Operation
from labflow.workspace import Workspace


def test_advisory_math():
    # Dimensionless boundary cases, not detector measurements.
    watch = CurrentWatch(2, 4)
    for i in range(5):
        assert watch.update(i, i, False) is None
    assert not watch.window
    for i in range(5):
        assert watch.update(i, i, True) is None
    assert watch.baseline == 2
    assert watch.update(6, 5, True) is None
    assert watch.update(7, 2, True) is None
    assert watch.update(8, 5, True) is None
    assert watch.update(12, 5, True)["duration_s"] == 4
    assert watch.update(13, 6, True) is None
    watch.update(14, None, False)
    assert watch.baseline is None
    assert CurrentWatch(None, 5).update(0, 10, True) is None


def test_device_mutex():
    hub = Hub()
    with hub.monitor.lock("a"):
        assert not hub.monitor.lock("a").acquire(blocking=False)
        with hub.monitor.lock("b"):
            assert not hub.gate.locked()
    with pytest.raises(ValueError):
        hub.dispatch(dict(op="release_output", key="none", output_id="stale"), None)


@pytest.mark.parametrize("name", ["n1419", "n1470", "n1471", "mhv4", "dg1000z"])
def test_maintained_contract(name):
    model = LIBRARY[name]
    action = "signal_enable" if name == "dg1000z" else "hv_enable"
    op = model.operations[action]
    assert op.policy.lifecycle == "maintained"
    assert op.policy.recovery == "off" and op.policy.readback == "verify"
    mod, _ = load_reviewed(SEEDS.parent, model)
    assert callable(mod.sustain)
    doc = op.model_dump()
    doc["policy"]["effect"] = "configure"
    with pytest.raises(ValueError):
        Operation.model_validate(doc)
    args = dict(channel=1, seconds=10, stable_s=3)
    if action == "hv_enable":
        args.update(current_ua=1, voltage_v=1)
    op.check(args)
    for invalid in [dict(seconds=3601), dict(stable_s=10), dict(stable_s=0)]:
        with pytest.raises(ValueError):
            op.check(dict(args, **invalid))


def test_cross_device_interrupt(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    Workspace().select(tmp_path / "workspace")
    for _ in range(25):
        append(tmp_path / "workspace", "test_backlog", "other", test_only=True)
    result = []

    def waiter():
        result.append(wait(timeout_s=3, device="other", condition={"state": "alert"}))

    t = threading.Thread(target=waiter)
    t.start()
    append(tmp_path / "workspace", "current_warning", "policy_test", test_only=True)
    t.join(5)
    page = result[0]
    assert not page["matched"] and page["reason"] == "alert"
    assert page["events"][0]["device"] == "policy_test"
    assert wait(page["cursor"], timeout_s=0)["reason"] == "timeout"
    with pytest.raises(ValueError):
        wait(timeout_s=0, condition={"state": "stable"})
    with pytest.raises(ValueError):
        wait(timeout_s=0, condition={"state": "eval"})
    with pytest.raises(PermissionError):
        monkeypatch.setenv("AUTODAQ_PERMISSION", "read-only")
        core.stop("release_output", dict(device="test", output_id="invalid"))
