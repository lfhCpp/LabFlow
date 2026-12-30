"""Exploratory pulse timing and aligned profiles on measured records only."""

import csv
import hashlib
import json
from html import escape
from pathlib import Path

import h5py
import numpy as np
from caen_autodaq.storage import now, rows, unique
from scipy.stats import spearmanr

from .audit import audit
from .inputs import digest
from .publication import STYLE, fmt, table
from .study import Journal, write_json
from .waveform import Shaper, leading_edge, shape


def _summary(a):
    if not len(a):
        return None
    return dict(zip(["p10", "median", "p90"], np.percentile(a, [10, 50, 90]).tolist(), strict=True))


def review(study, *, base="results", cancel=None, notify=None):
    """Measure the accepted validation traces without feeding anything back into selection."""
    parent = Path(study).expanduser().resolve()
    proof = audit(parent)
    if proof["status"] != "completed":
        raise ValueError("review requires a completed paired comparison")
    s = json.loads((parent / "summary.json").read_text())
    p = s["plan"]
    src = s["validation_source"]
    dt = src["metadata"].get("dt_s") or p["dt_s"]
    folder = unique(base, "pulse_review")
    log = Journal(folder, cancel, notify)
    log.post("opening", "核对原实验和验证档案")
    try:
        with h5py.File(parent / "events.h5", "r") as f:
            g = f["validation"]
            good = g["reason"][:] == b"accepted"
            ids = g["event_id"][:][good]
            core = {k: g[k][:][good] for k in ("baseline", "peak", "record_sha256", "rms")}
            heights = g["height"][:][good] * np.array([r["gain"] for r in s["paired"]])
        rise = np.full((len(ids), 4), np.nan)
        roi = p["roi"]
        zone = (heights >= roi[0]) & (heights <= roi[1])
        ref = zone[:, 0]
        width = s["validation"]["identity"][2]
        axis = np.arange(-min(64, width // 8), min(512, width // 2) + 1)
        sums = np.zeros(len(axis))
        squares = np.zeros(len(axis))
        aligned = np.zeros(len(ids), dtype=bool)
        # Scan the actual interval in small batches, allowing interleaved channels.
        i = 0
        with h5py.File(src["path"], "r") as f:
            first = s["validation_start"]
            end = first + s["validation"]["scanned"]
            for j in range(first, end, 64):
                log.check()
                if (j - first) % 1024 == 0:
                    log.post("timing", "插值前沿与对齐波形", i, len(ids))
                for row in rows(f, j, min(j + 64, end), {"event_id", p["trace"]}):
                    if i == len(ids) or row["event_id"] != ids[i]:
                        continue
                    x = np.asarray(row[p["trace"]], dtype="<f8")
                    if hashlib.sha256(x.tobytes()).hexdigest().encode() != core["record_sha256"][i]:
                        raise ValueError("validation record changed")
                    z = (x - core["baseline"][i]) * p["sign"]
                    timing = leading_edge(z, p["pre"])
                    if timing:
                        rise[i] = [timing[k] for k in ("t10", "t50", "t90", "rise")]
                        t = axis + timing["t50"]
                        if ref[i] and t[0] >= 0 and t[-1] <= len(x) - 1:
                            v = np.interp(t, np.arange(len(x)), z) / core["peak"][i]
                            sums += v
                            squares += v * v
                            aligned[i] = True
                    i += 1
        if i != len(ids) or digest(src["path"]) != src["sha256"]:
            raise ValueError("source changed or rows missing")
        if digest(parent / "manifest.json") != proof["manifest_sha256"]:
            raise ValueError("study changed")
        log.check()
        timed = np.isfinite(rise[:, 3])
        selected = timed & ref
        x = rise[selected, 3]
        delta = (heights[:, 1] - heights[:, 0])[selected]
        rho = None
        if len(x) >= 3 and np.ptp(x) > 0 and np.ptp(delta) > 0:
            rho = float(spearmanr(x, delta).statistic)
        n = int(aligned.sum())
        m = dict(
            parent_manifest_sha256=proof["manifest_sha256"],
            source_sha256=src["sha256"],
            created=now(),
            channel=p["channel"],
            trace=p["trace"],
            unit=p["unit"],
            dt_s=dt,
            roi=roi,
            methods=[r["method"] for r in s["paired"]],
            valid=len(ids),
            timed=int(timed.sum()),
            missing=int((~timed).sum()),
            roi_reference=int(ref.sum()),
            roi_candidate=int(zone[:, 1].sum()),
            roi_both=int(zone.all(axis=1).sum()),
            roi_timed=len(x),
            aligned=n,
            rise_samples=_summary(x),
            rise_s=_summary(x * dt) if dt else None,
            delta_height=_summary(delta),
            rho_rise_delta=rho,
        )
        with h5py.File(folder / "pulses.h5", "x") as f:
            for k, v in dict(
                event_id=ids,
                t10=rise[:, 0],
                t50=rise[:, 1],
                t90=rise[:, 2],
                rise=rise[:, 3],
                shaped_on_reference_scale=heights,
                in_roi=zone,
                aligned=aligned,
                **core,
            ).items():
                f.create_dataset(k, data=v, compression="lzf", fletcher32=True)
            if n:
                f["profile/sample"] = axis
                f["profile/mean"] = sums / n
                f["profile/std"] = np.sqrt(np.maximum(squares / n - (sums / n) ** 2, 0))
        m["discrepancies"] = _examples(folder, src, p, s["paired"], ids, core, heights, ref, rise)
        log.check()
        write_json(folder / "summary.json", m)
        _report(folder, m)
        log.post("completed", "波形复核结束", len(ids), len(ids))
        write_json(folder / "manifest.json", {f.name: digest(f) for f in sorted(folder.iterdir())})
        return dict(folder=str(folder), report=str(folder / "report.html"), **m)
    except BaseException as exc:
        log.post("interrupted", str(exc) or type(exc).__name__)
        raise


def _examples(folder, src, p, methods, ids, core, heights, ref, rise):
    """Rank large absolute differences in the reference window. Never alter acceptance."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    delta = heights[:, 1] - heights[:, 0]
    center = float(np.median(delta[ref]))
    dev = np.abs(delta - center)
    mad = float(np.median(dev[ref]))
    scale = 1.4826 * mad
    selected = np.flatnonzero(ref & (dev > 6 * scale)) if scale > 0 else np.array([], dtype=int)
    selected = selected[np.argsort(-dev[selected], kind="stable")]
    with (folder / "discrepancies.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "archive_row",
                "reference",
                "candidate",
                "difference",
                "robust_distance",
                "rise_samples",
                "record_sha256",
            ]
        )
        for j in selected:
            writer.writerow(
                [
                    ids[j],
                    *heights[j],
                    delta[j],
                    dev[j] / scale,
                    rise[j, 3] if np.isfinite(rise[j, 3]) else "",
                    core["record_sha256"][j].decode(),
                ]
            )
    summary = dict(
        median=center,
        mad=mad,
        count=len(selected),
        criteria="6 x 1.4826 x MAD" if scale else "zero MAD",
        shown_rows=ids[selected[:4]].tolist(),
    )
    if not len(selected):
        return summary
    fig = Figure(figsize=(12, 2.75 * min(len(selected), 4)), layout="constrained")
    FigureCanvasAgg(fig)
    axes = fig.subplots(min(len(selected), 4), 1, squeeze=False)[:, 0]
    with h5py.File(src["path"], "r") as f:
        for ax, j in zip(axes, selected[:4], strict=True):
            row = int(ids[j])
            arr = rows(f, row, row + 1, {p["trace"]})[0][p["trace"]]
            x = np.asarray(arr, dtype="<f8")
            if hashlib.sha256(x.tobytes()).hexdigest().encode() != core["record_sha256"][j]:
                raise ValueError("discrepant waveform changed")
            z = (x - core["baseline"][j]) * p["sign"]
            ax.plot(z, lw=1, color="#93a1ac", label="Baseline subtracted")
            peaks = [int(z.argmax())]
            for i, (record, color) in enumerate(zip(methods, ["#12647c", "#bc5928"], strict=True)):
                y = shape(z, Shaper.parse(record["spec"])) * record["gain"]
                k = int(np.argmax(y[p["pre"] :])) + p["pre"]
                if not np.isclose(y[k], heights[j, i], rtol=1e-8, atol=1e-10):
                    raise ValueError("peak replay mismatch")
                peaks.append(k)
                ax.plot(y, lw=1.4, color=color, label=record["method"])
                ax.plot(k, y[k], "o", color=color, ms=5)
            ax.set_xlim(max(0, min(peaks) - 128), min(len(x), max(peaks) + 300))
            ax.set_title(
                f"Archive row {row}     /     height difference {delta[j]:+.2f}     /     peak locations {peaks[1]} and {peaks[2]}",
                loc="left",
                color="#123a50",
                fontsize=11,
            )
            ax.spines[["top", "right"]].set_visible(False)
            ax.legend(loc="upper right", fontsize=8, frameon=False)
            ax.set_ylabel("Amplitude")
    axes[-1].set_xlabel("Sample")
    fig.savefig(folder / "discrepancies.png", dpi=135)
    return summary


def _report(folder, m):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(12, 7.2), layout="constrained")
    FigureCanvasAgg(fig)
    (a, b), (c, d) = fig.subplots(2, 2)
    blue = "#12647c"
    for ax, title in zip(
        (a, b, c, d),
        (
            "01   Aligned input · reference ROI",
            "02   Rise time · reference ROI",
            "03   Paired heights · all accepted",
            "04   Height difference · reference ROI",
        ),
        strict=True,
    ):
        ax.set_title(title, loc="left", weight="bold", pad=10, color="#103747")
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.18)
        ax.set_axisbelow(True)
    with h5py.File(folder / "pulses.h5", "r") as f:
        if m["aligned"]:
            t, mean, std = [f["profile/" + k][:] for k in ("sample", "mean", "std")]
            a.plot(t, mean, color=blue)
            a.fill_between(t, mean - std, mean + std, color=blue, alpha=0.18, label="Mean ± 1 SD")
            a.axvline(0, color="#ae4a21", lw=1, ls="--")
            a.legend(frameon=False)
        a.set(xlabel="Samples relative to 50% crossing", ylabel="Normalized amplitude")
        ref = f["in_roi"][:, 0]
        rise = f["rise"][:]
        sel = ref & np.isfinite(rise)
        h = f["shaped_on_reference_scale"][:]
        if sel.any():
            b.hist(rise[sel], bins=50, color=blue)
            d.scatter(rise[sel], (h[:, 1] - h[:, 0])[sel], s=5, alpha=0.28, color=blue)
        b.set(xlabel="10–90% rise (samples)", ylabel="Records")
        c.hexbin(h[:, 0], h[:, 1], gridsize=80, mincnt=1, bins="log", cmap="viridis")
        c.plot([h.min(), h.max()], [h.min(), h.max()], color="#ae4a21", lw=1, ls="--")
        c.set(xlabel="Reference", ylabel="Candidate on reference scale")
        d.axhline(0, lw=1, color="#ae4a21")
        d.set(xlabel="10–90% rise (samples)", ylabel="Candidate − reference")
    fig.savefig(folder / "profiles.png", dpi=140)
    metrics = table(
        ["验证有效数", "可测前沿", "参考峰区", "候选峰区", "共同峰区", "参考区可测", "对齐数"],
        [
            [
                m[k]
                for k in (
                    "valid",
                    "timed",
                    "roi_reference",
                    "roi_candidate",
                    "roi_both",
                    "roi_timed",
                    "aligned",
                )
            ]
        ],
    )
    count = m["discrepancies"]["count"]
    cases = (
        f"<h2>峰高差异复核 · {count} 条</h2><p>参考峰区内，按两种峰高之差距中位数超过 6 × 1.4826 × MAD 标出。MAD 为零时不判定。下图最多展示偏离最大的 4 条，圆点标出两种成形峰位。标记仅为人工复核线索，未剔除任何记录。<a href='discrepancies.csv'>下载行号与逐条数值</a></p>"
        + ("<img src='discrepancies.png' alt='峰高差异较大的原始和成形记录'>" if count else "")
    )
    text = (
        "<!doctype html><html lang=zh-CN><meta charset=utf-8><title>LabFlow · 波形复核</title>"
        + STYLE
        + "<main><header>LABFLOW　/　PULSE REVIEW<h1>前沿时间与成形幅度关联</h1>"
        + escape("　与　".join(m["methods"]))
        + "</header><section>"
        + f"<p>CH {m['channel']} · {escape(m['trace'])} · 幅度按参考方法统一。参考峰区 {escape(str(m['roi']))}。</p>"
        + metrics
        + "<p>参考峰区内可测的 10% 到 90% 上升时间中位数为 "
        + fmt((m["rise_samples"] or {}).get("median"))
        + " 个采样点。与两种成形峰高差的 Spearman 相关系数为 "
        + fmt(m["rho_rise_delta"])
        + "。缺少采样周期时仅报告采样点。</p>"
        + "<img src='profiles.png' alt='对齐波形、上升时间和成形峰高关联'>"
        + "<p>各比例取主峰前最后一次上穿，使用线性插值。峰在边界或缺少交点时保留原行，时间记为空。按原波形峰高归一，在 50% 处对齐。仅采用完整窗口，阴影表示逐点总体标准差。</p>"
        + "<p>本页为探索性复核。仅按参考峰区选取可能影响相关性，相关系数无法单独证明弹道亏损或极零失配。前沿结果未参与训练筛选、调参或有效数计算。</p>"
        + cases
        + "<p><a href='pulses.h5'>逐事件时间与波形统计</a> · <a href='summary.json'>摘要</a> · <a href='manifest.json'>文件清单</a></p>"
        + "<code>"
        + m["parent_manifest_sha256"]
        + "</code></section></main></html>"
    )
    (folder / "report.html").write_text(text, encoding="utf8")
