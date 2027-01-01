"""Portable documents and read-only historical waveform checks, without device emulation."""

import os
import shutil
from pathlib import Path

import pytest
from labflow.exchange import checkpoint, driver_contract, load_run, proposal, version
from labflow.topology import SEEDS, Layout, read_json
from labflow.workspace import Workspace


def test_driver_documents():
    for f in SEEDS.glob("*.instrument.json"):
        doc = read_json(f)
        result = driver_contract(doc)
        assert not result["connected"] and not result["installed"]
        assert result["instrument_file"] == "Instruments/" + f.name
        assert len(result["definition_sha256"]) == 64
        with pytest.raises(ValueError):
            driver_contract(dict(doc, sources=[]))
        with pytest.raises(ValueError):
            driver_contract(dict(doc, capabilities=["undeclared"]))


def test_record_transfer(tmp_path):
    space = Workspace()
    space.select(tmp_path / "Lab", False)
    snap = Layout.model_validate(
        read_json(Path(__file__).parents[1] / "configs/wiring.example.json")
    ).snapshot()
    with pytest.raises(ValueError):
        proposal("目标", "检查记录", {"键": "x\ny"})
    with pytest.raises(ValueError):
        proposal("目标", "核对\n" * 61, {})
    snap["planning"] = proposal("档案核对", "检查记录", {"范围": "仅归档"})
    record = space.start(snap, "档案核对", "检查记录")
    checkpoint(space, record["id"], version(record), "已创建目录", ["检查 <清单>"])
    with pytest.raises(ValueError):
        checkpoint(space, record["id"], version(record), "过时", [])
    assert not space.run["progress"]
    last = space.update(record["id"], "结束核对", state="completed")
    copy = shutil.copytree(last["directory"], tmp_path / "transfer")
    obj = load_run(copy)
    assert not obj["live"] and Path(obj["files"]["Raw"]) == copy / "Raw"
    assert obj["record"]["checkpoint"]["pending"] == ["检查 <清单>"]
    assert obj["planning"]["fields"] == {"范围": "仅归档"}
    assert "检查 &lt;清单&gt;" in (copy / last["index"]).read_text()
    with (copy / "Metadata/context.json").open("a") as f:
        f.write(" ")
    with pytest.raises(ValueError):
        load_run(copy)


def test_stored_samples():
    import h5py
    from caen_autodaq.storage import rows
    from labflow.inputs import waveform_window

    src = os.environ.get("AUTODAQ_REAL_H5")
    if not src:
        pytest.skip("requires archived CoMPASS data")
    with h5py.File(src, "r") as f:
        original = rows(f, 0, 1)[0]
    part = waveform_window(src, 0, "samples", count=17)
    assert part["values"] == original["samples"][:17].tolist()
    assert part["event"]["timestamp"] == original["timestamp"]
    tail = waveform_window(src, 0, "samples", part["total_points"] - 3, 50)
    assert tail["values"] == original["samples"][-3:].tolist() and tail["next_offset"] is None
    for offset, count in [(-1, 1), (0, 8193), (part["total_points"], 1)]:
        with pytest.raises(ValueError):
            waveform_window(src, 0, "samples", offset, count)


def test_driver_delivery():
    from labflow.driver_request import draft

    def report(key, **changes):
        doc = read_json(SEEDS / (key + ".instrument.json"))
        return driver_contract(dict(doc, **changes))["capabilities"]["capability_report"]

    for key in ("n1410", "n1471h"):
        hv = report(key)
        assert hv["access"] == "read_only"
        assert hv["by_effect"] == {"read": ["identify", "monitor"]}
        assert hv["missing"] and hv["hardware_test"] == "not_assessed"
    gen = report("generator", unknowns=["missing: sweep", "unknown firmware"])
    assert gen["access"] == "active" and gen["by_effect"]["output"] == ["burst"]
    assert gen["missing"] == ["sweep"]
    assert report("dt5740")["by_effect"]["configure"][0] == "configure"
    assert driver_contract()["delivery_guide"].endswith("DELIVERY.md")
    assert "capability_report" in draft("CAEN", "N1419")
