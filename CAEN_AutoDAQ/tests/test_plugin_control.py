"""Offline contract, allowlist, parser and SDK surface checks only."""

from types import SimpleNamespace

import pytest
from caen_autodaq.devices import plugins
from caen_autodaq.devices.observe import capability_report
from labflow.devices import BiasLimit
from labflow.Drivers import caen_n14xx as hv
from labflow.Drivers import mesytec_mhv4 as mhv
from labflow.topology import LIBRARY, SEEDS


@pytest.mark.parametrize("key", ["n1419", "n1470", "n1471", "mhv4"])
def test_bias_operations(key):
    model = LIBRARY[key]
    plugin, _ = plugins.load_reviewed(SEEDS.parent, model)
    assert capability_report(model)["by_effect"]["output"] == ["hv_hold", "hv_enable", "hv_adjust"]
    assert model.operations["hv_hold"].policy.recovery == "off"
    assert callable(plugin.cleanup) and callable(plugin.verify_off)
    for name, op in model.operations.items():
        assert op.policy.readback == "verify" and op.policy.retry == "never"
        if name != "hv_ramp":
            field = next(p for p in op.parameters if p.key == "channel")
            for v in (-1, 4, True, "1", 1.5):
                with pytest.raises(ValueError):
                    field.check(v)
    for v in (0, 31, True, float("nan")):
        with pytest.raises(ValueError):
            model.operations["hv_hold"].check(dict(channel=0, voltage_v=1, current_ua=1, seconds=v))


@pytest.mark.parametrize("key", ["n1410", "n1471h"])
def test_family_pending(key):
    assert capability_report(LIBRARY[key])["access"] == "read_only"
    assert key.upper() not in hv._RATINGS


@pytest.mark.parametrize(
    "change",
    [
        dict(voltage_v=-1),
        dict(current_ua=0),
        dict(polarity="either"),
        dict(ramp_v_s=0),
        dict(voltage_v=float("inf")),
    ],
)
def test_inhibit_invalid_limit(change):
    with pytest.raises(ValueError):
        BiasLimit.model_validate(
            dict(dict(voltage_v=1, current_ua=1, polarity="+", ramp_v_s=1), **change)
        )


@pytest.mark.parametrize("reply", ["0", "OFF", "V", "0 mV", "NaN V", "1 V 2 V", "1.0e1 V"])
def test_mhv_requires_explicit_units(reply):
    with pytest.raises(OSError):
        mhv._number(reply, "V")


def test_mhv_units():
    assert mhv._number("1000 nA", "nA|uA") == 1
    assert mhv._number("1 uA", "nA|uA") == 1
    assert mhv._number("100 V/s", "V/s") == 100
    assert mhv._CHANGES["hv_voltage"][2] == 10 and mhv._CHANGES["hv_current"][2] == 1000


@pytest.mark.parametrize("key", ["scope", "ds1000z", "infiniivision3000t", "generator", "dg1000z"])
def test_visa_command_mapping(key):
    m = LIBRARY[key]
    module, _ = plugins.load_reviewed(SEEDS.parent, m)
    p = SimpleNamespace(instrument=key)
    info = dict(
        model={
            "scope": "MDO3024",
            "generator": "AFG31022",
            "ds1000z": "DS1054Z",
            "dg1000z": "DG1022Z",
            "infiniivision3000t": "DSOX3024T",
        }[key]
    )
    if "vertical" in m.actions:
        cmds = module._commands(p, info, "vertical", dict(channel=2, offset_v=0.1, volts_div=0.2))
        assert len(cmds) == 2 and any("OFFS" in k for k in cmds)
        assert (
            len(module._commands(p, info, "edge_trigger", dict(channel=1, slope="fall", level_v=0.1)))
            == 4
        )
    else:
        args = dict(channel=1, hz=1000, shape="SIN", offset_v=0, vpp=0.1)
        assert len(module._commands(p, info, "signal_setup", args)) == 4
        with pytest.raises(ValueError):
            module._commands(p, info, "signal_setup", dict(args, offset_v=0.5))


def test_sdk_surface():
    hw = pytest.importorskip("_caen_hw")
    assert hasattr(hw.Device, "set_acquisition")


def test_digitizer_bounds():
    for m in LIBRARY.values():
        if m.role == "caen_dig2":
            with pytest.raises(ValueError):
                m.operations["enable_channel"].check(dict(channel=64, value=True))
    with pytest.raises(ValueError):
        LIBRARY["dt5740"].operations["set_group_mask"].check(dict(value=0))


def test_live_adjustment_policy_math():
    # Input bounds only. No transport, simulated board or measurement.
    p = SimpleNamespace(model="N1470")
    bounds = dict(limits=dict(voltage_v=201), MAXV=200, RUP=1, RDW=2)
    assert hv.adjustment_plan(p, bounds, 100, 200, 150, 3) == 125
    assert hv.adjustment_plan(p, bounds, 200, 100, 150, 3) == 65
    for target in (100.1, 200.2, 0):
        with pytest.raises(PermissionError):
            hv.adjustment_plan(p, bounds, 100, target, 150, 3)
    limits = dict(limits=dict(voltage_v=200), limit_v=201, speed=5)
    assert mhv.adjustment_plan(None, limits, 50, 200, 40, 3) == 41
    with pytest.raises(PermissionError):
        mhv.adjustment_plan(None, limits, 50, 201, 40, 3)
