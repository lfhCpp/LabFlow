"""Offline protocol, workspace journal and real service tests only."""

import threading
from pathlib import Path

import jsonschema
import pytest
from caen_autodaq.devices.monitoring import select_values
from labflow.telemetry import history, summary
from labflow.topology import LIBRARY, Instrument, Layout, Monitor, read_json
from labflow.workspace import Workspace


def test_monitor_contract():
    schema = jsonschema.Draft202012Validator(
        read_json(Path(__file__).parents[1] / "docs/drivers-v1/instrument.schema.json")
    )
    for model in LIBRARY.values():
        schema.validate(model.model_dump())
        if not model.monitor:
            continue
        assert model.monitor.interval_s
        from labflow.panels import read_panel

        path = Path(__file__).parents[1] / "python/labflow/Panels" / model.id / "front.json"
        for display in read_panel(path, model.id, "front").displays:
            if display.source != "capture":
                assert display.field in model.monitor.meaning
                if display.polarity:
                    assert display.polarity in model.monitor.meaning
        assert not select_values(model.monitor, {})
    for source in ("unsupported", "manual"):
        assert not Monitor(source=source).interval_s
        with pytest.raises(ValueError):
            Monitor(source=source, interval_s=2)
    for patch in [
        dict(interval_s=0),
        dict(ttl_s=1),
        dict(fields=["x", "x"]),
        dict(units={"x": "V"}),
        dict(command=""),
        dict(meaning={}),
        dict(source="acquisition"),
    ]:
        doc = LIBRARY["n1419"].model_dump()
        doc["monitor"].update(patch)
        with pytest.raises(ValueError):
            Instrument.model_validate(doc)


def test_real_run_events(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    w = Workspace()
    w.select(tmp_path / "lab")
    assert not summary()["devices"]
    run = w.start(dict(layout=Layout(name="Offline").model_dump()), "Check journal", "Inspect directory")
    first = history()
    assert first["events"][0]["kind"] == "run_started"
    result = []
    thread = threading.Thread(
        target=lambda: result.append(history(first["cursor"], events_only=True, timeout_s=3))
    )
    thread.start()
    w.update(run["id"], "end", state="cancelled")
    thread.join(5)
    assert result[0]["events"][0]["kind"] == "run_finished"
    assert result[0]["events"][0]["data"]["state"] == "cancelled"
    one = history(run_id=run["id"], limit=1)
    assert one["more"] and one["cursor"] == first["cursor"]
    assert not history(result[0]["cursor"])["events"]
    assert not history(device="unassigned")["events"]
    with pytest.raises(ValueError):
        history(limit=101)
    w.select(tmp_path / "another")
    with pytest.raises(ValueError):
        history(first["cursor"])
