"""Content checks for clean archives and committed prefixes of interrupted runs.

A digest is an accidental-data-change check, not a signature.  Older archives
remain readable, with explicit reporting when no dataset seals exist.
"""

import hashlib
import json

import h5py
import numpy as np

BLOCK = 65536
FORMAT = "datasets-sha256-1"


def _datasets(f):
    data = {}
    for group in ("events", "waveforms", "packets"):

        def collect(_name, obj):
            if isinstance(obj, h5py.Dataset):
                if obj.ndim != 1 or not _valid_type(obj):
                    raise ValueError("invalid archive column " + obj.name)
                data[obj.name] = obj

        f[group].visititems(collect)
    return data


def _header(f):
    header = dict(
        rows=int(f.attrs["committed"]),
        packets=int(f.attrs["packets"]),
        created=f.attrs["created"],
        schema=f.attrs["schema"],
        metadata=dict(f["metadata"].attrs),
        logs=dict(f["logs"].attrs),
    )
    if "run_summary" in f.attrs:
        header["run_summary"] = f.attrs["run_summary"]
    return header


def seal(f, hashes):
    """Seal writes without re-reading waveform payloads while the board is running."""
    data = _datasets(f)
    if set(data) != set(hashes):
        raise ValueError("incomplete digest coverage")
    manifest = dict(
        header=_header(f),
        columns={k: [d.dtype.str, len(d), hashes[k].hexdigest()] for k, d in data.items()},
    )
    payload = json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode("utf-8")
    f.create_dataset(
        "integrity", data=np.frombuffer(payload, dtype="u1"), compression="lzf", fletcher32=True
    )
    f.attrs["manifest_sha256"] = hashlib.sha256(payload).hexdigest()


def check_seal(f, *, cancel=None):
    if "integrity" not in f:
        if "manifest_sha256" in f.attrs or ("integrity" in f.attrs and f.attrs["state"] == "closed"):
            raise ValueError("missing integrity manifest")
        return "prefix" if "integrity" in f.attrs else "legacy"
    if f.attrs.get("integrity") != FORMAT:
        raise ValueError("unknown integrity manifest")
    if f.attrs["state"] != "closed" and "manifest_sha256" not in f.attrs:
        return "prefix"
    payload = f["integrity"][:].tobytes()
    if hashlib.sha256(payload).hexdigest() != f.attrs.get("manifest_sha256"):
        raise ValueError("integrity manifest digest mismatch")
    manifest = json.loads(payload)
    if manifest["header"] != _header(f):
        raise ValueError("manifest header mismatch")
    columns = manifest["columns"]
    data = _datasets(f)
    if set(columns) != set(data):
        raise ValueError("manifest column list mismatch")
    for name, d in data.items():
        dtype, n, digest = columns[name]
        if d.dtype.str != dtype or len(d) != n:
            raise ValueError("manifest dtype or length mismatch " + name)
        h = hashlib.sha256()
        size = max(1, (8 << 20) // d.dtype.itemsize)
        for i in range(0, len(d), size):
            if cancel is not None and cancel.is_set():
                from concurrent.futures import CancelledError

                raise CancelledError()
            h.update(d[i : i + size])
        if digest != h.hexdigest():
            raise ValueError("dataset checksum mismatch " + name)
    return FORMAT


def sidecar(fields, key):
    return key.endswith("_id") and key[:-3] in fields


def lower_bound(idx, v):
    """One contiguous range read for small indices, binary search for long sparse vectors."""
    a = 0
    b = len(idx)
    if not b or v <= 0:
        return 0
    if int(idx[-1]) < v:
        return b
    while b - a > 4096:
        m = (a + b) // 2
        if int(idx[m]) < v:
            a = m + 1
        else:
            b = m
    return a + int(np.searchsorted(idx[a:b], v))


def bounds(idx, start, stop):
    if len(idx) and int(idx[0]) == 0 and int(idx[-1]) == len(idx) - 1:
        return min(start, len(idx)), min(stop, len(idx))
    return lower_bound(idx, start), lower_bound(idx, stop)


def _indexed(ids, limit, closed):
    """Count strictly increasing IDs inside the committed part, ignoring unfinished tails."""
    if ids.ndim != 1 or ids.dtype.kind not in "ui":
        raise ValueError("not an event index " + ids.name)
    last = -1
    for i in range(0, len(ids), BLOCK):
        block = ids[i : i + BLOCK]
        tail = np.flatnonzero(block >= limit)
        if len(tail):
            if closed:
                raise ValueError("uncommitted IDs in closed archive " + ids.name)
            block = block[: tail[0]]
        if len(block):
            if int(block[0]) <= last or np.any(block[1:] <= block[:-1]):
                raise ValueError("repeated or unordered index " + ids.name)
            last = int(block[-1])
        if len(tail):
            return i + int(tail[0])
    return len(ids)


def _size(d, n, closed):
    if d.ndim != 1 or not _valid_type(d) or len(d) < n or (closed and len(d) != n):
        raise ValueError(f"invalid length for {d.name}: expected {n}, found {d.shape}")


def _segments(g, n, name, closed):
    offsets = g["offset"]
    lengths = g["length"]
    _size(offsets, n, closed)
    _size(lengths, n, closed)
    end = 0
    for i in range(0, n, BLOCK):
        stop = min(n, i + BLOCK)
        a = offsets[i:stop]
        b = lengths[i:stop]
        if (
            int(a[0]) != end
            or np.any(a[1:] != a[:-1] + b[:-1])
            or np.any(b <= 0)
            or np.any(a[1:] < a[:-1])
        ):
            raise ValueError("invalid offset or length " + g.name)
        end = int(a[-1]) + int(b[-1])
    _size(g[name], end, closed)


def check_structure(f):
    closed = f.attrs["state"] == "closed"
    n = int(f.attrs["committed"])
    m = int(f.attrs["packets"])
    e = f["events"]
    p = f["packets"]
    if n and not {"event_id", "channel_id"} <= set(e):
        raise ValueError("missing event key")
    if m and n and "packet" not in e:
        raise ValueError("missing packet reference")
    if set(e) & set(f["waveforms"]):
        raise ValueError("ambiguous row key")
    expected = {}
    for k, d in e.items():
        if sidecar(e, k):
            continue
        idx = e.get(k + "_id")
        count = n if idx is None else _indexed(idx, n, closed)
        if k in ("event_id", "channel_id", "packet") and count != n:
            raise ValueError("missing mandatory field " + k)
        _size(d, count, closed)
        expected[k] = count
    for k, g in f["waveforms"].items():
        if not closed and (not n or "event_id" not in g):
            continue
        count = _indexed(g["event_id"], n, closed)
        if not count and not closed:
            continue
        _segments(g, count, "values", closed)
        expected[k] = count
    if m or (closed and len(p)):
        _size(p["sha256"], m, closed)
        _segments(p, m, "bytes", closed)
    return expected


def _valid_type(d):
    return d.dtype.kind in "uiS" or (
        d.name.startswith("/waveforms/")
        and d.name.endswith("/values")
        and d.dtype.kind == "f"
        and d.dtype.itemsize in (4, 8)
    )
