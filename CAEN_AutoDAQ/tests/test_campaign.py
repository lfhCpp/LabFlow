"""No I/O on instruments. All run data come from the user's historical CoMPASS records."""

import json
import os
import time
from pathlib import Path

import h5py
import numpy as np
import pytest
from caen_autodaq.storage import rows, verify
from labflow.audit import audit
from labflow.campaign import Burst, Campaign, execute, preflight
from labflow.jobs import StudyJobs

CONFIG = Path(__file__).parents[1] / "configs"


def recipe():
    return json.loads((CONFIG / "lu-campaign.json").read_text())


def test_review_only():
    plan = recipe()
    assert plan["protocol"] == json.loads((CONFIG / "lu-study.json").read_text())
    assert not preflight(Campaign.model_validate(plan))["live"]
    with pytest.raises(ValueError, match="integer cycles"):
        Burst.model_validate(dict(shape="SIN", hz=100.5, seconds=1, vpp=0.1))
    with pytest.raises(ValueError):
        Campaign.model_validate(dict(plan, execute=True))
    with pytest.raises(ValueError):
        Campaign.model_validate(dict(plan, training=dict(plan["training"], limit=10)))
    with pytest.raises(ValueError):
        Campaign.model_validate(dict(plan, training=dict(plan["training"], kind="archive")))


def test_scope_requires_local_approval(tmp_path, monkeypatch):
    # Validate only the requested protocol. No instrument identities or sessions.
    plan = recipe()
    plan["protocol"].update(
        trace="volts",
        board=None,
        channel=1,
        unit="V",
        probe=None,
        flags_zero=False,
        gap_rows=0,
        rails=None,
    )
    request = dict(kind="scope", channel=1, points=4096, shots=14000)
    plan.update(training=request, validation=request)
    assert preflight(Campaign.model_validate(plan))["requires_confirmation"]
    monkeypatch.delenv("AUTODAQ_PERMISSION", raising=False)
    with pytest.raises(PermissionError):
        execute(plan, base=tmp_path)
    monkeypatch.setenv("AUTODAQ_PERMISSION", "supervised")
    with pytest.raises(PermissionError):
        execute(plan, base=tmp_path)
    with pytest.raises(PermissionError):
        StudyJobs().campaign(plan, base=tmp_path)
    with pytest.raises(ValueError):
        Campaign.model_validate(dict(plan, validation=None))
    with pytest.raises(ValueError):
        Campaign.model_validate(dict(plan, validation=dict(request, points=2048)))
    assert not list(tmp_path.iterdir())


def test_file_campaign(tmp_path):
    source = os.getenv("AUTODAQ_REAL_ROOT")
    if not source:
        pytest.skip("requires measured ROOT data")
    plan = recipe()
    plan["protocol"].update(
        train_rows=1600, gap_rows=128, target=1000, validation_rows=2200, min_roi_entries=60
    )
    plan["training"].update(path=source, limit=1600)
    plan["validation"] = dict(kind="root", path=source, start=1728, limit=2200)
    result = execute(plan, base=tmp_path)
    assert result["valid"] == 1000
    assert audit(result["folder"], recompute=True)["ok"]
    folder = Path(result["campaign"])
    assert json.loads((folder / "outcome.json").read_text())["inputs"] == result["inputs"]
    stages = [json.loads(line)["stage"] for line in (folder / "journal.jsonl").read_text().splitlines()]
    assert stages == ["planned", "input", "archived", "input", "archived", "finished"]
    summary = json.loads((Path(result["folder"]) / "summary.json").read_text())
    assert summary["split"] == "same_origin_later_rows"
    with pytest.raises(ValueError, match="overlap"):
        execute(dict(plan, validation=dict(plan["validation"], start=1727)), base=tmp_path)


def test_series_job_replay(tmp_path):
    """Lossless export of measured pulse samples into a plain matrix, then file-only MCP queue."""
    source = os.getenv("AUTODAQ_REAL_H5")
    if not source:
        pytest.skip("requires a closed CoMPASS archive with at least 3928 rows")
    matrix = tmp_path / "recorded.h5"
    with h5py.File(source, "r") as f, h5py.File(matrix, "x") as dest:
        if int(f.attrs["committed"]) < 3928:
            pytest.skip("insufficient measured traces")
        for i in range(0, 3928, 64):
            data = rows(f, i, min(i + 64, 3928), {"samples", "channel_id"})
            assert all(r["channel_id"] == 0 for r in data)
            x = np.stack([r["samples"] for r in data])
            if not i:
                ds = dest.create_dataset("samples", (3928, x.shape[1]), dtype=x.dtype)
                ds.attrs["channel"] = 0
                ds.attrs["unit"] = "stored samples"
            ds[i : i + len(data)] = x
    plan = recipe()
    plan["protocol"].update(
        train_rows=1600,
        gap_rows=128,
        target=1000,
        validation_rows=2200,
        min_roi_entries=60,
        trace="waveform",
        board=None,
        probe=None,
        flags_zero=False,
    )
    plan["training"] = dict(
        kind="series", path=str(matrix), dataset="samples", channel=0, unit="stored samples"
    )
    notices = []
    jobs = StudyJobs(notice=notices.append)
    state = jobs.campaign(plan, base=tmp_path)
    deadline = time.monotonic() + 90
    while state["state"] in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.05)
        state = jobs.status(state["job_id"])
    assert state["state"] in ("completed", "inconclusive"), state
    result = state["result"]
    assert result["valid"] == 1000
    assert verify(result["inputs"]["training"]["path"], check_source=True)["source_verified"]
    assert audit(result["folder"], recompute=True)["ok"]
    assert any("锁定" in note for note in notices)
