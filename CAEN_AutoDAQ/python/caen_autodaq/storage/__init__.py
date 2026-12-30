"""Append-only archive. Only real fields are stored. Packets commit before SDK decoding."""

import hashlib
import json
import os
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime
from operator import index
from pathlib import Path
from tempfile import TemporaryDirectory

import h5py
import numpy as np

from .. import __version__
from .integrity import FORMAT, bounds, check_seal, check_structure, seal, sidecar


def now():
    return datetime.now(UTC).isoformat()


def unique(base, prefix):
    from labflow.workspace import output

    base = output(base)
    p = Path(base).expanduser().resolve() / f"{prefix}_{datetime.now(UTC):%Y%m%dT%H%M%S_%fZ}"
    p.mkdir(parents=True, exist_ok=False)
    return p


def asjson(obj):
    return json.dumps(
        obj,
        ensure_ascii=False,
        default=lambda x: str(x) if isinstance(x, Path) else x.tolist(),
        allow_nan=False,
    )


def extend(group, key, x):
    a = np.ascontiguousarray(x)
    if key not in group:
        size = 65536 if key in ("values", "bytes") else 2048
        group.create_dataset(
            key,
            (0,),
            dtype=a.dtype,
            maxshape=(None,),
            compression="lzf",
            shuffle=True,
            fletcher32=True,
            chunks=(size,),
        )
    ds = group[key]
    if ds.dtype != a.dtype:
        raise TypeError(key)
    n = len(ds)
    ds.resize((n + len(a),))
    ds[n:] = a
    return n


class Archive:
    """Each row represents a physical channel record; missing observations have no index."""

    def __init__(self, path, metadata):
        self.path = Path(path)
        self._hashes = {}
        self._dirty = False
        self.f = f = h5py.File(path, "x")
        try:
            f.attrs.update(
                schema="caen-autodaq-1",
                state="writing",
                created=now(),
                committed=0,
                packets=0,
                integrity=FORMAT,
            )
            meta = f.create_group("metadata")
            for k, v in dict(metadata, software_version=__version__).items():
                meta.attrs[k] = asjson(v)
            for name in ["events", "waveforms", "packets", "analysis", "logs"]:
                f.create_group(name)
            self.log("created")
        except BaseException:
            f.close()
            raise

    def _write(self, g, k, a):
        a = np.ascontiguousarray(a)
        pos = extend(g, k, a)
        self._hashes.setdefault(g.name + "/" + k, hashlib.sha256()).update(a)
        return pos

    def _begin(self):
        if self._dirty:
            raise RuntimeError("prior append failed, close run and verify committed prefix")
        self._dirty = True

    def _commit(self, k, n):
        self.f.flush()
        self.f.attrs.modify(k, n)
        self.f.flush()
        self._dirty = False

    def log(self, msg):
        logs = self.f["logs"]
        logs.attrs[str(len(logs.attrs))] = now() + " " + msg
        self.f.flush()

    def packet(self, raw):
        if not raw:
            raise ValueError("empty packet")
        self._begin()
        g = self.f["packets"]
        off = self._write(g, "bytes", np.frombuffer(raw, dtype="u1"))
        self._write(g, "offset", np.array([off], dtype="u8"))
        self._write(g, "length", np.array([len(raw)], dtype="u8"))
        self._write(g, "sha256", np.array([hashlib.sha256(raw).hexdigest()], dtype="S64"))
        seq = int(self.f.attrs["packets"])
        self._commit("packets", seq + 1)
        return seq

    def _make_sparse(self, e, key):
        # A whole batch may lack a field which was dense until this point. Publish
        # the old IDs only once the entire companion index is available.
        if key + "_id" in e:
            return
        tmp = self.f.create_group("_index_staging")
        size = len(e[key])
        for i in range(0, size, 65536):
            self._write(tmp, "ids", np.arange(i, min(i + 65536, size), dtype="u8"))
        name = e.name + "/" + key + "_id"
        self.f.move(tmp.name + "/ids", name)
        self._hashes[name] = self._hashes.pop(tmp.name + "/ids")
        del self.f["_index_staging"]

    def append(self, rows, packet=None):
        if not rows:
            return
        f = self.f
        n = int(f.attrs["committed"])
        m = int(f.attrs["packets"])
        e = f["events"]
        w = f["waveforms"]
        keys = set().union(*(r.keys() for r in rows))
        old = {k for k in e if not sidecar(e, k)}
        if packet is not None:
            if "packet" in keys:
                raise ValueError("duplicate packet reference")
            packet = index(packet)
        for r in rows:
            if "channel_id" not in r or index(r["channel_id"]) < 0:
                raise ValueError("invalid channel_id")
            ref = packet if packet is not None else r.get("packet")
            if (m or ref is not None) and (ref is None or not 0 <= index(ref) < m):
                raise ValueError("missing or invalid committed packet reference")
        for k in keys:
            if not isinstance(k, str) or not k.isidentifier() or k in {"event", "event_id", "channel"}:
                raise ValueError("invalid or reserved field " + str(k))
            if (k.endswith("_id") and k[:-3] in keys | old) or k + "_id" in keys | old:
                raise ValueError("ambiguous field " + k)
        values = {}
        for key in keys:
            pairs = [(i, row[key]) for i, row in enumerate(rows) if key in row]
            if isinstance(pairs[0][1], np.ndarray):
                if key in old or any(
                    not isinstance(a, np.ndarray)
                    or a.ndim != 1
                    or a.dtype.kind not in "iuf"
                    or (
                        a.dtype.kind == "f"
                        and (a.dtype.itemsize not in (4, 8) or not np.isfinite(a).all())
                    )
                    or a.dtype != pairs[0][1].dtype
                    for _, a in pairs
                ):
                    raise TypeError("inconsistent trace type " + key)
                if key in w and w[key]["values"].dtype != pairs[0][1].dtype.newbyteorder("="):
                    raise TypeError("changed trace dtype " + key)
                pairs = [(i, a) for i, a in pairs if a.size]
            else:
                if key in w:
                    raise TypeError("changed trace to scalar " + key)
                pairs = [(i, index(v)) for i, v in pairs]
            if pairs:
                values[key] = pairs
        self._begin()
        ids = np.arange(n, n + len(rows), dtype="u8")
        self._write(e, "event_id", ids)
        if packet is not None:
            self._write(e, "packet", np.full(len(ids), packet, dtype="u8"))
        for k in old - values.keys() - {"event_id", "packet"}:
            self._make_sparse(e, k)
        for k in sorted(values):
            pairs = values[k]
            if isinstance(pairs[0][1], np.ndarray):
                g = w.require_group(k)
                lengths = np.array([len(a) for _, a in pairs], dtype="u8")
                pos = self._write(g, "values", np.concatenate([a for _, a in pairs]))
                self._write(g, "event_id", ids[[i for i, _ in pairs]])
                self._write(g, "offset", pos + np.cumsum(lengths) - lengths)
                self._write(g, "length", lengths)
            else:
                dtype = "u8" if k in ("timestamp", "sdk_time_tag", "packet") else "i8"
                if len(pairs) != len(rows) or (n and k not in e) or k + "_id" in e:
                    if k in e:
                        self._make_sparse(e, k)
                    self._write(e, k + "_id", ids[[i for i, _ in pairs]])
                self._write(e, k, np.array([v for _, v in pairs], dtype=dtype))
        self._commit("committed", n + len(rows))

    def close(self, error=None):
        if not self.f:
            return
        try:
            if error is not None or self._dirty:
                self.f.attrs["state"] = "failed"
                self.log(str(error) if error is not None else "append failed")
            else:
                self.log("closed")
                seal(self.f, self._hashes)
                self.f.flush()
                self.f.attrs["state"] = "closed"
        finally:
            self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, typ, value, tb):
        self.close(value)


def metadata(f):
    return {k: json.loads(v) for k, v in f["metadata"].attrs.items()}


def packets(f):
    p = f["packets"]
    end = 0
    for i in range(int(f.attrs["packets"])):
        a = int(p["offset"][i])
        n = int(p["length"][i])
        if a != end or n <= 0:
            raise ValueError(f"invalid packet offset or length {i}")
        b = p["bytes"][a : a + n].tobytes()
        if len(b) != n or hashlib.sha256(b).hexdigest() != p["sha256"][i].decode():
            raise ValueError(f"packet {i} checksum")
        end += n
        yield b


def _inspect(f):
    if f.attrs.get("schema") != "caen-autodaq-1":
        raise ValueError("unsupported HDF5 schema")
    n = int(f.attrs["committed"])
    p = int(f.attrs["packets"])
    if n < 0 or p < 0 or f.attrs["state"] not in ("closed", "failed", "writing"):
        raise ValueError("invalid archive state")
    if n and len(f["events/event_id"]) < n:
        raise ValueError("truncated index")
    info = dict(
        path=str(Path(f.filename).resolve()),
        state=f.attrs["state"],
        rows=n,
        packets=p,
        traces=list(f["waveforms"]),
        fields=[k for k in f["events"] if not sidecar(f["events"], k)],
        metadata=metadata(f),
    )
    if "run_summary" in f.attrs:
        info["run_summary"] = json.loads(f.attrs["run_summary"])
    return info


def inspect(path):
    with h5py.File(path, "r") as f:
        return _inspect(f)


def _ids(idx, start, stop):
    lo, hi = bounds(idx, start, stop)
    ids = idx[lo:hi]
    if len(ids) and (int(ids[0]) < start or int(ids[-1]) >= stop or np.any(ids[1:] <= ids[:-1])):
        raise ValueError("invalid event index " + idx.name)
    return lo, hi, ids


def rows(f, start=0, stop=None, fields=None):
    e = f["events"]
    end = int(f.attrs["committed"])
    stop = min(end, stop if stop is not None else end)
    if start < 0 or stop < start:
        raise ValueError("invalid range")
    out = [{} for _ in range(stop - start)]
    if not out:
        return out
    for key, d in e.items():
        if sidecar(e, key) or (fields is not None and key not in fields):
            continue
        idx = e.get(key + "_id")
        if idx is None:
            a = d[start:stop]
            if len(a) != len(out):
                raise ValueError("truncated " + key)
            for r, v in zip(out, a, strict=True):
                r[key] = int(v)
        else:
            lo, hi, ids = _ids(idx, start, stop)
            for i, v in zip(ids, d[lo:hi], strict=True):
                out[int(i) - start][key] = int(v)
    for k, g in f["waveforms"].items():
        if fields is not None and k not in fields:
            continue
        if "event_id" not in g and f.attrs["state"] != "closed":
            continue
        lo, hi, ids = _ids(g["event_id"], start, stop)
        if hi <= lo:
            continue
        off = g["offset"][lo:hi]
        length = g["length"][lo:hi]
        if len(off) != len(ids) or len(length) != len(ids) or np.any(off[1:] != off[:-1] + length[:-1]):
            raise ValueError("noncontiguous trace " + k)
        first = int(off[0])
        values = g["values"][first : int(off[-1]) + int(length[-1])]
        for i, a, b in zip(ids, off, length, strict=True):
            x = values[int(a) - first : int(a) + int(b) - first]
            if len(x) != b:
                raise ValueError("truncated " + k)
            out[int(i) - start][k] = x
    return out


@contextmanager
def _recovery(path, info, f):
    if path is None:
        yield None
        return
    path = Path(path).expanduser().absolute()
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    # Write and re-verify a sibling temporary archive. Hard link creation is atomic
    # and refuses a pre-existing destination, including one created concurrently.
    with TemporaryDirectory(dir=path.parent, prefix=".autodaq-") as folder:
        tmp = Path(folder) / "verified.h5"
        meta = dict(
            info["metadata"],
            recovered_from=info["path"],
            source_state=info["state"],
            source_software_version=info["metadata"].get("software_version"),
        )
        with Archive(tmp, meta) as dest:
            if "run_summary" in f.attrs:
                dest.f.attrs["run_summary"] = f.attrs["run_summary"]
            for key, value in f["logs"].attrs.items():
                dest.f["logs"].attrs["source_" + key] = value
            yield dest
        verify(tmp)
        os.link(tmp, path)
        info["recovered_to"] = str(path)


def verify(path, recover_to=None, *, check_source=False):
    """Check physical layout, content and optional ROOT or matrix origin. Recover a committed prefix only."""
    with h5py.File(path, "r") as f:
        info = _inspect(f)
        expected = check_structure(f)
        info["integrity"] = check_seal(f)
        if check_source:
            if info["metadata"].get("format") == "HDF5 matrix":
                from labflow.series import compare
            else:
                from .root import compare

            compare(f, info)
            info["source_verified"] = True
        counts = Counter()
        with _recovery(recover_to, info, f) as dest:
            for b in packets(f):
                if dest:
                    dest.packet(b)
            for i in range(0, info["rows"], 128):
                chunk = rows(f, i, i + 128)
                for j, r in enumerate(chunk, i):
                    counts.update(r.keys())
                    if (
                        r.pop("event_id") != j
                        or r.get("channel_id", -1) < 0
                        or (info["packets"] and not 0 <= r.get("packet", -1) < info["packets"])
                        or (not info["packets"] and "packet" in r)
                    ):
                        raise ValueError(f"bad row {j}")
                if dest:
                    dest.append(chunk)
            if counts != Counter(expected):
                raise ValueError("inconsistent archive field coverage")
    return info


def import_root(source, base, limit=None, *, start=0):
    """Import [start, start+limit) from a CoMPASS Data_R tree into a new archive."""
    from .root import import_interval

    return import_interval(source, base, limit, start)
