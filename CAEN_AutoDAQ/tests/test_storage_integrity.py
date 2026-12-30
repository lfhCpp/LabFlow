"""Archive tests read only measured CoMPASS rows. Corruption tests use disposable copies."""

import os
import shutil
from pathlib import Path

import h5py
import numpy as np
import pytest
import uproot
from caen_autodaq.storage import Archive, import_root, inspect, rows, verify


@pytest.fixture(scope="module")
def interval(tmp_path_factory):
    original = os.getenv("AUTODAQ_REAL_ROOT")
    if not original:
        pytest.skip("set AUTODAQ_REAL_ROOT for archive tests")
    root = Path(original)
    if not root.is_file():
        pytest.skip("CoMPASS Data_R file unavailable")
    with uproot.open(root) as f:
        tree = f["Data_R"]
        if tree.num_entries < 288 or not {"Probe", "Energy", "Samples"} <= set(tree.keys()):
            pytest.skip("requires 288 recorded entries with Probe, Energy and Samples")
    return Path(import_root(root, tmp_path_factory.mktemp("archive"), 257, start=31))


def test_interval_source(interval):
    info = verify(interval, check_source=True)
    meta = info["metadata"]
    assert info["source_verified"] and info["integrity"] == "datasets-sha256-1"
    assert (meta["source_entry_start"], meta["source_entry_stop"], info["rows"]) == (31, 288, 257)
    with uproot.open(meta["source"]) as f, h5py.File(interval) as saved:
        data = f["Data_R"].arrays(entry_start=31, entry_stop=288, library="np")
        chunk = rows(saved)
        assert len(chunk) == 257
        np.testing.assert_array_equal([r["event_id"] for r in chunk], np.arange(257))
        np.testing.assert_array_equal([r["timestamp"] for r in chunk], data["Timestamp"])
        np.testing.assert_array_equal([r["energy"] for r in chunk], data["Energy"])
        for r, x in zip(chunk, data["Samples"], strict=True):
            if len(x):
                np.testing.assert_array_equal(r["samples"], np.asarray(x))
            else:
                assert "samples" not in r
        assert saved["events/energy"].fletcher32 and saved["events/energy"].compression == "lzf"


def read_interval(interval):
    with h5py.File(interval) as f:
        copy = rows(f)
    for r in copy:
        del r["event_id"]
    return copy


def test_sparse_projection_and_repeat_values(interval, tmp_path):
    # The selected fields vary by block. No observations are duplicated or recomputed.
    source = read_interval(interval)
    for i, row in enumerate(source):
        if 64 <= i < 128:
            del row["energy"]
        if i < 128 or i % 2:
            del row["probe"]
        if i % 3 == 1:
            row.pop("samples", None)
    path = tmp_path / "projection.h5"
    with Archive(path, dict(projected_from=interval)) as out:
        for i in range(0, len(source), 64):
            out.append(source[i : i + 64])
    copy = tmp_path / "recovered.h5"
    verify(path, copy)
    for p in (path, copy):
        assert "energy_id" not in inspect(p)["fields"]
        with h5py.File(p) as f:
            subset = rows(f, 60, 179, {"samples", "energy", "probe"})
            assert all("energy" not in r for r in subset[4:68])
            assert [r["channel_id"] for r in rows(f)] == [r["channel_id"] for r in source]
            for actual, ref in zip(subset, source[60:179], strict=True):
                assert set(actual) == set(ref) & {"samples", "energy", "probe"}
                for k, v in actual.items():
                    np.testing.assert_array_equal(v, ref[k])
            assert rows(f, 256, 256) == []


@pytest.mark.parametrize(
    "case", ["repeated", "truncated", "missing_header", "missing_column", "broken_digest"]
)
def test_invalid_index_or_column_never_published(interval, tmp_path, case):
    path = tmp_path / "damaged.h5"
    shutil.copyfile(interval, path)
    with h5py.File(path, "r+") as f:
        if case == "repeated":
            idx = f["waveforms/samples/event_id"]
            idx[1] = idx[0]
        if case == "truncated":
            f["waveforms/samples/values"].resize((len(f["waveforms/samples/values"]) - 1,))
        if case == "missing_header":
            del f["metadata"].attrs["source_uuid"]
        if case == "missing_column":
            del f["events/energy"]
        if case == "broken_digest":
            del f.attrs["manifest_sha256"]
    target = tmp_path / "unpublished.h5"
    with pytest.raises(ValueError):
        verify(path, target)
    assert not target.exists()
    assert verify(interval)["rows"] == 257


def test_interrupted_copy(interval, tmp_path):
    path = tmp_path / "projection.h5"
    source = read_interval(interval)
    with pytest.raises(InterruptedError), Archive(path, dict(projected_from=interval)) as out:
        out.append(source[:25])
        raise InterruptedError("stop after committed interval")
    target = tmp_path / "verified.h5"
    before = verify(path, target)
    assert before["state"] == "failed" and before["integrity"] == "prefix"
    after = verify(target)
    assert after["rows"] == 25 and after["metadata"]["source_state"] == "failed"
    with h5py.File(target) as f:
        np.testing.assert_array_equal(f["events/timestamp"][:], [r["timestamp"] for r in source[:25]])
    with pytest.raises(FileExistsError):
        verify(path, target)
    with pytest.raises(FileExistsError):
        verify(path, path)


def test_out_of_range_limits(interval, tmp_path):
    source = inspect(interval)["metadata"]["source"]
    with pytest.raises(ValueError):
        import_root(source, tmp_path, limit=0)
    with pytest.raises(ValueError):
        import_root(source, tmp_path, start=-1)
    assert not any(tmp_path.iterdir())
