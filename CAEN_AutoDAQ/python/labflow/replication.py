"""Repeat a completed comparison without permitting a new choice of settings."""

import json
from pathlib import Path

import h5py
import numpy as np

from .audit import audit
from .inputs import digest
from .protocol import Protocol
from .study import run_study

LOCKED = ("training_input", "point", "filters", "gains", "chosen_index")


def _read(folder, name):
    return json.loads((folder / name).read_text(encoding="utf8"))


class Replication:
    def __init__(self, parent, *, later, check_inputs=True, resolve_path=None):
        previous = Path(parent).expanduser().resolve(strict=True)
        report = audit(previous, check_inputs=check_inputs, resolve_path=resolve_path)
        if report["status"] != "completed":
            raise ValueError("a completed parent comparison is required")
        self.manifest = report["manifest_sha256"]
        self.previous = previous
        s = _read(previous, "summary.json")
        if "replication" in s:
            raise ValueError("choose the original study as parent")
        self.training = s["source"]
        self.original = s["validation_source"]
        self.lock = _read(previous, "frozen.json")
        self.later = later
        self.stop = s["validation_start"] + s["validation"]["scanned"]
        plan = s["plan"]
        if later:
            if s["split"] != "same_file_later_rows":
                raise ValueError("later mode requires one original file")
            start = self.stop + plan["gap_rows"]
            if self.training["rows"] < start + plan["target"]:
                raise ValueError("not enough unused rows for another target")
            plan["gap_rows"] = start - plan["train_rows"]
        self.protocol = Protocol.model_validate(plan)
        self.link = dict(
            parent_manifest_sha256=self.manifest,
            parent_frozen_sha256=s["frozen_sha256"],
            previous_stop=self.stop,
            mode="later" if later else "new_file",
            previous_delta_pp=s["comparison"]["delta_pp"],
        )
        self.check_parent()

    def check_parent(self):
        if (
            digest(self.previous / "manifest.json") != self.manifest
            or digest(self.previous / "frozen.json") != self.link["parent_frozen_sha256"]
            or digest(self.previous / "events.h5") != _read(self.previous, "manifest.json")["events.h5"]
        ):
            raise ValueError("parent evidence changed")

    def check_lock(self, frozen, test, split):
        self.check_parent()
        if self.lock.get("timing") != frozen.get("timing") or any(
            self.lock[k] != frozen[k] for k in LOCKED
        ):
            raise ValueError("training no longer reproduces frozen settings")
        if self.later:
            if (
                split != "same_file_later_rows"
                or test["sha256"] != self.training["sha256"]
                or frozen["validation_start"] < self.stop
            ):
                raise ValueError("replication interval overlaps earlier records")
        else:
            a, b = self.original["metadata"], test["metadata"]
            if (
                split != "separate_files"
                or test["sha256"] == self.original["sha256"]
                or any(a.get(k) and a[k] == b.get(k) for k in ("source_sha256", "source"))
            ):
                raise ValueError("choose a separate validation run")

    def check_rows(self, hashes):
        self.check_parent()
        with h5py.File(self.previous / "events.h5", "r") as f:
            if np.intersect1d(hashes, f["validation/record_sha256"][:]).size:
                raise ValueError("repeated parent validation waveform")


def replicate(parent, *, validation_path=None, later=False, **kwargs):
    """Replay the original training rows and require exact agreement before a fresh comparison."""
    if later == (validation_path is not None):
        raise ValueError("choose exactly one of later or validation_path")
    guard = Replication(parent, later=later)
    return run_study(
        guard.training["path"],
        guard.protocol,
        validation_path=validation_path,
        replication=guard,
        **kwargs,
    )


def verify_link(folder, parent, *, check_inputs=True, recompute=False, resolve_path=None):
    """Audit both studies and verify the relation between their archived inputs."""
    folder = Path(folder).expanduser().resolve()
    result = audit(folder, check_inputs=check_inputs, recompute=recompute, resolve_path=resolve_path)
    s = _read(folder, "summary.json")
    link = s.get("replication")
    if not link or "validation" not in s:
        raise ValueError("not a completed replication attempt")
    guard = Replication(
        parent, later=link["mode"] == "later", check_inputs=check_inputs, resolve_path=resolve_path
    )
    if link != guard.link or s["plan"] != guard.protocol.model_dump():
        raise ValueError("different parent or protocol")
    guard.check_lock(_read(folder, "frozen.json"), s["validation_source"], s["split"])
    with h5py.File(folder / "events.h5", "r") as f:
        guard.check_rows(f["validation/record_sha256"][:])
    return dict(result, parent_verified=True, parent_manifest_sha256=guard.manifest)
