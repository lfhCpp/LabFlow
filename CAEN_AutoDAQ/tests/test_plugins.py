"""Offline driver declarations and real archived traces only."""

import json
import os
import shutil
from pathlib import Path

import jsonschema
import pytest
from caen_autodaq.devices import plugins
from caen_autodaq.devices.observe import capabilities
from labflow.exchange import driver_contract
from labflow.instruments import ADAPTERS, Upload
from labflow.topology import Instrument
from labflow.wave_records import prepare_waveform

DOC = Path(__file__).resolve().parents[1] / "docs/drivers-v1"


def test_plugin(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    raw = json.loads((DOC / "examples/ds1054z_read.instrument.json").read_text())
    jsonschema.validate(raw, json.loads((DOC / "instrument.schema.json").read_text()))
    m = Instrument.model_validate(raw)
    driver_contract(raw)
    assert capabilities(m)["actions"]["read_transfer"]["approval"] == "operator"
    assert m.actions == ["identify", "read_transfer"]
    op = m.operations["read_transfer"]
    op.check(dict(field="source"))
    for bad in [{}, {"field": "*IDN?"}, {"field": "mode", "value": True}]:
        with pytest.raises(ValueError):
            op.check(bad)
    for changes in [
        dict(driver="../bad"),
        dict(operations={"start": op.model_dump()}),
        dict(adapter="scope"),
    ]:
        with pytest.raises(ValueError):
            Instrument.model_validate(dict(raw, **changes))
    folder = tmp_path / "Drivers"
    folder.mkdir()
    path = folder / "rigol_read.py"
    shutil.copy(DOC / "examples" / path.name, path)
    state = plugins.describe(tmp_path, m)
    assert not state["trusted"]
    with pytest.raises(PermissionError):
        plugins.load_reviewed(tmp_path, m)
    with pytest.raises(PermissionError):
        plugins.authorize(tmp_path, m, state["sha256"], lambda _: False)
    assert plugins.authorize(tmp_path, m, state["sha256"], lambda _: True)["trusted"]
    module, sha = plugins.load_reviewed(tmp_path, m)
    assert sha == state["sha256"] and callable(module.execute)
    assert not plugins.describe(tmp_path, m.model_copy(update={"revision": 2}))["trusted"]
    path.write_text(path.read_text() + "\n# reviewed source changed\n")
    assert not plugins.describe(tmp_path, m)["trusted"]
    with pytest.raises(PermissionError):
        plugins.load_reviewed(tmp_path, m)
    with pytest.raises(PermissionError):
        plugins.authorize(tmp_path, m, state["sha256"], lambda _: True)


def test_all_drivers(tmp_path, monkeypatch):
    from labflow.workspace import Workspace

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    w = Workspace()
    w.select(tmp_path / "Lab")
    assert not w.errors
    for k, m in w.models.items():
        if not m.actions:
            continue
        assert m.adapter == "plugin" and m.driver
        mod, sha = plugins.load_reviewed(w.path, m)
        assert Path(mod.__file__) == w.path / "Drivers" / (m.driver + ".py")
        assert callable(mod.identity) and callable(mod.settings)
        if k in ADAPTERS:
            assert m.role == ADAPTERS[k] and callable(mod.run_reviewed)
        assert plugins.describe(w.path, m)["sha256"] == sha
    script = w.path / "Drivers/visa_bench.py"
    script.write_text(script.read_text() + "\n# local edit\n")
    w.select(w.path)
    with pytest.raises(PermissionError):
        plugins.load_reviewed(w.path, w.models["scope"])
    assert script.read_text().endswith("# local edit\n")
    script.unlink()
    w.select(w.path)
    assert not script.exists()
    with pytest.raises(ValueError):
        plugins.load_reviewed(w.path, w.models["scope"])


def test_migrate_workspace(tmp_path, monkeypatch):
    from labflow.topology import LIBRARY, SEEDS
    from labflow.workspace import Workspace, save

    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    old = tmp_path / "Instruments"
    old.mkdir()
    for key in ("scope", "generator", "dt5740", "dt2740", "n1419"):
        path = old / (key + ".instrument.json")
        obj = json.loads((SEEDS / path.name).read_text())
        obj.pop("monitor", None)
        obj.pop("operations")
        obj.pop("emergency_stop")
        obj["revision"] -= 4 if key == "n1419" else 2
        obj["unknowns"] = obj["unknowns"][:-1]
        obj["adapter"] = obj.pop("interface")
        obj.pop("driver")
        if key == "generator":
            obj["name"] = "Local name"
        save(path, obj)
    w = Workspace()
    w.select(tmp_path)
    assert not w.errors
    for key in ("scope", "dt5740", "dt2740", "n1419"):
        assert json.loads((old / (key + ".instrument.json")).read_text())["adapter"] == "plugin"
        assert w.models[key] == LIBRARY[key]
    assert json.loads((old / "generator.instrument.json").read_text())["adapter"] == "generator"
    assert w.models["generator"].name == "Local name"
    assert not plugins.describe(tmp_path, w.models["generator"])["trusted"]
    assert plugins.discovery("caen_dig2").INTERFACE == "caen_dig2"
    from caen_autodaq.devices.server import Hub

    hub = Hub()
    assert not hub.snapshot()["caen"]["connected"]
    assert not hub.board.checked().status()["connected"]
    hub.board.close()


def test_real_upload_preview(tmp_path):
    if not os.getenv("AUTODAQ_REAL_H5"):
        pytest.skip("Real archive unavailable")
    path = Path(os.environ["AUTODAQ_REAL_H5"]).resolve()
    request = Upload(path=str(path), trace="samples", sample_rate_hz=500e6, scaling="span")
    for model, high in [("generator", 16382), ("dg1000z", 16383)]:
        codes, meta = prepare_waveform(request, model, path.parent)
        assert codes.min() == 0 and codes.max() == high and meta["points"] == len(codes)
        with pytest.raises(ValueError):
            prepare_waveform(request, model, tmp_path)
