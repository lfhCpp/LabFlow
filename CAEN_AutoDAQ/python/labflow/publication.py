"""Portable, offline research record. Everything plotted comes from the study archive."""

import csv
from html import escape
from pathlib import Path

import h5py
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from .waveform import Shaper, shape


def fmt(value, d=3):
    return "—" if value is None else f"{value:.{d}f}"


def table(names, rows):
    return (
        "<div class='scroll'><table><thead><tr>"
        + "".join(f"<th>{escape(n)}</th>" for n in names)
        + "</tr></thead><tbody>"
        + "".join("<tr>" + "".join(f"<td>{escape(str(x))}</td>" for x in row) + "</tr>" for row in rows)
        + "</tbody></table></div>"
    )


def metrics(records):
    for r in records:
        f = r["fit"]
        p = (f["peaks"] or [{}])[0]
        yield [
            r["method"],
            fmt(r["gain"], 5),
            f["entries"],
            fmt(p.get("centroid"), 2),
            fmt(p.get("fwhm"), 2),
            fmt(p.get("resolution_pct")),
            fmt(p.get("resolution_se_pct")),
            fmt(r["noise"]),
            fmt(f.get("reduced_deviance"), 2),
            "通过" if f["accepted"] else ", ".join(f["reasons"]),
            ", ".join(f.get("warnings", [])) or "—",
        ]


def plot(out, s):
    p = s["plan"]
    fig = Figure(figsize=(13.5, 7.2), layout="constrained", facecolor="white")
    FigureCanvasAgg(fig)
    ax = fig.subplots(2, 2)
    blue = "#166381"
    green = "#087f67"
    orange = "#c3612e"
    for a in ax.flat:
        a.spines[["top", "right"]].set_visible(False)
        a.grid(axis="y", color="#dce5e9", lw=0.65)
        a.set_axisbelow(True)
        a.tick_params(colors="#415864", labelsize=9)

    def title(a, text):
        a.set_title(text, loc="left", pad=10, size=12, color="#153646", fontweight="bold")

    with h5py.File(out / "events.h5") as f:
        a = ax[0, 0]
        title(a, "01   Input record and shaping response")
        v = f["training/example"][:]
        z = (v - v[: p["pre"]].mean()) * p["sign"]
        sample = np.arange(len(z))
        a.plot(sample, z, color="#93a1ac", lw=1, label="Baseline subtracted")
        traces = s.get("paired", s.get("candidates", [])[:1])
        for r, c in zip(traces, [blue, orange], strict=False):
            a.plot(
                sample, shape(z, Shaper.parse(r["spec"])) * r["gain"], color=c, lw=1.45, label=r["method"]
            )
        peak = np.argmax(z[p["pre"] :]) + p["pre"]
        a.set_xlim(max(0, peak - max(100, len(z) // 20)), min(len(z), peak + max(160, len(z) // 6)))
        a.set_xlabel("Sample")
        a.set_ylabel("Reference scale")
        a.legend(fontsize=8, frameon=False)
        a = ax[0, 1]
        title(a, "02   Pretrigger noise by source row")
        for key, c in [("training", blue), ("validation", green)]:
            if key not in f:
                continue
            x = f[key + "/event_id"][:]
            y = f[key + "/rms"][:]
            a.scatter(x, y, s=1.4, color=c, alpha=0.30, rasterized=True)
            parts = np.array_split(np.arange(len(x)), min(54, len(x)))
            a.plot(
                [x[k[0]] for k in parts],
                [np.median(y[k]) for k in parts],
                color=c,
                lw=1.8,
                label=key + " median",
            )
        a.set_ylabel("RMS (" + p["unit"] + ")")
        a.set_xlabel("Archive row")
        a.legend(fontsize=8, frameon=False)
        a = ax[1, 0]
        b = ax[1, 1]
        if "validation_fit" in f:
            title(a, "03   Validation spectrum on paired records")
            title(b, "04   Poisson deviance residuals")
            for i, (r, c) in enumerate(zip(s["paired"], [blue, orange], strict=True)):
                g = f["validation_fit"][str(i)]
                a.stairs(g["counts"][:], g["edges"][:], color=c, lw=1.25, alpha=0.78, label=r["method"])
                if "fit_y" in g:
                    a.plot(g["fit_x"][:], g["fit_y"][:], color=c, lw=1.8)
                    b.plot(
                        g["fit_x"][:],
                        g["deviance_residual"][:],
                        color=c,
                        lw=0.95,
                        marker="o",
                        ms=2.6,
                        label=r["method"],
                    )
            a.legend(fontsize=8, frameon=False)
            a.set_ylabel("Counts per bin")
            b.set_ylabel("Signed residual")
            for chart in [a, b]:
                chart.set_xlabel("Height on reference scale")
            b.axhline(0, color="#314a58", lw=1)
        else:
            title(a, "03   Baseline crossings")
            title(b, "04   Pulse retention")
            for chart, k in [(a, "crossing_fraction"), (b, "pulse_retention")]:
                chart.plot(
                    [r["sigma"] for r in s["thresholds"]],
                    [100 * r[k] for r in s["thresholds"]],
                    color=blue,
                    marker="o",
                )
                chart.set_xlabel("RMS multiplier")
                chart.set_ylabel("Percent")
    fig.savefig(out / "diagnostics.png", dpi=145)


def publish(out, s):
    plot(out, s)
    p = s["plan"]
    src = s["source"]
    train = s["training"]
    v = s.get("validation", {})
    comp = s.get("comparison", {})
    point = s.get("operating_point") or {}
    fields = [
        "方法 · 未注明单位时为采样点",
        "倍率",
        "峰区数",
        "峰位",
        "FWHM",
        "R (%)",
        "标准误 (百分点)",
        "成形 RMS",
        "偏差 / 自由度",
        "质量门",
        "警告",
    ]
    split = {
        "same_file_later_rows": "同文件后段留出",
        "same_origin_later_rows": "同源分段留出",
        "separate_files": "不同文件验证，独立性需核对",
    }[s["split"]]
    h = [
        "<!doctype html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>LabFlow · 实验记录</title>",
        STYLE,
        "<main><header><div>LABFLOW &nbsp; / &nbsp; RESEARCH RECORD &nbsp; • &nbsp; "
        + escape(s["created"])
        + "</div><h1>"
        + escape(p["name"])
        + "</h1><p>"
        + escape(split)
        + f"　CH {p['channel']}　{escape(p['trace'])}　"
        + escape(s["status"])
        + "</p></header>",
        "<section><h2>" + escape(s["decision"]) + "</h2>",
    ]
    if "timing" in s:
        timing = s["timing"]
        source = src["metadata"]
        origin = (
            "输入归档" if source.get("dt_s") or source.get("sample_rate_hz") else "实验协议，未从仪器读回"
        )
        h.append(
            f"<p>有效采样率 {timing['sample_rate_hz'] / 1e6:.9g} MS/s　·　间隔 {timing['dt_s'] * 1e9:.9g} ns　·　来源为{origin}。</p>"
        )
        h.append(
            "<p>成形时间 τ 表示每级 RC 的时间常数。CR 可单独设定，PZ 关闭时不作极零补偿。保留等效采样点的小数部分。</p>"
        )
        labels = []
        for setting in timing["filters_us"]:
            if setting is None:
                continue
            method = Shaper.parse(setting, dt_s=timing["dt_s"])
            labels.append(
                [
                    method.label,
                    f"{method.cr:.9g}",
                    f"{method.rc:.9g}",
                    f"{method.pz:.9g}" if method.pz else "关闭",
                ]
            )
        h.append(table(["物理参数", "CR 等效点数", "每级 RC 等效点数", "PZ 等效点数"], labels))
    if "replication" in s:
        parent = s["replication"]
        h.append(
            "<p><strong>冻结参数复验</strong>　原验证区间的分辨率差为 "
            + fmt(parent["previous_delta_pp"])
            + " 个百分点。复验沿用原训练记录，要求阈值、成形器和增益完全一致。两次验证未合并统计。原研究清单 SHA-256 为 <code>"
            + escape(parent["parent_manifest_sha256"])
            + "</code></p>"
        )
    if "chosen" in s:
        h.append(
            "<p>训练阶段选定 "
            + escape(s["chosen"])
            + "。验证阶段保留原参考设置，对同一批记录成对比较。</p>"
        )
    if "ci95_pp" in comp:
        lo, hi = comp["ci95_pp"]
        h.append(
            f"<p>候选减参考的分辨率差为 <strong>{comp['delta_pp']:+.3f} 个百分点</strong>。按记录顺序分 {comp['blocks']} 块，逐块删去估算的近似 95% 区间为 [{lo:+.3f}, {hi:+.3f}] 个百分点。负值表示候选峰更窄。区间未覆盖增益标定与参数选择的不确定度。</p>"
        )
    h.append(
        f"<div class=stats><div>验证有效数 / 目标<b>{v.get('valid', 0):,} / {p['target']:,}</b></div><div>训练有效数<b>{train['valid']:,}</b></div><div>基线 RMS 中位数<b>{fmt(point.get('rms'))}</b></div><div>软件阈值<b>{fmt(point.get('threshold'))}</b></div></div>"
    )
    if "paired" in s:
        h.append(table(fields, metrics(s["paired"])))
    h.append(
        "<img src='diagnostics.png' alt='波形、基线与拟合诊断'><p>图中的幅度按训练集参考尺度显示。输入单位为 "
        + escape(p["unit"])
        + "。未注明单位的窗口和时间参数以采样点计。R 为 FWHM / 峰位 × 100%。没有能量标定时不换算物理能量。</p></section>"
    )
    h.append(
        "<section><h2>事件去向</h2><p>按下列顺序互斥计数。波形筛选与峰区统计分开，过阈不代表硬件触发效率。堆积标记是启发式筛选。</p>"
    )
    groups = [train] + ([v] if v else [])
    counts = [
        ["检查的源行", *[g["scanned"] for g in groups]],
        ["其他通道 / 探针或缺迹", *[sum(g["skipped"].values()) for g in groups]],
    ]
    for key, label in zip(
        [
            "flag",
            "rail",
            "edge",
            "noise",
            "baseline_crossing",
            "below_threshold",
            "pileup",
            "not_selected",
            "accepted",
        ],
        [
            "状态标志",
            "到达设定幅度边界",
            "峰在端点",
            "噪声异常",
            "基线提前过阈",
            "脉冲不足",
            "堆积候选",
            "未判定",
            "有效",
        ],
        strict=True,
    ):
        counts.append([label, *[g["reasons"].get(key, 0) for g in groups]])
    h.append(table(["记录分类", "训练"] + (["验证"] if v else []), counts))
    h.append(
        "<h2>软件阈值选择</h2><p>采用满足两个条件的最小倍数。等长预触发片段内过阈比例不超过 "
        + fmt(p["baseline_crossing_cap"] * 100, 2)
        + "%，已记录波形中幅度达标的比例不低于 "
        + fmt(p["min_pulse_retention"] * 100, 2)
        + "%。未修改硬件触发设置。</p>"
    )
    h.append(
        table(
            ["RMS 倍数", "阈值", "基线过阈 (%)", "幅度达标 (%)", "通过"],
            [
                [
                    r["sigma"],
                    fmt(r["threshold"]),
                    fmt(100 * r["crossing_fraction"]),
                    fmt(100 * r["pulse_retention"]),
                    "是" if r["accepted"] else "否",
                ]
                for r in s["thresholds"]
            ],
        )
    )
    h.append("</section><section><h2>训练参数与诊断</h2>")
    if "candidates" in s:
        h.append(
            "<p>利用训练记录中参考峰区的幅度比中位数统一尺度，冻结后在验证集沿用。各方法采用相同分箱边界。峰区 "
            + escape(str(p["roi"]))
            + f"，共 {p['bins']} 箱。候选只按训练分辨率排序，最终解释以验证集为准。</p>"
        )
        h.append(table(fields, metrics(s["candidates"])))
        with (out / "fits.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            w = csv.writer(stream)
            w.writerow(["阶段", *fields])
            for stage in ["candidates", "paired"]:
                for row in metrics(s.get(stage, [])):
                    w.writerow([stage, *row])
    h.append("</section><section><h2>来源与复核</h2>")
    for label, info in [("训练", src), ("验证", s["validation_source"])]:
        h.append(
            "<p>"
            + label
            + " · "
            + escape(Path(info["path"]).name)
            + " · "
            + escape(info["metadata"].get("trace_identity", "未提供探针来源"))
            + "<br><code>"
            + info["sha256"]
            + "</code></p>"
        )
    h.append(
        "<p>算法依据 Lu et al., JINST 21 P01018 (2026)，第 3.7 节式 (3.4)–(3.5)。时间常数为本次协议选择。硬件探针身份、采样率及物理标定须由原始配置确认。</p>"
    )
    h.append(
        " · ".join(
            f"<a href='{k}'>{label}</a>"
            for k, label in [
                ("protocol.json", "实验协议"),
                ("frozen.json", "锁定参数"),
                ("events.h5", "逐条记录"),
                ("summary.json", "指标与环境"),
                ("fits.csv", "峰拟合表"),
                ("operations.jsonl", "日志"),
                ("manifest.json", "完整性清单"),
            ]
            if (out / k).is_file() or k in ("operations.jsonl", "manifest.json")
        )
    )
    (out / "report.html").write_text("".join(h) + "</section></main></html>", encoding="utf8")


STYLE = """<style>
*{box-sizing:border-box}body{margin:0;color:#183642;background:#eef3f4;font:15px/1.7 system-ui,sans-serif}
main{max-width:1160px;margin:auto;background:white}header,section{padding:25px 4%}header{background:#103747;color:white}header div{color:#80dcca;font-size:12px;letter-spacing:1px}
section+section{border-top:1px solid #dbe3e6}h1,h2{margin:6px 0}h2{font-size:21px}p{margin:10px 0}img{width:100%;margin-top:18px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));margin:22px 0;gap:10px}
.stats div{background:#eef6f5;padding:14px;color:#30605b}.stats b{display:block;font-size:23px;color:#0d4853}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}th,td{padding:8px 6px;border-bottom:1px solid #d9e4e8;text-align:right;white-space:nowrap}
th{background:#edf3f6}td:first-child,th:first-child{text-align:left}code{word-break:break-all}a{color:#00665c}
@media print{main{max-width:none}section{padding:10px}header{color:#183642}table{font-size:9px}tr,img{break-inside:avoid}}
</style>"""
