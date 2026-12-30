"""Verify file links and reject parameter changes without opening any instruments."""

import json
import os
from pathlib import Path

import h5py
import pytest
from labflow.replication import Replication, replicate, verify_link


def test_replication_requires_explicit_mode():
    with pytest.raises(ValueError, match="exactly one"):
        replicate(None)
    with pytest.raises(ValueError, match="exactly one"):
        replicate(None, later=True, validation_path="")


def test_replication_and_overlap():
    if not os.getenv("AUTODAQ_REAL_REPLICATION") or not os.getenv("AUTODAQ_REAL_STUDY"):
        pytest.skip("requires a completed historical study and its subsequent segment replication")
    parent = Path(os.environ["AUTODAQ_REAL_STUDY"])
    repeat = Path(os.environ["AUTODAQ_REAL_REPLICATION"])
    result = verify_link(repeat, parent, check_inputs=False)
    assert result["parent_verified"] and result["valid"] == result["target"]
    guard = Replication(parent, later=True, check_inputs=False)
    frozen = json.loads((repeat / "frozen.json").read_text())
    with pytest.raises(ValueError, match="overlap"):
        guard.check_lock(
            dict(frozen, validation_start=guard.stop - 1), guard.original, "same_file_later_rows"
        )
    with pytest.raises(ValueError, match="settings"):
        guard.check_lock(
            dict(frozen, gains=frozen["gains"][::-1]), guard.original, "same_file_later_rows"
        )
    with h5py.File(parent / "events.h5") as f, pytest.raises(ValueError, match="repeated"):
        guard.check_rows(f["validation/record_sha256"][:1])
