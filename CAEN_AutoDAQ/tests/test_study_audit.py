"""Use real study outputs only. Corruption checks alter copied metadata, never original files."""

import json
import os
import shutil
from pathlib import Path

import pytest
from labflow.audit import audit
from labflow.inputs import digest


@pytest.fixture(scope="module")
def study():
    if os.getenv("AUTODAQ_REAL_STUDY"):
        return Path(os.environ["AUTODAQ_REAL_STUDY"])
    results = Path(__file__).parents[1] / "results"
    for manifest in sorted(results.glob("study_*/manifest.json"), reverse=True):
        if (manifest.parent / "frozen.json").exists():
            return manifest.parent
    pytest.skip("set AUTODAQ_REAL_STUDY to a finished study on recorded data")


def test_audit_read_only(study):
    before = {p.name: digest(p) for p in study.iterdir()}
    summary = json.loads((study / "summary.json").read_text())
    result = audit(study, check_inputs=False)
    assert result["ok"] and not result["inputs_checked"] and not result["recomputed"]
    assert result["train_valid"] == summary["training"]["valid"]
    assert result["valid"] == summary.get("validation", {}).get("valid", 0)
    assert result["manifest_sha256"] == before["manifest.json"]
    assert before == {p.name: digest(p) for p in study.iterdir()}
    json.dumps(result, allow_nan=False)
    with pytest.raises(ValueError, match="requires checking inputs"):
        audit(study, check_inputs=False, recompute=True)


def test_replay_measured_records(study):
    if not os.getenv("AUTODAQ_REAL_STUDY"):
        pytest.skip("set AUTODAQ_REAL_STUDY to replay original HDF5 inputs")
    result = audit(study, recompute=True)
    assert result["ok"] and result["inputs_checked"] and result["recomputed"]


@pytest.mark.parametrize("key", ["manifest", "thresholds", "valid", "gain", "comparison"])
def test_corrupt_copy(study, tmp_path, key):
    copy = shutil.copytree(study, tmp_path / "copy")
    summary = copy / "summary.json"
    s = json.loads(summary.read_text())
    if key == "thresholds":
        s["thresholds"].pop()
    elif key == "valid":
        s["training"]["valid"] -= 1
    elif key == "gain":
        if "paired" not in s:
            pytest.skip("no paired fit")
        s["paired"][1]["gain"] = s["paired"][0]["gain"] if s["paired"][1]["gain"] != 1 else 0
    elif key == "comparison":
        if "comparison" not in s:
            pytest.skip("no comparison")
        del s["comparison"]["status"]
    summary.write_text(json.dumps(s, indent=2))
    if key != "manifest":
        manifest = copy / "manifest.json"
        hashes = json.loads(manifest.read_text())
        hashes[summary.name] = digest(summary)
        manifest.write_text(json.dumps(hashes))
    with pytest.raises(
        ValueError, match="manifest SHA-256" if key == "manifest" else "study audit failed"
    ):
        audit(copy, check_inputs=False)
