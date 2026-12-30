"""Bounded-memory offline analysis. Input files are never changed."""

import hashlib
import time
from pathlib import Path

import h5py
import numpy as np

from .. import __version__
from ..noise import noise
from ..signal_processing import features
from ..spectroscopy import fit
from ..storage import asjson, inspect, now, rows, unique
from .reporting import comparison, single


def selections(path, channel, trace, start=0, limit=None, flags_zero=False, board=None, probe=None):
    if start < 0 or (limit is not None and limit < 1):
        raise ValueError("invalid start or limit")
    with h5py.File(path, "r") as f:
        n = int(f.attrs["committed"])
        if trace not in f["waveforms"]:
            raise ValueError(f"missing trace {trace}, available: {list(f['waveforms'])}")
        if flags_zero and "flags" not in f["events"]:
            raise ValueError("flags unavailable")
        taken = 0
        identity = None
        for i in range(start, n, 64):
            group = []
            for r in rows(
                f,
                i,
                i + 64,
                {
                    "event_id",
                    "channel_id",
                    "energy",
                    "timestamp",
                    "flags",
                    "board",
                    "probe",
                    "analog_probe",
                    trace,
                },
            ):
                if (
                    r["channel_id"] != channel
                    or trace not in r
                    or not len(r[trace])
                    or (flags_zero and r.get("flags") != 0)
                ):
                    continue
                key = r.get("board"), r.get("probe", r.get("analog_probe")), len(r[trace])
                if (board is not None and key[0] != board) or (probe is not None and key[1] != probe):
                    continue
                if identity is not None and identity != key:
                    raise ValueError("mixed boards, probe types or trace lengths, narrow selection")
                identity = key
                group.append(r)
                taken += 1
                if taken == limit:
                    break
            if group:
                yield group, np.stack([r[trace] for r in group])
            if taken == limit:
                break
        if not taken:
            raise ValueError("no matching waveform rows")


def provenance(path, params):
    p = Path(path).resolve()
    info = inspect(p)
    if (
        info["state"] != "closed"
        or info.get("run_summary", {}).get("partial")
        or info["metadata"].get("source_state", "closed") != "closed"
    ):
        raise ValueError("请选择完整且已关闭的归档")
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return dict(input=info, sha256=h.hexdigest(), created=now(), version=__version__, parameters=params)


def fitted(v, bins, roi, peaks, bg):
    try:
        return fit(v, bins, roi, peaks, bg)
    except (ValueError, RuntimeError, FloatingPointError) as exc:
        y, e = np.histogram(v, bins=bins)
        return dict(error=str(exc)), dict(centers=(e[1:] + e[:-1]) / 2, counts=y)


def report(out, summary, panels):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(12, 3.35 * ((len(panels) + 1) // 2)), layout="constrained")
    FigureCanvasAgg(fig)
    for i, (title, curves) in enumerate(panels):
        ax = fig.add_subplot((len(panels) + 1) // 2, 2, i + 1)
        ax.set_title(title, loc="left", fontweight="bold")
        if isinstance(curves, np.ndarray):
            im = ax.imshow(curves, aspect="auto", cmap="coolwarm")
            fig.colorbar(im, ax=ax)
        else:
            for j, (name, x, y) in enumerate(curves):
                ax.plot(x, y, label=name, color=["#027d77", "#e07743", "#4264a0"][j % 3], lw=1.2)
            ax.grid(alpha=0.2)
            ax.legend()
    fig.savefig(out / "analysis.png", dpi=140)
    (out / "summary.json").write_text(asjson(summary))
    return single(out, summary)


def unchanged(path, summary):
    from labflow.inputs import digest

    if digest(path) != summary["sha256"]:
        raise ValueError("分析期间归档已更改，请重新核实源文件")


def analyze(
    path,
    base="results",
    channel=0,
    trace="raw_adc",
    pre=128,
    rise=32,
    flat=12,
    tau=0.0,
    sign=1,
    start=0,
    limit=None,
    flags_zero=False,
    fs=None,
    electrons_per_code=None,
    bins=256,
    roi=None,
    peaks=1,
    background=True,
    save_traces=False,
    board=None,
    probe=None,
    shaper=None,
    sample_rate_hz=None,
    pileup_distance=None,
):
    params = locals().copy()
    from labflow.waveform import Shaper, rate_hz, recorded_period, sample_period

    params.pop("path")
    params.pop("base")
    if not 16 <= bins <= 8192:
        raise ValueError("invalid bins")
    if roi is not None and (len(roi) != 2 or roi[0] >= roi[1]):
        raise ValueError("invalid ROI")
    if start < 0 or (limit is not None and limit < 1):
        raise ValueError("invalid selection")
    s = provenance(path, params)
    if trace in ("energy", "charge"):
        if (
            any(v is not None for v in (fs, electrons_per_code, shaper, sample_rate_hz, pileup_distance))
            or save_traces
        ):
            raise ValueError("recorded scalars cannot provide noise or shaped waveforms")
        values = []
        ids = []
        boards = set()
        with h5py.File(path, "r") as f:
            if trace not in f["events"]:
                raise ValueError("recorded field missing")
            for i in range(start, int(f.attrs["committed"]), 4096):
                for r in rows(
                    f, i, i + 4096, {"channel_id", "event_id", "board", "flags", "probe", trace}
                ):
                    if r["channel_id"] != channel or trace not in r:
                        continue
                    if flags_zero and r.get("flags") != 0:
                        continue
                    if board is not None and board != r.get("board"):
                        continue
                    if probe is not None and probe != r.get("probe"):
                        continue
                    boards.add(r.get("board"))
                    values.append(r[trace])
                    ids.append(r["event_id"])
                    if len(ids) == limit:
                        break
                if len(ids) == limit:
                    break
        if not ids or len(boards) > 1:
            raise ValueError("empty selection or mixed boards")
        unchanged(path, s)
        out = unique(base, "recorded")
        summary, sp = fitted(values, bins, roi, peaks, background)
        s.update(rows=len(ids), recorded=summary)
        dest = out / "analysis.h5"
        with h5py.File(dest, "x") as f:
            g = f.create_group("analysis")
            g.attrs["summary"] = asjson(s)
            g["event_id"] = ids
            group = g.create_group("spectra")
            for k, v in sp.items():
                group[k] = v
        curves = [(trace, sp["centers"], sp["counts"])]
        if "fit_x" in sp:
            curves.append(("fit", sp["fit_x"], sp["fit_y"]))
        return dict(
            rows=len(ids),
            data=str(dest),
            recorded=summary,
            report=report(out, s, [("Recorded " + trace, curves)]),
        )
    if trace not in s["input"]["traces"]:
        raise ValueError("missing trace " + trace)
    meta = s["input"]["metadata"]
    dt = recorded_period(
        meta, sample_period(dt_s=sample_period(sample_rate_hz=fs), sample_rate_hz=sample_rate_hz)
    )
    fs = rate_hz(dt) if dt else None
    if shaper is not None and (rise, flat, tau) != (32, 12, 0):
        raise ValueError("请使用 shaper 对象或传统梯形参数，勿同时覆盖")
    method = (
        Shaper.parse(shaper, dt_s=dt)
        if shaper is not None
        else Shaper(kind="trapezoid", rise=rise, flat=flat, pz=tau or None)
    )
    distance = (
        pileup_distance
        if pileup_distance is not None
        else method.rise + method.flat
        if method.kind == "trapezoid"
        else 16
    )
    if type(distance) is not int or distance < 1:
        raise ValueError("invalid pileup distance")
    clock = "archive" if recorded_period(meta) else "provided" if dt else "unknown"
    s["shaping"] = dict(
        method=method.label,
        samples=method.spec(),
        dt_s=dt,
        sample_rate_hz=fs,
        clock_source=clock,
        pileup_distance=distance,
        stored_trace="pc_" + method.kind if save_traces else None,
    )
    if shaper is not None:
        for key in ("rise", "flat", "tau"):
            params.pop(key)
    out = unique(base, "analysis")
    acc = {}
    t0 = time.monotonic()
    total = 0
    adc_sum = shaped_sum = None
    psds = {}
    energy = []
    dest = out / "analysis.h5"
    with h5py.File(dest, "x") as h:
        g = h.create_group("analysis")
        g.attrs["provenance"] = asjson(s)
        for group, x in selections(path, channel, trace, start, limit, flags_zero, board, probe):
            v, y = features(x, pre=pre, sign=sign, shaper=method, pileup_distance=distance)
            if not total:
                first = x[0].copy()
                first_shape = y[0].copy()
                adc_sum = np.zeros(x.shape[1])
                shaped_sum = adc_sum.copy()
                if save_traces:
                    ds = g.create_dataset(
                        "pc_" + method.kind,
                        dtype="<f8",
                        shape=(0, x.shape[1]),
                        maxshape=(None, x.shape[1]),
                        compression="lzf",
                        fletcher32=True,
                    )
            if save_traces:
                ds.resize((total + len(group), x.shape[1]))
                ds[total:] = y
            v["event_id"] = np.array([r["event_id"] for r in group])
            for k, val in v.items():
                acc.setdefault(k, []).append(val)
            energy.extend(r["energy"] for r in group if "energy" in r)
            adc_sum += x.sum(0)
            shaped_sum += y.sum(0)
            ns, curves = noise(x, pre, fs, electrons_per_code)
            for k in ("psd", "fft_amplitude"):
                psds[k] = psds.get(k, 0) + curves[k] * len(x)
            total += len(x)
        unchanged(path, s)
        z = {k: np.concatenate(v) for k, v in acc.items()}
        for k, v in psds.items():
            curves[k] = v / total
        b = z["baseline"]
        r = z["noise"]
        f = curves["psd_frequency"]
        p = curves["psd"]
        ns.update(
            mean=b.mean(),
            rms_median=np.median(r),
            drift_std=b.std(),
            drift_end_minus_start=b[-1] - b[0],
            dominant=f[1 + p[1:].argmax()],
            low_power=p[f <= 0.1 * f[-1]].sum() * f[1],
            high_power=p[f > 0.1 * f[-1]].sum() * f[1],
        )
        if electrons_per_code:
            ns["enc_e_rms"] = np.median(r) * electrons_per_code
        summary, spectrum = fitted(z["height"], bins, roi, peaks, background)
        s.update(
            rows=total,
            pc=summary,
            noise=ns,
            pileup_candidates=int(z["pileup"].sum()),
            edge_candidates=int(z["edge"].sum()),
            median_tail=np.median(z["tail_residual"]),
            seconds=time.monotonic() - t0,
        )
        if z["integral"].std() and z["height"].std():
            s["height_integral_corr"] = np.corrcoef(z["integral"], z["height"])[0, 1]
        for k, val in {
            **z,
            **curves,
            "mean_input": adc_sum / total,
            "mean_pc": shaped_sum / total,
        }.items():
            g.create_dataset(k, data=val, compression="lzf", fletcher32=True)
        sp = g.create_group("spectra")
        for k, val in spectrum.items():
            sp[k] = val
        if energy:
            s["recorded_energy"], rec = fitted(energy, bins, None, 1, True)
            for k, val in rec.items():
                sp["recorded_" + k] = val
        g.attrs["summary"] = asjson(s)
    ix = np.arange(len(first))
    line = [("PC", spectrum["centers"], spectrum["counts"])]
    if "fit_x" in spectrum:
        line.append(("fit", spectrum["fit_x"], spectrum["fit_y"]))
    panels = [
        (f"CH {channel} / {trace} · sample index", [("input", ix, first), ("mean", ix, adc_sum / total)]),
        (method.label + " · sample index", [("PC", ix, first_shape), ("mean", ix, shaped_sum / total)]),
        ("PC height · counts", line),
        ("Baseline vs event ID", [("mean", z["event_id"], b)]),
        ("Baseline PSD · " + ns["unit"], [("PSD", f, p)]),
    ]
    if energy:
        panels.append(("Recorded energy · original units", [("recorded", rec["centers"], rec["counts"])]))
    elif "residual" in spectrum:
        panels.append(("Fit residual", [("counts", spectrum["fit_x"], spectrum["residual"])]))
    return dict(
        report=report(out, s, panels),
        data=str(dest),
        rows=total,
        pc=summary,
        shaping=s["shaping"],
        noise=ns,
        pileup_candidates=s["pileup_candidates"],
    )


def batch(paths, **params):
    if not paths:
        raise ValueError("no runs")
    from labflow.workspace import output

    params["base"] = Path(output(params.get("base", "results"))).expanduser().resolve()
    results = []
    for path in paths:
        try:
            results.append(dict(source=str(path), **analyze(path, **params)))
        except Exception as exc:
            results.append(dict(source=str(path), error=str(exc)))
    folder = unique(params.get("base", "results"), "comparison")
    (folder / "comparison.json").write_text(asjson(results))
    return dict(
        results=results, index=str(folder / "comparison.json"), report=comparison(folder, results)
    )


def synchronous(path, channels, limit=128):
    if len(set(channels)) < 2 or len(set(channels)) != len(channels) or not 2 <= limit <= 4096:
        raise ValueError("select distinct channels and 2–4096 records")
    data = {c: [] for c in channels}
    last = None
    pending = {}
    with h5py.File(path, "r") as f:
        if not {"packet_event", "packet"} <= set(f["events"]) or "raw_adc" not in f["waveforms"]:
            raise ValueError("requires synchronized multichannel recording with packet/event identity")
        for i in range(0, int(f.attrs["committed"]), 64):
            for r in rows(f, i, i + 64):
                key = (r["packet"], r["packet_event"])
                if key != last:
                    pending = {}
                    last = key
                c = r["channel_id"]
                if c in data:
                    pending[c] = r["raw_adc"]
                if len(pending) == len(data):
                    for ch in channels:
                        data[ch].append(pending[ch])
                    pending = {}
                    if len(data[c]) >= limit:
                        return data
    if len(data[channels[0]]) < 2:
        raise ValueError("insufficient complete events")
    return data


def crosstalk(path, channels, base="results", pre=128, lag=5, limit=128):
    from ..crosstalk import analyze as compare

    meta = provenance(path, dict(channels=channels, pre=pre, lag=lag, limit=limit))
    summary, arr = compare(synchronous(path, channels, limit), pre, lag)
    unchanged(path, meta)
    out = unique(base, "crosstalk")
    with h5py.File(out / "crosstalk.h5", "x") as f:
        for k, v in arr.items():
            f[k] = v
        f.attrs["provenance"] = asjson(meta)
    panels = [
        ("Peak ratios · source rows", arr["matrix"]),
        ("Baseline correlation", arr["noise_correlation"]),
    ]
    for k in list(arr)[2:8]:
        panels.append((k, [(k, np.arange(len(arr[k])), arr[k])]))
    return dict(report=report(out, {**meta, **summary}, panels), pairs=len(summary["pairs"]))
