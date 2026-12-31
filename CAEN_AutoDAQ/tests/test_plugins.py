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
from labflow.topology import LIBRARY, Instrument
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


def test_bundled_drivers():
    for k, adapter in ADAPTERS.items():
        assert LIBRARY[k].adapter == adapter
        assert callable(plugins.bundled(adapter).run_reviewed)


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
