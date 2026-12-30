"""Research evidence requirements. No hardware or synthetic waveforms."""

import os
from pathlib import Path

import jsonschema
import pytest
from labflow.acceptance import Requirements, evaluate
from labflow.evidence import audit_run
from labflow.topology import Layout, read_json
from labflow.workspace import Workspace


def test_predeclared_requirements(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    space = Workspace()
    space.select(tmp_path / "root")
    request = dict(channel=0, trace="samples", min_valid=10000, verification="replicate")
    for fields in (
        dict(min_valid=False),
        dict(trace=""),
        dict(verification="any"),
        dict(min_valid=0),
        dict(command="start"),
    ):
        with pytest.raises(ValueError):
            Requirements.model_validate(dict(request, **fields))
    assert not space.run
    rec = space.start(Layout().snapshot(), "核实历史资料", "核对来源", requirements=request)
    folder = Path(rec["directory"])
    assert not evaluate(rec)["met"]
    with pytest.raises(ValueError, match="验收未通过"):
        space.update(rec["id"], "证据缺失", state="completed")
    assert space.run == rec and not (folder / "Report/LabFlow.html").exists()
    end = space.update(rec["id"], "检查中止", state="cancelled")
    jsonschema.validate(end, read_json(Path(__file__).parents[1] / "docs/run.schema.json"))
    assert "研究验收 · 未满足" in (folder / end["index"]).read_text()
    assert not audit_run(folder)["acceptance"]["met"]
    contract = folder / "Metadata/requirements.json"
    contract.write_bytes(contract.read_bytes() + b" ")
    with pytest.raises(ValueError, match="验收结果"):
        audit_run(folder)
    space.raw_tracker.close()


def test_real_receipts():
    path = os.getenv("AUTODAQ_REAL_MANAGED_RUN")
    if not path:
        pytest.skip("set AUTODAQ_REAL_MANAGED_RUN to the historical two-stage 0.13 regression")
    rec = read_json(Path(path) / "run.json")
    rec["directory"] = str(Path(path).resolve())
    check = evaluate(rec)
    assert check["met"] and len(check["selected"]) == 2
    assert check["evidence"][1]["parent"] == check["evidence"][0]["manifest"]
    assert all(e["valid"] == 10000 for e in check["evidence"])
    for update, reason in (
        (dict(verification="separate_archive"), "另一来源"),
        (dict(min_valid=10001), "有效事件"),
        (dict(min_roi_entries=10000), "峰区"),
        (dict(channel=1), "通道"),
    ):
        check = evaluate(dict(rec, requirements=dict(rec["requirements"], **update)))
        assert not check["met"] and any(reason in m for m in check["missing"])
    receipts = dict(rec["receipts"])
    receipts.pop(rec["analysis_ids"][1])
    assert not evaluate(dict(rec, receipts=receipts))["met"]


def test_portable_replay(tmp_path):
    import shutil

    path = os.getenv("AUTODAQ_REAL_MANAGED_RUN")
    if not path:
        pytest.skip("requires complete 0.13 study run with original HDF5")
    src = Path(path)
    target = tmp_path / "只用副本" / src.name
    shutil.copytree(src, target)
    proof = audit_run(target, local_only=True, recompute=True)
    assert not proof["external_inputs"] and len(proof["relocated"]) == 2
    assert len(proof["studies"]) == 2 and all(s["recomputed"] for s in proof["studies"])
    assert proof["acceptance"]["met"] and proof["raw"]["archives"][0]["rows"] == 56000
    # Even with the original still present, missing local evidence must fail.
    next((target / "Raw").glob("*.h5")).unlink()
    with pytest.raises(ValueError, match="SHA-256"):
        audit_run(target)


def test_validation_review(tmp_path):
    import h5py
    from labflow.validation_review import review

    path = os.getenv("AUTODAQ_REAL_MANAGED_RUN")
    if not path:
        pytest.skip("requires original 0.13 example")
    folders = sorted(p.parent for p in Path(path).rglob("events.h5"))
    result = review(folders, blocks=7, target=20000, export=True, base=tmp_path)
    assert len(result["results"]) == 2 and not result["inputs_checked"]
    report = Path(result["report"])
    assert report.read_text().count("<svg") == 6
    for data, folder in zip(result["results"], folders, strict=True):
        assert data["valid"] == 10000
        assert sum(data["losses"].values()) + 10000 == data["scanned"]
        assert data["estimate"]["same_yield_rows"] == 2 * data["scanned"]
        assert len(data["blocks"]) == 7
        with h5py.File(folder / "events.h5", "r") as f:
            ids = f["validation/event_id"][:]
            reason = f["validation/reason"][:].astype(str)
            for block in data["blocks"]:
                mask = (ids >= block["first_row"]) & (ids < block["stop_row"])
                assert block["valid"] == int((reason[mask] == "accepted").sum())
                assert block["scanned"] == block["valid"] + block["skipped"] + sum(
                    block["losses"].values()
                )
            assert all(reason[ids == idx].item() == "pileup" for idx in data["row_examples"]["pileup"])
