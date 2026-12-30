"""Auditable training, frozen operating point, and untouched validation on acquired signals."""

import hashlib
import os
import platform
from concurrent.futures import CancelledError
from dataclasses import dataclass
from pathlib import Path

import h5py
import numpy as np
import scipy
from caen_autodaq.spectroscopy import fit_roi
from caen_autodaq.storage import asjson, now, rows, unique, verify
from scipy.signal import find_peaks
from scipy.stats import t

from . import __version__
from .inputs import digest
from .protocol import Protocol
from .waveform import recorded_period, shape


def write_json(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(asjson(obj), encoding="utf8")
    os.replace(tmp, path)


class Journal:
    def __init__(self, folder, cancel, notify):
        self.folder = folder
        self.cancel = cancel
        self.notify = notify

    def check(self):
        if self.cancel is not None and self.cancel.is_set():
            raise CancelledError("study cancelled")

    def post(self, stage, message, done=0, total=0):
        item = dict(stage=stage, message=message, done=done, total=total, utc=now())
        with (self.folder / "operations.jsonl").open("a", encoding="utf8") as f:
            f.write(asjson(item) + "\n")
        write_json(self.folder / "status.json", item)
        if self.notify:
            self.notify(item)


def _preflight(path, p):
    path = Path(path).expanduser().resolve()
    initial = digest(path)
    info = verify(path)
    if info["state"] != "closed" or info.get("run_summary", {}).get("partial"):
        raise ValueError("incomplete input archive")
    if info["metadata"].get("source_state", "closed") != "closed":
        raise ValueError("recovered incomplete run")
    if p.trace not in info["traces"]:
        raise ValueError(f"trace {p.trace} unavailable")
    if p.flags_zero and "flags" not in info["fields"]:
        raise ValueError("flags required but missing")
    meta = info["metadata"]
    if meta.get("sim") or meta.get("simulation"):
        raise ValueError("requires recorded data")
    recorded_period(meta, p.dt_s)
    unit = meta.get("trace_units", {}).get(p.trace, meta.get("unit"))
    if unit and p.unit not in ("input units", unit):
        raise ValueError("incompatible units")
    info["sha256"] = initial
    return info


def _split(train, test, p):
    if train["rows"] < p.train_rows:
        raise ValueError("not enough training rows")
    start = p.train_rows + p.gap_rows
    if test is train:
        if train["rows"] <= start:
            raise ValueError("no later validation rows")
        return start, "same_file_later_rows"
    if train["sha256"] == test["sha256"]:
        raise ValueError("duplicate input archive")
    a, b = train["metadata"], test["metadata"]
    if recorded_period(a) != recorded_period(b):
        raise ValueError("source mismatch: sample interval")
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
        if a.get(key) != b.get(key):
            raise ValueError("source mismatch: " + key)
    if (a.get("source_sha256") and a.get("source_sha256") == b.get("source_sha256")) or (
        a.get("source") and a.get("source") == b.get("source")
    ):
        if b.get("source_entry_start", -1) < a.get("source_entry_start", 0) + start:
            raise ValueError("source intervals overlap or are out of order")
        return 0, "same_origin_later_rows"
    return 0, "separate_files"


@dataclass
class Data:
    ids: np.ndarray
    values: dict
    heights: np.ndarray
    noise: np.ndarray
    identity: tuple
    record_hashes: np.ndarray
    trace: np.ndarray
    skipped: dict
    scanned: int


def _raw_quality(x, p):
    x = x.astype(np.float64, copy=False)
    baseline = x[:, : p.pre]
    mu = baseline.mean(1)
    z = (x - mu[:, None]) * p.sign
    rms = baseline.std(1)
    s = z[:, p.pre :]
    peak = s.max(1)
    # A second well separated local maximum must exceed both prominence floors.
    multiple = np.array(
        [
            len(
                find_peaks(
                    row, distance=p.pileup_separation, prominence=max(7 * r, p.pileup_fraction * h)
                )[0]
            )
            > 1
            for row, r, h in zip(s, rms, peak, strict=True)
        ]
    )
    q = dict(
        baseline=mu,
        rms=rms,
        baseline_max=z[:, : p.pre].max(1),
        peak=peak,
        pileup=multiple,
        edge=(s.argmax(1) == 0) | (s.argmax(1) == s.shape[1] - 1),
    )
    if p.rails is not None:
        q["rail"] = (x.min(1) <= p.rails[0]) | (x.max(1) >= p.rails[1])
    return z, q


def _cuts(v, point):
    reasons = np.full(len(v["rms"]), "accepted", dtype="U24")
    for name, bad in [
        ("flag", v["flag_reject"]),
        ("rail", v.get("rail", False)),
        ("edge", v["edge"]),
        ("noise", (v["rms"] <= 0) | (v["rms"] > point["max_rms"])),
        ("baseline_crossing", v["baseline_max"] >= point["threshold"]),
        ("below_threshold", v["peak"] < point["threshold"]),
        ("pileup", v["pileup"]),
    ]:
        reasons[(reasons == "accepted") & bad] = name
    return reasons


def _records(info, start, stop, p, filters, log, point=None):
    stage = "training" if point is None else "validation"
    total = stop - start
    acc = {}
    ids = []
    hashes = []
    heights = []
    noise = []
    identity = None
    example = None
    skipped = dict(other_channel=0, other_board_probe=0, missing_trace=0)
    accepted = 0
    scanned = 0
    fields = {p.trace, "board", "probe", "analog_probe", "flags", "channel_id", "event_id"}
    with h5py.File(info["path"], "r") as f:
        for i in range(start, stop, 64):
            log.check()
            if (i - start) % 1024 == 0:
                log.post(
                    stage,
                    "筛选与成形" if stage == "training" else f"验证已保留 {accepted} 条",
                    i - start,
                    total,
                )
            group = []
            ix = []
            flags = []
            skips = []
            for r in rows(f, i, min(stop, i + 64), fields):
                probe = r.get("probe", r.get("analog_probe"))
                if r["channel_id"] != p.channel:
                    key = "other_channel"
                elif (p.board is not None and p.board != r.get("board")) or (
                    p.probe is not None and p.probe != probe
                ):
                    key = "other_board_probe"
                elif p.trace not in r:
                    key = "missing_trace"
                else:
                    a = r[p.trace]
                    current = (r.get("board"), probe, len(a), str(a.dtype))
                    if identity and current != identity:
                        raise ValueError("mixed trace identities or sample lengths")
                    identity = current
                    if len(a) <= p.pre + 2:
                        raise ValueError("baseline leaves no pulse interval")
                    if p.flags_zero and "flags" not in r:
                        raise ValueError("missing flags")
                    if not np.isfinite(a).all():
                        raise ValueError("non-finite sample")
                    group.append(a)
                    ix.append(r["event_id"])
                    flags.append(p.flags_zero and r["flags"] != 0)
                    continue
                skips.append((r["event_id"], key))
            end = min(stop, i + 64)
            if group:
                x = np.stack(group)
                z, v = _raw_quality(x, p)
                v["flag_reject"] = np.asarray(flags)
                if point is not None:
                    keep = np.flatnonzero(_cuts(v, point) == "accepted")
                    if accepted + len(keep) >= p.target:
                        n = int(keep[p.target - accepted - 1]) + 1
                        end = ix[n - 1] + 1
                        x = x[:n]
                        z = z[:n]
                        ix = ix[:n]
                        v = {k: a[:n] for k, a in v.items()}
                    accepted = min(p.target, accepted + len(keep))
                if example is None:
                    example = x[0].copy()
                ids.extend(ix)
                hashes.extend(hashlib.sha256(np.ascontiguousarray(a, dtype="<f8")).hexdigest() for a in x)
                for k, a in v.items():
                    acc.setdefault(k, []).append(a)
                h = []
                rms = []
                for s in filters:
                    y = shape(z, s)
                    h.append(y[:, p.pre :].max(1))
                    rms.append(y[:, p.pre // 2 : p.pre].std(1))
                heights.append(np.column_stack(h))
                noise.append(np.column_stack(rms))
            for j, key in skips:
                if j < end:
                    skipped[key] += 1
            scanned = end - start
            if accepted >= p.target:
                break
    if not ids:
        raise ValueError("no matching traces")
    d = Data(
        np.asarray(ids),
        {k: np.concatenate(v) for k, v in acc.items()},
        np.vstack(heights),
        np.vstack(noise),
        identity,
        np.asarray(hashes, dtype="S64"),
        example,
        skipped,
        scanned,
    )
    if len(d.ids) + sum(skipped.values()) != d.scanned:
        raise RuntimeError("event accounting failed")
    return d


def _threshold(data, p):
    v = data.values
    base = ~v["flag_reject"] & (v["rms"] > 0)
    if not base.any():
        raise ValueError("no usable pretrigger windows")
    scale = float(np.median(v["rms"][base]))
    trial = []
    for k in p.thresholds:
        th = scale * k
        fraction = np.mean(v["baseline_max"][base] >= th)
        retained = np.mean(v["peak"][base] >= th)
        trial.append(
            dict(
                sigma=k,
                threshold=th,
                crossing_fraction=fraction,
                pulse_retention=retained,
                accepted=bool(fraction <= p.baseline_crossing_cap and retained >= p.min_pulse_retention),
            )
        )
    selected = next((r for r in trial if r["accepted"]), None)
    if selected is None:
        return None, trial
    return dict(
        rms=scale,
        max_rms=scale * p.max_rms_ratio,
        threshold=selected["threshold"],
        sigma=selected["sigma"],
        baseline_windows=int(base.sum()),
    ), trial


def _store(file, key, data, reasons, shapers):
    g = file.create_group(key)
    for name, v in {
        **data.values,
        "event_id": data.ids,
        "record_sha256": data.record_hashes,
        "height": data.heights,
        "shaped_noise": data.noise,
        "reason": np.asarray(reasons, dtype="S24"),
    }.items():
        g.create_dataset(name, data=v, compression="lzf", fletcher32=True)
    g.attrs.update(
        filter_order=asjson([s.spec() for s in shapers]),
        identity=asjson(data.identity),
        scanned=data.scanned,
        skipped=asjson(data.skipped),
    )
    g.create_dataset("example", data=data.trace)
    mask = reasons == "accepted"
    codes, counts = np.unique(reasons, return_counts=True)
    group = dict(zip(codes.tolist(), counts.tolist(), strict=True))
    return dict(
        scanned=data.scanned,
        matched=len(reasons),
        valid=int(mask.sum()),
        skipped=data.skipped,
        reasons=group,
        baseline_median=float(np.median(data.values["baseline"])),
        rms_median=float(np.median(data.values["rms"])),
        first_row=int(data.ids[0]),
        last_row=int(data.ids[-1]),
        identity=data.identity,
    )


def _fit(v, p):
    try:
        s, c = fit_roi(v, p.bins, p.roi)
        if s["entries"] < p.min_roi_entries:
            s["accepted"] = False
            s["reasons"].append("low_roi_count")
        return s, c
    except (ValueError, RuntimeError, FloatingPointError) as e:
        counts, edges = np.histogram(v, p.bins, p.roi)
        return dict(accepted=False, reasons=[str(e)], entries=int(counts.sum()), peaks=[]), dict(
            counts=counts, edges=edges, centers=(edges[1:] + edges[:-1]) / 2
        )


def _compare(data, accept, filters, p, gains=None):
    heights = data.heights[accept]
    records = []
    curves = []
    if not len(heights):
        raise ValueError("no accepted records")
    ref = heights[:, 0]
    selected = (ref >= p.roi[0]) & (ref <= p.roi[1])
    for j, s in enumerate(filters):
        h = heights[:, j]
        if gains is None:
            good = selected & (h > 0)
            gain = 1.0 if j == 0 or not good.any() else float(np.median(ref[good] / h[good]))
        else:
            gain = gains[j]
        fit, c = _fit(gain * h, p)
        if j and fit["accepted"] and records[0]["fit"]["accepted"]:
            expected = records[0]["fit"]["peaks"][0]
            if abs(fit["peaks"][0]["centroid"] - expected["centroid"]) > expected["fwhm"] * 0.5:
                fit["accepted"] = False
                fit["reasons"].append("peak_identity_drift")
        records.append(
            dict(
                method=s.label,
                spec=s.spec(),
                gain=gain,
                fit=fit,
                noise=float(np.median(data.noise[accept, j]) * gain),
            )
        )
        curves.append(c)
    return records, curves


def _jackknife(data, ok, p, records):
    left, right = [r["fit"] for r in records]
    if not left["accepted"] or not right["accepted"]:
        return dict(status="fit_rejected")
    values = data.heights[ok] * [r["gain"] for r in records]
    delta = right["peaks"][0]["resolution_pct"] - left["peaks"][0]["resolution_pct"]
    blocks = np.array_split(np.arange(len(values)), p.blocks)
    estimates = []
    for block in blocks:
        a = np.delete(values, block, axis=0)
        fits = [_fit(v, p)[0] for v in a.T]
        if (
            not all(f["accepted"] for f in fits)
            or abs(fits[0]["peaks"][0]["centroid"] - fits[1]["peaks"][0]["centroid"])
            > 0.5 * fits[0]["peaks"][0]["fwhm"]
        ):
            return dict(status="unstable_blocks", delta_pp=delta)
        estimates.append(fits[1]["peaks"][0]["resolution_pct"] - fits[0]["peaks"][0]["resolution_pct"])
    err = np.std(estimates) * np.sqrt(p.blocks - 1)
    half = float(t.ppf(0.975, p.blocks - 1) * err)
    return dict(
        status="estimated",
        delta_pp=delta,
        se_pp=err,
        ci95_pp=[delta - half, delta + half],
        blocks=p.blocks,
        leave_one_out=estimates,
    )


def _save_curves(g, curves):
    for i, c in enumerate(curves):
        f = g.create_group(str(i))
        for k, v in c.items():
            f[k] = v


def _finish(folder, summary, log):
    from .publication import publish

    write_json(folder / "summary.json", summary)
    publish(folder, summary)
    log.post(
        summary["status"],
        summary["decision"],
        summary.get("validation", {}).get("valid", 0),
        summary["plan"]["target"],
    )
    write_json(
        folder / "manifest.json",
        {
            f.name: digest(f)
            for f in sorted(folder.iterdir())
            if f.is_file() and f.name != "manifest.json"
        },
    )
    return dict(
        folder=str(folder),
        report=str(folder / "report.html"),
        status=summary["status"],
        decision=summary["decision"],
        valid=summary.get("validation", {}).get("valid", 0),
        target=summary["plan"]["target"],
        comparison=summary.get("comparison"),
        chosen=summary.get("chosen"),
    )


def run_study(
    path,
    protocol,
    *,
    validation_path=None,
    base="results",
    cancel=None,
    notify=None,
    validation_factory=None,
    replication=None,
):
    """Freeze choices before validation. Only a local supervisor may supply a fresh-run callback."""
    p = Protocol.model_validate(protocol)
    if replication is not None and (validation_factory is not None or p != replication.protocol):
        raise ValueError("replication requires unchanged protocol and archived inputs")
    if validation_factory is not None and (
        not callable(validation_factory) or validation_path is not None
    ):
        raise ValueError("supply either a validation path or a local acquisition callback")
    folder = unique(base, "study")
    log = Journal(folder, cancel, notify)
    try:
        log.post("preflight", "核验输入与实验协议")
        log.check()
        train = _preflight(path, p)
        p = p.resolve(train["metadata"])
        write_json(folder / "protocol.json", p.model_dump())
        test = train if validation_path is None else _preflight(validation_path, p)
        if validation_factory is not None:
            if train["rows"] < p.train_rows:
                raise ValueError("not enough training rows")
            start, split = 0, "separate_files"
        else:
            start, split = _split(train, test, p)
        s = dict(
            version=__version__,
            created=now(),
            runtime=dict(
                python=platform.python_version(),
                numpy=np.__version__,
                scipy=scipy.__version__,
                h5py=h5py.__version__,
            ),
            plan=p.model_dump(),
            split=split,
            source=train,
            validation_source=test,
            validation_after_freeze=validation_factory is not None,
            validation_start=start,
            status="inconclusive",
            **p.timebase(),
        )
        if replication is not None:
            s["replication"] = replication.link
        with h5py.File(folder / "events.h5", "x") as f:
            data = _records(train, 0, p.train_rows, p, p.filters, log)
            point, trials = _threshold(data, p)
            s.update(operating_point=point, thresholds=trials)
            if point is None:
                s.update(decision="预触发过阈比例与脉冲保留率没有同时达标，未进入验证。")
                s["training"] = _store(
                    f, "training", data, np.full(len(data.ids), "not_selected"), p.filters
                )
            else:
                reasons = _cuts(data.values, point)
                valid = reasons == "accepted"
                s["training"] = _store(f, "training", data, reasons, p.filters)
                if not valid.any():
                    s["decision"] = "训练集没有符合筛选标准的记录。"
                else:
                    candidates, curves = _compare(data, valid, p.filters, p)
                    s["candidates"] = candidates
                    _save_curves(f.create_group("train_fit"), curves)
                    eligible = [j for j, c in enumerate(candidates) if j and c["fit"]["accepted"]]
                    if not eligible or not candidates[0]["fit"]["accepted"]:
                        s.update(decision="参考峰或所有候选峰未通过质量检查，未打开验证区。")
                    else:
                        idx = min(
                            eligible, key=lambda j: candidates[j]["fit"]["peaks"][0]["resolution_pct"]
                        )
                        chosen = candidates[idx]
                        s["chosen"] = chosen["method"]
                        filters = [p.filters[0], p.filters[idx]]
                        gains = [candidates[0]["gain"], chosen["gain"]]
                        frozen = dict(
                            protocol_sha256=digest(folder / "protocol.json"),
                            training_input=train["sha256"],
                            validation_input=test["sha256"] if validation_factory is None else None,
                            point=point,
                            filters=[x.spec() for x in filters],
                            gains=gains,
                            chosen_index=idx,
                            utc=now(),
                            validation_start=start,
                            **p.timebase(),
                        )
                        if replication is not None:
                            replication.check_lock(frozen, test, split)
                        write_json(folder / "frozen.json", frozen)
                        s["frozen_sha256"] = digest(folder / "frozen.json")
                        f.flush()
                        log.post("frozen", f"训练完成 · 已锁定 {s['chosen']} 和比较区间")
                        if validation_factory is not None:
                            log.check()
                            if digest(train["path"]) != train["sha256"]:
                                raise ValueError("training input changed")
                            new_path = validation_factory(folder / "frozen.json")
                            log.check()
                            test = _preflight(new_path, p)
                            if _split(train, test, p) != (0, "separate_files"):
                                raise ValueError("new acquisition must be a separate run")
                            s["validation_source"] = test
                            log.post("acquired", "独立验证文件已核验 · " + test["sha256"])
                        d = _records(
                            test,
                            start,
                            min(start + p.validation_rows, test["rows"]),
                            p,
                            filters,
                            log,
                            point,
                        )
                        if data.identity != d.identity:
                            raise ValueError("incompatible traces across validation split")
                        if np.intersect1d(data.record_hashes, d.record_hashes).size:
                            raise ValueError("repeated training waveform in validation")
                        if replication is not None:
                            replication.check_rows(d.record_hashes)
                        if digest(folder / "frozen.json") != s["frozen_sha256"]:
                            raise ValueError("frozen settings changed")
                        reasons = _cuts(d.values, point)
                        ok = reasons == "accepted"
                        s["validation"] = _store(f, "validation", d, reasons, filters)
                        if ok.sum() != p.target:
                            s.update(
                                status="insufficient",
                                decision="验证有效数未达到预设目标，禁止用不足样本给出优劣结论。",
                            )
                        else:
                            log.post("comparison", "同一批验证事件配对拟合与分块不确定度评估")
                            records, c = _compare(d, ok, filters, p, gains)
                            s["paired"] = records
                            _save_curves(f.create_group("validation_fit"), c)
                            comparison = _jackknife(d, ok, p, records)
                            s["comparison"] = comparison
                            if comparison["status"] == "estimated":
                                lo, hi = comparison["ci95_pp"]
                                s.update(
                                    status="completed",
                                    decision=(
                                        "候选分辨率较低，建议在新 Run 复测。"
                                        if hi < 0
                                        else "参考分辨率较低，保留参考设置。"
                                        if lo > 0
                                        else "差值区间包含零，无法确认改进。"
                                    ),
                                )
                            else:
                                s["decision"] = "验证峰或分块稳定性未通过，暂不推荐改动。"
        if replication is not None and "validation" not in s:
            raise ValueError("unable to reproduce original selection")
        for item in [train] if test is train else [train, test]:
            if digest(item["path"]) != item["sha256"]:
                raise ValueError("source changed during analysis")
        log.check()
        return _finish(folder, s, log)
    except BaseException as e:
        log.post(
            "cancelled" if isinstance(e, (CancelledError, KeyboardInterrupt)) else "failed",
            str(e) or type(e).__name__,
        )
        raise
