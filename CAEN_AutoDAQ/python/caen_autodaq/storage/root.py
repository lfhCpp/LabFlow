"""Read an immutable interval of a local CoMPASS Data_R TTree."""

import hashlib
from contextlib import contextmanager
from operator import index
from pathlib import Path

import numpy as np

COLUMNS = {
    "Board": "board",
    "Channel": "channel_id",
    "Energy": "energy",
    "Timestamp": "timestamp",
    "Probe": "probe",
    "Flags": "flags",
    "Samples": "samples",
}


def identity(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def unchanged(path, before):
    if identity(path) != before:
        raise ValueError("ROOT input changed during read")


@contextmanager
def source_tree(source):
    import uproot

    p = Path(source).expanduser().resolve(strict=True)
    before = identity(p)
    with p.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    unchanged(p, before)
    with uproot.open(p, array_cache=None) as file:
        tree = file["Data_R"]
        if not {"Channel", "Timestamp"} <= set(tree.keys()):
            raise ValueError("expected CoMPASS Data_R")
        meta = dict(
            source=str(p),
            source_sha256=digest,
            source_size=before[2],
            source_mtime_ns=before[3],
            tree=tree.object_path,
            source_rows=tree.num_entries,
            source_uuid=str(file.file.uuid),
            source_columns=[k for k in COLUMNS if k in tree],
        )
        unchanged(p, before)
        yield tree, meta, before
    unchanged(p, before)


def records(tree, start, stop):
    names = [k for k in COLUMNS if k in tree]
    for i in range(start, stop, 128):
        end = min(i + 128, stop)
        batch = tree.arrays(names, entry_start=i, entry_stop=end, library="np")
        if set(batch) != set(names) or any(len(x) != end - i for x in batch.values()):
            raise ValueError(f"incomplete ROOT columns at entry {i}")
        out = []
        for j in range(end - i):
            row = {}
            for name, data in batch.items():
                value = data[j]
                if value is None:
                    continue
                if name == "Samples":
                    a = np.asarray(value)
                    if a.ndim != 1 or a.dtype.kind not in "iu":
                        raise TypeError("expected integer waveform samples")
                    if not a.size:
                        continue
                    row["samples"] = a.astype(a.dtype.newbyteorder("="), copy=False)
                else:
                    row[COLUMNS[name]] = index(value)
            out.append(row)
        yield out


def import_interval(source, base, limit, start):
    from . import Archive, unique

    start = index(start)
    if start < 0 or (limit is not None and index(limit) < 1):
        raise ValueError("nonnegative start, positive limit required")
    with source_tree(source) as (tree, meta, before):
        if start >= tree.num_entries:
            raise ValueError("start outside available entries")
        stop = min(tree.num_entries, start + index(limit)) if limit is not None else tree.num_entries
        meta.update(
            source_entry_start=start,
            source_entry_stop=stop,
            requested_rows=stop - start,
            format="CoMPASS ROOT",
            trace_identity="unclassified",
            timestamp_unit="unverified",
        )
        dest = unique(base, "compass") / "experiment.h5"
        source_path = Path(meta["source"])
        with Archive(dest, meta) as archive:
            for chunk in records(tree, start, stop):
                archive.append(chunk)
            unchanged(source_path, before)
    return str(dest)


def compare(f, info):
    """Re-open the original immutable tree, then check every imported scalar and sample."""
    from . import rows

    meta = info["metadata"]
    if meta.get("format") != "CoMPASS ROOT" or not meta.get("source_sha256"):
        raise ValueError("no verifiable ROOT provenance")
    start = meta["source_entry_start"]
    stop = meta["source_entry_stop"]
    if not 0 <= start < stop <= meta["source_rows"] or stop - start != meta["requested_rows"]:
        raise ValueError("invalid ROOT interval")
    if info["rows"] > stop - start or (
        info["rows"] != stop - start
        and info["state"] == "closed"
        and meta.get("source_state") not in ("writing", "failed")
    ):
        raise ValueError("committed count mismatches ROOT interval")
    with source_tree(meta["source"]) as (tree, actual, _):
        for key in (
            "source_sha256",
            "tree",
            "source_uuid",
            "source_size",
            "source_rows",
            "source_columns",
        ):
            if meta[key] != actual[key]:
                raise ValueError("ROOT origin mismatch " + key)
        i = 0
        for group in records(tree, start, start + info["rows"]):
            saved = rows(f, i, i + len(group))
            for ref, item in zip(group, saved, strict=True):
                if item.pop("event_id") != i or item.keys() != ref.keys():
                    raise ValueError(f"ROOT field mismatch at source entry {start + i}")
                for k, v in ref.items():
                    if isinstance(v, np.ndarray):
                        same = np.array_equal(v, item[k]) and v.dtype == item[k].dtype
                    else:
                        same = v == item[k]
                    if not same:
                        raise ValueError(f"ROOT mismatch at source entry {start + i}, {k}")
                i += 1
