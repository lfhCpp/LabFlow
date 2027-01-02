"""Directory metadata, IPC payloads and administrative events only. No hardware I/O."""

import asyncio
import json
from pathlib import Path
from time import perf_counter

import pytest
from caen_autodaq.mcp import budget, core
from labflow import telemetry, topology
from labflow.devices import catalog
from labflow.workspace import Workspace


@pytest.fixture
def space(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    w = Workspace()
    w.select(tmp_path / "lab")
    return w


def test_index_and_paging(space):
    folder = space.path / "Instruments"
    # Copy a passive wiring declaration under catalog-only IDs, no driver, serial or observations.
    doc = topology.read_json(topology.SEEDS / "amp.instrument.json")
    doc["note"] = "目录" * 120
    doc["search_terms"] = ["metadata_only"]
    before = core.get_context()
    for i in range(1000):
        key = f"catalog_{i:04}"
        topology.definition_path(folder, key).write_text(json.dumps(dict(doc, id=key)))
    t = perf_counter()
    first = core.get_capabilities(topic="models", query="catalog_", limit=5)
    t1 = perf_counter()
    mark = topology._indexed.cache_info()
    page = core.get_capabilities(topic="models", query="catalog_", offset=first["next_offset"], limit=5)
    t2 = perf_counter()
    assert topology._indexed.cache_info().misses == mark.misses
    assert core.get_capabilities(topic="models", query="metadata_only")["total"] == 1000
    assert "scope" in {v["id"] for v in core.get_capabilities(topic="models", query="示波器")["items"]}
    assert first["total"] == 1000 and len(page["items"]) == 5 and page["items"][0]["id"] == "catalog_0005"
    assert before == core.get_context()
    print("Cold/warm catalog search ms", round((t1 - t) * 1000, 2), round((t2 - t1) * 1000, 2))
    models, errors = topology.scan(folder)
    assert not errors and len(models) == len(space.models) + 1000
    assert sum(len(m.model_dump_json().encode()) for m in models.values()) > 1000000
    key = "catalog_0000"
    models[key].name = "Do not leak mutable objects"
    path = topology.definition_path(folder, key)
    assert core.get_capabilities(topic="models", query=key)["items"][0]["name"] == doc["name"]
    path.write_text(json.dumps(dict(doc, id=key, name="Updated")))
    assert core.get_capabilities(topic="models", query=key)["items"][0]["name"] == "Updated"
    assert topology._indexed.cache_info().misses == mark.misses + 1
    path.write_text("x" * 128001)
    assert core.get_capabilities(topic="models", query=key)["error_count"] == 1
    path.unlink()
    path.symlink_to(folder / "amp.instrument.json")
    with pytest.raises(ValueError):
        core.get_capabilities(instrument=key)
    path.unlink()
    assert core.get_capabilities(topic="models", query=key)["total"] == 0
    for kwargs in [dict(limit=51), dict(offset=-1), dict(query="x" * 129)]:
        with pytest.raises(ValueError):
            core.get_capabilities(topic="models", **kwargs)


def test_contract_and_scope(space):
    search = core.get_capabilities(topic="models", query="CAEN HV_ENABLE")
    assert {row["id"] for row in search["items"]} == {"n1419", "n1470", "n1471"}
    summary = core.get_capabilities(instrument="n1419", detail="summary")
    assert "actions" not in summary and summary["scope"] == "definition_only"
    actions = core.get_capabilities(instrument="n1419", detail="actions")
    assert actions["emergency_stop"] == "ramp_off"
    assert core.get_capabilities(instrument="n1419")["emergency_stop"] == "ramp_off"
    assert "hv_enable" in actions["capability_report"]["by_effect"]["output"]
    single = core.get_capabilities(instrument="n1419", operation="hv_enable")
    assert single["contract"]["recovery"] == "off" and single["approval"] == "operator"
    assert "actions" not in single and single["limits"]["parameters"]
    for key in ["../n1419", "/tmp/x"]:
        with pytest.raises(ValueError):
            core.get_capabilities(instrument=key)
    with pytest.raises(ValueError):
        core.get_capabilities(instrument="n1410", operation="hv_enable")
    # Administrative profiles only. No links, no driver sessions.
    for key in ("incanvas", "outside"):
        (space.path / "Devices" / (key + ".device.json")).write_text(
            json.dumps(
                dict(
                    id=key,
                    name=key,
                    instrument="amp",
                    serial=key,
                    connection=dict(type="serial", address="/dev/ttyUSB0"),
                )
            )
        )
    scope = core._scope([dict(kind="amp", serial="incanvas")])
    assert scope == {"incanvas"}
    assert set(telemetry.summary(scope)["devices"]) == scope
    assert not core.get_state()["devices"]
    assert set(core.get_state(workspace=True)["devices"]) == {"outside", "incanvas"}
    (space.path / "Instruments/amp.instrument.json").write_text("{}")
    assert catalog(scope)[3]
    with pytest.raises(ValueError):
        catalog({"../escape"})


def test_scoped_changes(space):
    for name, kind in [
        ("inside", "heartbeat"),
        ("outside", "test_hidden"),
        ("inside", "test_visible"),
        ("outside", "current_warning"),
    ]:
        telemetry.append(space.path, kind, name, test_only=True)
    first = core.get_state(device="inside", cursor="", limit=1)
    assert first["events"][0]["kind"] == "test_visible" and first["more"]
    second = core.get_state(device="inside", cursor=first["cursor"])
    assert second["events"][0]["kind"] == "current_warning"
    assert not core.get_state(device="inside", cursor=second["cursor"])["events"]
    assert len(core.get_history(workspace=True)["events"]) == 4
    signal = asyncio.run(core.wait_for_event(device="inside", timeout_s=0))
    assert signal["reason"] == "alert" and signal["events"][0]["device"] == "outside"


def test_result_budget(space, tmp_path):
    data = dict(notes="文档" * 6000, alerts={"outside": {"reason": "test_only"}})
    reply = budget.bounded(data)
    assert reply["oversize"] and reply["alert_devices"] == ["outside"]
    parts = []
    args = reply["params"].copy()
    while args["offset"] is not None:
        page = core.get_data(reply["operation"], args)
        parts.append(page["json_text"])
        args["offset"] = page["next_offset"]
    assert json.loads("".join(parts)) == data
    token = budget.CLI.set(True)
    try:
        file = Path(budget.bounded(data)["local_json"])
        try:
            assert not file.stat().st_mode & 0o077 and json.loads(file.read_text()) == data
        finally:
            file.unlink()
    finally:
        budget.CLI.reset(token)
    space.select(tmp_path / "another")
    with pytest.raises(ValueError):
        core.get_data(reply["operation"], reply["params"])


def test_changed_fields():
    # Generic metadata keys exercise the merge rule, without generating measurements.
    old = dict(
        values=dict(title="test", channels=[dict(channel=0, label="A"), dict(channel=1, label="B")])
    )
    new = dict(
        values=dict(title="test", channels=[dict(channel=0, label="C"), dict(channel=1, label="B")])
    )
    diff = telemetry._sparse(new, old)
    assert diff["partial"] and diff["values"] == dict(channels=[dict(channel=0, label="C")])
    new["values"]["channels"].pop()
    assert telemetry._sparse(new, old) == new
    assert telemetry._sparse(dict(new, serial="different"), old).get("partial") is None
