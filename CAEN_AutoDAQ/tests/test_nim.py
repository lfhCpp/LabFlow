"""Offline contract checks only. No hardware or fabricated readbacks."""

from pathlib import Path

import pytest
from caen_autodaq.devices.monitors import caen_command
from labflow.exchange import driver_contract
from labflow.topology import HV_DRIVERS, LIBRARY, MONITORS
from labflow.workspace import Workspace, save


@pytest.mark.parametrize("driver", MONITORS)
def test_nim_contract(driver):
    m = LIBRARY[driver].model_dump()
    cfg = dict(type="serial", address="/dev/serial/by-id/UNASSIGNED", termination="CRLF")
    if driver == "n1081b":
        cfg = dict(type="tcp_socket", address="192.168.0.1:8080")
    p = dict(
        id="unassigned",
        instrument=driver,
        name="Unassigned",
        serial="00000",
        model="MHV-4" if driver == "mhv4" else driver.upper(),
        connection=cfg,
    )
    if driver in HV_DRIVERS:
        p["board_address"] = 31
    result = driver_contract(m, p)
    assert set(result["capabilities"]["actions"]) == {"identify", "monitor"}
    for patch in [
        dict(model="other"),
        dict(board_address=32),
        dict(connection=dict(type="caen_usb", address="0")),
    ]:
        with pytest.raises(ValueError):
            driver_contract(m, dict(p, **patch))


def test_commands():
    assert caen_command(0, "BDNAME") == "$BD:00,CMD:MON,PAR:BDNAME"
    assert caen_command(31, "VMON") == "$BD:31,CMD:MON,CH:4,PAR:VMON"
    for field in ("ON", "SET", "VSET", "VMON,VAL:1"):
        with pytest.raises(ValueError):
            caen_command(0, field)


def test_upgrade(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    folder = tmp_path / "Instruments"
    folder.mkdir()
    save(folder / "Library.json", dict(version=1, seeded=True))
    local = folder / "mhv4.instrument.json"
    save(local, dict(LIBRARY["mhv4"].model_dump(), name="Local"))
    w = Workspace()
    w.select(tmp_path, False)
    assert w.models["mhv4"].name == "Local" and "scope" not in w.models
    assert len(w.models["n1081b"].ports) == 40
    assert len(w.models["mpr16"].ports) == 37 and not w.models["mpr16"].actions
    Path(folder / "mpr16.instrument.json").unlink()
    w.select(tmp_path, False)
    assert "mpr16" not in w.models


def test_bias_warning_keeps_wire():
    from labflow.topology import Layout

    graph, hv = Layout().edit("add", kind="mhv4", x=0, y=0)
    graph, pre = graph.edit("add", kind="mpr16", x=300, y=0)
    graph, key = graph.edit("wire", source=hv, output="HV0", target=pre, input="BIAS")
    assert graph.cables[0].id == key and "400 V" in graph.warnings[key][0]
