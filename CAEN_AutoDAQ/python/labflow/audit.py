"""Read-only study verification. No calls to the study runner or its selection helpers."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import h5py
import numpy as np
from caen_autodaq.spectroscopy import fit_roi
from caen_autodaq.storage import rows, verify
from scipy.signal import find_peaks
from scipy.stats import t

from .inputs import digest
from .protocol import Protocol
from .waveform import recorded_period, shape


def _check(ok, label):
    if not ok:
        raise ValueError(f"study audit failed: {label}")


def _json(path):
    return json.loads(path.read_text(encoding="utf8"))


def _match(saved, expected, label):
    if isinstance(expected, dict):
        _check(saved.keys() == expected.keys(), label)
        for key, value in expected.items():
            _match(saved[key], value, f"{label}.{key}")
    elif isinstance(expected, (tuple, list)):
        _check(len(saved) == len(expected), label)
        for j, value in enumerate(expected):
            _match(saved[j], value, f"{label}[{j}]")
    elif (
        isinstance(expected, (float, np.floating, np.ndarray)) and np.asarray(expected).dtype.kind == "f"
    ):
        _check(
            np.shape(saved) == np.shape(expected) and np.allclose(saved, expected, rtol=1e-8, atol=1e-10),
            label,
        )
    else:
        _check(np.array_equal(saved, expected), label)


def _inputs(s, p, check, resolve_path=None):
    a, b = s["source"], s["validation_source"]
    am, bm = a["metadata"], b["metadata"]
    gap = p.train_rows + p.gap_rows
    deferred = s.get("validation_after_freeze", False)
    if deferred and "validation" not in s:
        _check(a == b, "unexpected second input before freeze")
        split, start = "separate_files", 0
    elif a == b:
        split, start = "same_file_later_rows", gap
    else:
        _check(a["path"] != b["path"] and a["sha256"] != b["sha256"], "duplicate input")
        _check(recorded_period(am) == recorded_period(bm), "incompatible sample interval")
        for key in (
            "unit",
            "idn",
            "firmware_info",
            "board_info",
            "acquisition_config",
            "settings",
            "preamble",
            "trace_units",
            "trace_identity",
            "format",
        ):
            _check(am.get(key) == bm.get(key), f"incompatible {key}")
        shared = any(am.get(k) and am[k] == bm.get(k) for k in ("source_sha256", "source"))
        if shared:
            _check(bm["source_entry_start"] >= am.get("source_entry_start", 0) + gap, "source overlap")
        split, start = ("same_origin_later_rows" if shared else "separate_files"), 0
    _check(s["split"] == split and s["validation_start"] == start, "split")
    _check(not deferred or split == "separate_files", "separate validation run required")
    _check(a["rows"] >= p.train_rows and b["rows"] > start, "input rows")
    mapped = {}
    for info in [a] if a == b else [a, b]:
        m = info["metadata"]
        _check(info["state"] == m.get("source_state", "closed") == "closed", "input state")
        _check(
            not info.get("run_summary", {}).get("partial")
            and not m.get("sim")
            and not m.get("simulation"),
            "input type",
        )
        _check(
            p.trace in info["traces"] and (not p.flags_zero or "flags" in info["fields"]), "input fields"
        )
        recorded_period(m, p.dt_s)
        unit = m.get("trace_units", {}).get(p.trace, m.get("unit"))
        if unit:
            _check(p.unit in (unit, "input units"), "units")
        if check:
            original = Path(info["path"])
            path = resolve_path(original) if resolve_path else original
            mapped[original] = path
            _check(path.is_file() and digest(path) == info["sha256"], "input SHA-256")
            expected = dict(verify(path), sha256=info["sha256"])
            if path != original:
                expected["path"] = info["path"]
            _check(info == expected, "input metadata")
    if check and resolve_path:
        for info in (a, b):
            info["path"] = str(mapped[Path(info["path"])])


def _replay(path, start, stats, d, filters, p):
    """Scan the complete declared interval, including skipped rows, in bounded batches."""
    end = start + stats["scanned"]
    skips = Counter()
    n = 0
    fields = {p.trace, "channel_id", "event_id", "flags", "board", "analog_probe", "probe"}
    with h5py.File(path, "r") as src:
        for i in range(start, end, 128):
            traces = []
            for r in rows(src, i, min(i + 128, end), fields):
                board, probe = r.get("board"), r.get("probe", r.get("analog_probe"))
                if r["channel_id"] != p.channel:
                    skips["other_channel"] += 1
                elif p.board not in (None, board) or p.probe not in (None, probe):
                    skips["other_board_probe"] += 1
                elif p.trace not in r:
                    skips["missing_trace"] += 1
                else:
                    j = n + len(traces)
                    x = r[p.trace]
                    _check(stats["identity"] == [board, probe, len(x), str(x.dtype)], "trace identity")
                    _check(r["event_id"] == d["event_id"][j], "event order")
                    _check((p.flags_zero and r["flags"] != 0) == d["flag_reject"][j], "flags")
                    sha = hashlib.sha256(x.astype("<f8").tobytes()).hexdigest()
                    _check(sha.encode() == d["record_sha256"][j], "waveform SHA-256")
                    traces.append(x)
            if not traces:
                continue
            sl = slice(n, n + len(traces))
            n = sl.stop
            x = np.stack(traces).astype(np.float64, copy=False)
            base = x[:, : p.pre]
            z = p.sign * (x - base.mean(axis=1, keepdims=True))
            pulse = z[:, p.pre :]
            peak, rms = pulse.max(1), base.std(1)
            pileup = [
                len(find_peaks(y, prominence=limit, distance=p.pileup_separation)[0]) >= 2
                for y, limit in zip(pulse, np.maximum(7 * rms, p.pileup_fraction * peak), strict=True)
            ]
            actual = dict(
                baseline=base.mean(1),
                rms=rms,
                baseline_max=z[:, : p.pre].max(1),
                peak=peak,
                edge=np.isin(pulse.argmax(1), [0, pulse.shape[1] - 1]),
                pileup=np.array(pileup),
            )
            if p.rails:
                actual["rail"] = np.any((x <= p.rails[0]) | (x >= p.rails[1]), axis=1)
            for k, value in actual.items():
                _match(d[k][sl], value, k)
            for j, spec in enumerate(filters):
                y = shape(z, spec)
                _match(d["height"][sl, j], y[:, p.pre :].max(1), "height")
                _match(d["shaped_noise"][sl, j], y[:, p.pre // 2 : p.pre].std(1), "shaped noise")
    _check(n == stats["matched"] and skips == Counter(stats["skipped"]), "replayed row counts")


def _thresholds(d, s, p):
    use = (d["rms"] > 0) & ~d["flag_reject"]
    n = int(use.sum())
    _check(n > 0, "baseline count")
    rms = float(np.median(d["rms"][use]))
    trials, point = [], None
    for k in p.thresholds:
        threshold = rms * k
        crossing = int((d["baseline_max"][use] >= threshold).sum()) / n
        retention = int((d["peak"][use] >= threshold).sum()) / n
        ok = crossing <= p.baseline_crossing_cap and retention >= p.min_pulse_retention
        trials.append(
            dict(
                sigma=k,
                threshold=threshold,
                crossing_fraction=crossing,
                pulse_retention=retention,
                accepted=ok,
            )
        )
        if ok and point is None:
            point = dict(
                sigma=k, threshold=threshold, baseline_windows=n, rms=rms, max_rms=rms * p.max_rms_ratio
            )
    _check(trials == s["thresholds"] and point == s["operating_point"], "threshold scan")


def _ledger(g, s, p, filters, replay):
    train = g.name == "/training"
    stats = s[g.name[1:]]
    src = s["source" if train else "validation_source"]
    start = 0 if train else s["validation_start"]
    limit = p.train_rows if train else min(p.validation_rows, src["rows"] - start)
    scanned, n = stats["scanned"], stats["matched"]
    skips = stats["skipped"]
    _check(skips == json.loads(g.attrs["skipped"]) and min(skips.values()) >= 0, "skipped")
    _check(scanned == g.attrs["scanned"] == n + sum(skips.values()) <= limit, "scanned")
    _check(json.loads(g.attrs["filter_order"]) == [x.spec() for x in filters], "filter order")
    _check(json.loads(g.attrs["identity"]) == stats["identity"], "identity")
    d = {k: v[:] for k, v in g.items() if k != "example"}
    for k, v in d.items():
        _check(v.shape == ((n, len(filters)) if k in ("height", "shaped_noise") else (n,)), k)
        if v.dtype.kind == "f":
            _check(np.isfinite(v).all(), k)
    ids = d["event_id"]
    _check(
        start <= ids[0] == stats["first_row"] and stats["last_row"] == ids[-1] < start + scanned,
        "event bounds",
    )
    _check(ids.dtype.kind in "iu" and np.all(ids[1:] > ids[:-1]), "row overlap")
    hashes = d["record_sha256"]
    _check(all(re.fullmatch(b"[0-9a-f]{64}", h) for h in hashes), "record digest")
    _check(
        hashlib.sha256(g["example"][:].astype("<f8").tobytes()).hexdigest().encode() == hashes[0],
        "example",
    )
    for field in ("baseline", "rms"):
        _check(stats[field + "_median"] == np.median(d[field]), field)
    if replay:
        _replay(src["path"], start, stats, d, filters, p)
    if train:
        _thresholds(d, s, p)
    point = s["operating_point"]
    if point is None:
        reasons = np.full(n, "not_selected")
    else:
        bad = [
            d["flag_reject"],
            d["rail"] if p.rails else False,
            d["edge"],
            (d["rms"] <= 0) | (d["rms"] > point["max_rms"]),
            d["baseline_max"] >= point["threshold"],
            d["peak"] < point["threshold"],
            d["pileup"],
        ]
        reasons = np.select(
            bad,
            ["flag", "rail", "edge", "noise", "baseline_crossing", "below_threshold", "pileup"],
            "accepted",
        )
    _check(
        stats["reasons"] == dict(Counter(reasons)) and np.array_equal(d["reason"], reasons.astype("S")),
        "cuts",
    )
    ok = reasons == "accepted"
    _check(stats["valid"] == ok.sum(), "valid count")
    if train or ok.sum() < p.target:
        _check(scanned == limit, "premature stop")
    else:
        _check(ok.sum() == p.target and ok[-1] and ids[-1] + 1 == start + scanned, "target stop")
    return hashes, d["height"][ok], d["shaped_noise"][ok]


def _fits(values, p, group=None):
    fits = []
    for j, h in enumerate(values.T):
        counts, edges = np.histogram(h, p.bins, p.roi)
        try:
            fit, curves = fit_roi(h, p.bins, p.roi)
            if counts.sum() < p.min_roi_entries:
                fit["reasons"].append("low_roi_count")
                fit["accepted"] = False
        except (ValueError, RuntimeError, FloatingPointError) as exc:
            fit = dict(accepted=False, reasons=[str(exc)], entries=int(counts.sum()), peaks=[])
            curves = dict(counts=counts, edges=edges, centers=(edges[1:] + edges[:-1]) / 2)
        _check(fit["entries"] == counts.sum() and np.array_equal(curves["counts"], counts), "ROI count")
        if j and fits[0]["accepted"] and fit["accepted"]:
            ref = fits[0]["peaks"][0]
            if 2 * abs(fit["peaks"][0]["centroid"] - ref["centroid"]) > ref["fwhm"]:
                fit["reasons"].append("peak_identity_drift")
                fit["accepted"] = False
        if group is not None:
            _match({k: v[:] for k, v in group[str(j)].items()}, curves, group.name)
        fits.append(fit)
    return fits


def _compare(g, records, height, noise, filters, p, gains=None):
    if gains is None:
        ref = height[:, 0]
        gains = [1.0]
        for h in height[:, 1:].T:
            valid = (p.roi[0] <= ref) & (ref <= p.roi[1]) & (h > 0)
            gains.append(float(np.median(ref[valid] / h[valid])) if valid.any() else 1.0)
    fits = _fits(height * gains, p, g)
    for j, (r, spec) in enumerate(zip(records, filters, strict=True)):
        _check(
            r["spec"] == spec.spec() and r["method"] == spec.label and r["gain"] == gains[j],
            "filter or gain",
        )
        _match(r["noise"], np.median(noise[:, j]) * gains[j], "noise")
        _match(r["fit"], fits[j], f"fit {j}")
    return fits


def _interval(fits, values, p):
    def delta(pair):
        a, b = (f["peaks"][0]["resolution_pct"] for f in pair)
        return b - a

    if not all(f["accepted"] for f in fits):
        return dict(status="fit_rejected")
    diff = delta(fits)
    blocks = np.array_split(values, p.blocks)
    loo = []
    for j in range(p.blocks):
        subset = np.vstack(blocks[:j] + blocks[j + 1 :])
        pair = _fits(subset, p)
        if not all(f["accepted"] for f in pair):
            return dict(status="unstable_blocks", delta_pp=diff)
        loo.append(delta(pair))
    se = np.linalg.norm(loo - np.mean(loo)) * np.sqrt(1 - 1 / p.blocks)
    ci = t.interval(0.95, df=p.blocks - 1, loc=diff, scale=se) if se else (diff, diff)
    return dict(
        status="estimated", delta_pp=diff, leave_one_out=loo, blocks=p.blocks, se_pp=se, ci95_pp=ci
    )


def _results(folder, manifest, f, s, p, replay):
    hashes, h, noise = _ledger(f["training"], s, p, p.filters, replay)
    _check(
        ("candidates" in s) == ("train_fit" in f) == ("fits.csv" in manifest) == bool(len(h)),
        "candidate stage",
    )
    eligible = []
    if len(h):
        fits = _compare(f["train_fit"], s["candidates"], h, noise, p.filters, p)
        eligible = [j for j, fit in enumerate(fits) if j and fit["accepted"] and fits[0]["accepted"]]
    frozen = bool(eligible)
    _check(("validation" in f) == ("frozen.json" in manifest) == frozen, "freeze stage")
    for key in ("validation", "chosen", "frozen_sha256"):
        _check((key in s) == frozen, key)
    enough = s.get("validation", {}).get("valid", 0) == p.target
    _check(
        ("validation_fit" in f) == ("paired" in s) == ("comparison" in s) == enough, "comparison stage"
    )
    if not frozen:
        return "inconclusive"
    idx = min(eligible, key=lambda j: fits[j]["peaks"][0]["resolution_pct"])
    pair = [p.filters[0], p.filters[idx]]
    gains = [1.0, s["candidates"][idx]["gain"]]
    _check(
        s["chosen"] == pair[1].label and manifest["frozen.json"] == s["frozen_sha256"], "frozen selection"
    )
    lock = _json(folder / "frozen.json")
    _check(
        lock
        == dict(
            protocol_sha256=manifest["protocol.json"],
            training_input=s["source"]["sha256"],
            validation_input=None
            if s.get("validation_after_freeze")
            else s["validation_source"]["sha256"],
            point=s["operating_point"],
            filters=[a.spec() for a in pair],
            gains=gains,
            chosen_index=idx,
            utc=lock["utc"],
            validation_start=s["validation_start"],
            **p.timebase(),
        ),
        "frozen settings",
    )
    _check(s["training"]["identity"] == s["validation"]["identity"], "split identity")
    other, h, noise = _ledger(f["validation"], s, p, pair, replay)
    _check(not np.intersect1d(hashes, other).size, "overlapping waveforms")
    if not enough:
        return "insufficient"
    fits = _compare(f["validation_fit"], s["paired"], h, noise, pair, p, gains)
    interval = _interval(fits, h * gains, p)
    _match(s["comparison"], interval, "comparison")
    return "completed" if interval["status"] == "estimated" else "inconclusive"


def audit(folder, *, check_inputs=True, recompute=False, resolve_path=None):
    """Verify a finished study and optionally replay raw records. Raise ValueError on mismatch."""
    _check(check_inputs or not recompute, "recompute requires checking inputs")
    folder = Path(folder).expanduser().resolve()
    try:
        files = list(folder.iterdir())
        _check(all(a.is_file() and not a.is_symlink() for a in files), "unexpected file type")
        manifest = _json(folder / "manifest.json")
        required = {
            "protocol.json",
            "events.h5",
            "report.html",
            "diagnostics.png",
            "operations.jsonl",
            "summary.json",
            "status.json",
        }
        _check(required <= set(manifest), "incomplete manifest")
        _check(
            {a.name: digest(a) for a in files if a.name != "manifest.json"} == manifest,
            "manifest SHA-256",
        )
        s = _json(folder / "summary.json")
        p = Protocol.model_validate(_json(folder / "protocol.json"))
        _check(s["plan"] == p.model_dump(), "protocol")
        _check(p.resolve(s["source"]["metadata"]) == p, "resolved timebase")
        _check(s.get("timing") == p.timebase().get("timing"), "physical shaping settings")
        _inputs(s, p, check_inputs, resolve_path)
        with h5py.File(folder / "events.h5", "r") as f:
            status = _results(folder, manifest, f, s, p, recompute)
        valid = s.get("validation", {}).get("valid", 0)
        journal = [
            json.loads(line)
            for line in (folder / "operations.jsonl").read_text(encoding="utf8").splitlines()
        ]
        stages = ["preflight", "training"]
        if "validation" in s:
            stages.append("frozen")
            if s.get("validation_after_freeze"):
                stages.append("acquired")
                _check(
                    [s["validation_source"]["sha256"]]
                    == [row["message"][-64:] for row in journal if row["stage"] == "acquired"],
                    "acquisition digest",
                )
            stages.append("validation")
        if "paired" in s:
            stages.append("comparison")
        stages.append(status)
        seen = [row["stage"] for row in journal]
        if "validation" in s:
            frozen = _json(folder / "frozen.json")
            _check(
                seen.count("frozen") == 1
                and s["created"] <= frozen["utc"] <= journal[seen.index("frozen")]["utc"],
                "freeze timing",
            )
        _check(
            list(dict.fromkeys(seen)) == stages and seen == sorted(seen, key=stages.index),
            "journal order",
        )
        last = journal[-1]
        _check(
            last == _json(folder / "status.json")
            and status == s["status"]
            and (last["message"], last["done"], last["total"]) == (s["decision"], valid, p.target),
            "final status",
        )
        return dict(
            ok=True,
            folder=str(folder),
            status=status,
            valid=valid,
            target=p.target,
            train_valid=s["training"]["valid"],
            inputs_checked=check_inputs,
            recomputed=recompute,
            files=len(manifest),
            manifest_sha256=digest(folder / "manifest.json"),
        )
    except (
        OSError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ArithmeticError,
        RuntimeError,
    ) as exc:
        raise ValueError(f"invalid study: {exc}") from exc
