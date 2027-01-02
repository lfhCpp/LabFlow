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


def test_live_bias_contract_and_closed_gate():
    from labflow.bias import ramp_plan, ramp_timeout

    assert ramp_timeout(1, 101, 1, 2) == 125
    assert ramp_timeout(101, 1, 1, 2) == 65
    assert ramp_timeout(101, 100, 1, 2) == 20
    assert ramp_plan(1, 101, 101, 1, 2, 104, 3) == 125
    for change in ((1, 101, 101, 1, 2, 103, 3), (1, 101, 100, 1, 2, 500, 3), (1, 1.01, 100, 1, 2, 40, 3)):
        with pytest.raises(PermissionError):
            ramp_plan(*change)
    for x in (0, -1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            ramp_timeout(1, 2, x, 1)
    for name in ("n1410", "n1471h", "dg1000z"):
        assert "hv_adjust" not in LIBRARY[name].actions
    for name in ("n1419", "n1470", "n1471", "mhv4"):
        op = LIBRARY[name].operations["hv_adjust"]
        assert op.policy.lifecycle == "adjust"
        params = dict(channel=1, step=0, output_id="a" * 32, voltage_v=1)
        op.check(params)
        for change in (
            dict(output_id=""),
            dict(step=-1),
            dict(step=True),
            dict(channel=4),
            dict(voltage_v=0),
            dict(current_ua=1),
            dict(seconds=20),
            dict(polarity="+"),
        ):
            with pytest.raises(ValueError):
                op.check(dict(params, **change))
        with pytest.raises(ValueError):
            Hub().dispatch(dict(op="call", action="hv_adjust", key="none", params=params), None)


def test_point_wait_schema(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    Workspace().select(tmp_path / "workspace")
    for state, step in (("off", 0), ("stable", -1), ("stable", False), ("stable", "1")):
        with pytest.raises(ValueError):
            wait(device="none", timeout_s=0, condition=dict(state=state, output_id="a" * 32, step=step))


def test_point_is_bound_to_output_and_channel():
    from caen_autodaq.devices.outputs import match_point

    params = dict(channel=1, step=3, output_id="a" * 32, voltage_v=2)
    match_point(params, "a" * 32, 3, 1, 1)
    for invalid in (
        dict(step=2),
        dict(step=4),
        dict(output_id="b" * 32),
        dict(channel=0),
        dict(voltage_v=1),
    ):
        with pytest.raises(PermissionError):
            match_point(dict(params, **invalid), "a" * 32, 3, 1, 1)
