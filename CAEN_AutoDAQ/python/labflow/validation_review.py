"""Count validation losses and inspect stability without revising the frozen selection."""

from collections import Counter
from html import escape
from pathlib import Path

import h5py
import numpy as np

from .inputs import digest
from .sampling import paired_samples
from .topology import read_json
from .workspace import save

LABEL = dict(
    flag="记录标志",
    rail="量程边界",
    noise="噪声",
    edge="波形边缘",
    baseline_crossing="基线越阈",
    below_threshold="低于阈值",
    pileup="堆积候选",
    other_channel="其他通道",
    other_board_probe="其他板或探针",
    missing_trace="缺少波形",
)


def _median(v):
    return float(np.median(v)) if len(v) else None


def counts(codes):
    keys, numbers = np.unique(codes, return_counts=True)
    return {str(key): int(n) for key, n in zip(keys, numbers, strict=True)}


def diagnose(folder, manifest, blocks=8, target=None):
    if type(blocks) is not int or not 2 <= blocks <= 32:
        raise ValueError("分段数须在 2–32 之间")
    folder = Path(folder)
    if digest(folder / "manifest.json") != manifest:
        raise ValueError("来源清单变化")
    files = read_json(folder / "manifest.json")
    s = read_json(folder / "summary.json")
    if not s.get("validation"):
        raise ValueError("尚无验证记录")
    plan = s["plan"]
    if target is None:
        target = plan["target"]
    if type(target) is not int or target < 1 or target > 10**9:
        raise ValueError("请输入正整数目标，最多十亿条")
    stats = s["validation"]
    start = s["validation_start"]
    scanned = stats["scanned"]
    n = stats["matched"]
    valid = stats["valid"]
    if scanned < 1 or n + sum(stats["skipped"].values()) != scanned:
        raise ValueError("扫描行数与跳过记录不一致")
    stop = start + scanned
    parts = []
    rows_to_check = {}
    with h5py.File(folder / "events.h5", "r") as f:
        g = f["validation"]
        sampling = paired_samples([g["example"][:]])
        ids = g["event_id"][:]
        codes = g["reason"][:].astype(str)
        if (
            len(ids) != n
            or len(codes) != n
            or counts(codes) != stats["reasons"]
            or int((codes == "accepted").sum()) != valid
        ):
            raise ValueError("有效计数与账本不符")
        if n and (ids[0] < start or ids[-1] >= stop or not np.all(ids[1:] > ids[:-1])):
            raise ValueError("事件超出扫描区间")
        baseline = g["baseline"][:]
        rms = g["rms"][:]
        for reason in stats["reasons"]:
            which = ids[codes == reason]
            if len(which):
                rows_to_check[reason] = [
                    int(which[j]) for j in sorted({0, len(which) // 2, len(which) - 1})
                ]
        edges = [start + (scanned * i) // min(blocks, scanned) for i in range(min(blocks, scanned) + 1)]
        offsets = np.searchsorted(ids, np.asarray(edges, dtype=ids.dtype))
        for i, (a, b) in enumerate(zip(edges[:-1], edges[1:], strict=True)):
            left, right = map(int, offsets[i : i + 2])
            group = slice(left, right)
            tally = counts(codes[group])
            good = tally.pop("accepted", 0)
            parts.append(
                dict(
                    first_row=a,
                    stop_row=b,
                    scanned=b - a,
                    matched=right - left,
                    skipped=b - a - right + left,
                    valid=good,
                    yield_pct=100 * good / (b - a),
                    losses=tally,
                    baseline_median=_median(baseline[group]),
                    rms_median=_median(rms[group]),
                )
            )
    for name in ("summary.json", "events.h5"):
        if digest(folder / name) != files[name]:
            raise ValueError("账本或摘要已变化")
    if digest(folder / "manifest.json") != manifest:
        raise ValueError("来源清单变化")
    if sum(p["valid"] for p in parts) != valid or sum(p["matched"] for p in parts) != n:
        raise ValueError("分段记录不一致")
    losses = Counter({key: v for key, v in stats["reasons"].items() if key != "accepted"})
    losses.update({key: v for key, v in stats["skipped"].items() if v})
    if sum(losses.values()) + valid != scanned:
        raise ValueError("剔除与有效数不守恒")

    def needed(size, k):
        return (target * size + k - 1) // k if k else None

    projections = [needed(p["scanned"], p["valid"]) for p in parts]
    return dict(
        version=1,
        manifest_sha256=manifest,
        source_sha256=s["validation_source"]["sha256"],
        protocol=plan["name"],
        channel=plan["channel"],
        trace=plan["trace"],
        split=s["split"],
        unit=plan["unit"],
        sampling=sampling,
        first_row=start,
        stop_row=stop,
        scanned=scanned,
        matched=n,
        valid=valid,
        study_target=plan["target"],
        yield_pct=100 * valid / scanned,
        losses=dict(losses.most_common()),
        row_examples=rows_to_check,
        blocks=parts,
        estimate=dict(
            target=target,
            same_yield_rows=needed(scanned, valid),
            largest_block_projection=max(projections) if None not in projections else None,
            note="仅按已扫描区段的有效率等比例换算归档行数。分段最大值不是置信上界，不能当作触发数、保证值或硬件设置。",
        ),
        note="行号从零起，区间左闭右开。每条只计首个剔除原因。基线与 RMS 统计匹配波形，包含剔除项。未修改筛选条件。",
    )


def _plot(parts, key, title, color, percent=False):
    values = [p[key] for p in parts if p[key] is not None]
    if not values:
        return ""
    low, high = (0, 100) if percent else (min(values), max(values))
    if high == low:
        low, high = low - 0.5, high + 0.5
    dx = 750 / len(parts)
    svg = ['<svg viewBox="0 0 900 170" role="img" aria-label="' + escape(title) + '">']
    for j in range(3):
        y = 18 + 57 * j
        val = high - (high - low) * j / 2
        svg.append(
            f'<path d="M100 {y}H850" stroke="#dde4ec"/><text text-anchor="end" x="90" y="{y + 5}">{val:.6g}</text>'
        )
    previous = None
    for i, part in enumerate(parts):
        x = 100 + (i + 0.5) * dx
        v = part[key]
        svg.append(f'<text x="{x}" y="155" text-anchor="middle">{i + 1}</text>')
        if v is None:
            previous = None
            continue
        y = 18 + 114 * (high - v) / (high - low)
        if percent:
            w = 0.6 * dx
            svg.append(
                f'<rect x="{x - w / 2}" y="{y}" width="{w}" height="{132 - y}" fill="{color}"><title>{v:.3f}%</title></rect>'
            )
        else:
            if previous:
                svg.append(
                    f'<path d="M{previous[0]} {previous[1]} L{x} {y}" stroke="{color}" stroke-width="2"/>'
                )
            svg.append(f'<circle cx="{x}" cy="{y}" r="4" fill="{color}"><title>{v:.7g}</title></circle>')
        previous = (x, y)
    return f"<h3>{escape(title)}</h3>" + "".join(svg) + "</svg>"


def page(reviews):
    chunks = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>验证段质量复核</title><style>
body{max-width:970px;margin:40px auto;font:15px/1.6 system-ui;color:#1e344d;padding:0 18px}
header{color:#43607a;letter-spacing:.08em;font-weight:bold;border-bottom:2px solid #345674;padding-bottom:8px}
h1{font-size:27px}h2{font-size:21px;margin-top:24px}h3{font-size:15px;margin:12px 0 0}
small{color:#50677d;overflow-wrap:anywhere}svg{width:100%;font:14px system-ui;fill:#50677d}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:7px 9px;text-align:right;white-space:nowrap;border-bottom:1px solid #dce4ec}
th:first-child,td:first-child{text-align:left}th{background:#eff3f8}div{overflow:auto}
aside{padding:12px 16px;background:#eef5fa}article+article{break-before:page;border-top:2px solid #345674;margin-top:40px}
tr,svg{break-inside:avoid}h3{break-after:avoid}</style>
<header>LABFLOW　 /　 QUALITY REVIEW</header><h1>验证段质量复核</h1>
<p>横轴为按归档行顺序等分的段号，不能代替实时时间。各验证段分别统计。</p>"""
    ]

    def fmt(v):
        return "—" if v is None else f"{v:,.5g}"

    def integer(v):
        return "无法估计" if v is None else f"{v:,}"

    for i, r in enumerate(reviews):
        parts = r["blocks"]
        chunks.append(f"""<article><h2>{i + 1:02}　CH {r["channel"]} / {escape(r["trace"])}　·　归档行 [{r["first_row"]:,}, {r["stop_row"]:,})</h2>
        <p>{escape(r["protocol"])}</p>
        <div><table><tr><th>扫描行</th><th>匹配波形</th><th>有效事件 / 目标</th><th>有效数 / 扫描行</th></tr>
        <tr><td>{r["scanned"]:,}</td><td>{r["matched"]:,}</td><td>{r["valid"]:,} / {r["study_target"]:,}</td><td>{r["yield_pct"]:.2f}%</td></tr></table></div>""")
        labels = [f"{escape(LABEL.get(k, k))} {v:,}" for k, v in r["losses"].items()]
        chunks.append("<p>未纳入　" + ("　·　".join(labels) or "无") + "</p>")
        chunks.append("<small>" + escape(r["note"]) + "</small>")
        if r["sampling"]["warning"]:
            chunks.append("<aside>" + escape(r["sampling"]["warning"]) + "</aside>")
        chunks.append(_plot(parts, "yield_pct", "有效数 / 扫描行  (%)", "#267d76", True))
        for field, title, color in [
            ("baseline_median", "基线中位数", "#305da5"),
            ("rms_median", "基线 RMS 中位数", "#ad5c24"),
        ]:
            chunks.append(_plot(parts, field, title + "  /  " + r["unit"], color))
        chunks.append(
            "<div><table><tr><th>段号</th><th>起始行</th><th>扫描行</th><th>跳过</th><th>有效</th><th>堆积候选</th><th>有效率</th><th>基线</th><th>RMS</th></tr>"
        )
        for j, p in enumerate(parts):
            chunks.append(
                f"<tr><td>{j + 1}</td><td>{p['first_row']:,}</td><td>{p['scanned']:,}</td><td>{p['skipped']:,}</td><td>{p['valid']:,}</td><td>{p['losses'].get('pileup', 0):,}</td><td>{p['yield_pct']:.2f}%</td><td>{fmt(p['baseline_median'])}</td><td>{fmt(p['rms_median'])}</td></tr>"
            )
        chunks.append("</table></div><h3>可回查的原始行号</h3><p>")
        chunks.append(
            "　·　".join(
                f"{escape(LABEL.get(k, '有效' if k == 'accepted' else k))}　" + ", ".join(map(str, v))
                for k, v in r["row_examples"].items()
            )
            + "</p>"
        )
        est = r["estimate"]
        chunks.append(
            f"<aside>目标 {est['target']:,} 条　·　按本段有效率需 {integer(est['same_yield_rows'])} 行　·　按各小段分别换算的最大值为 {integer(est['largest_block_projection'])}<br><small>{escape(est['note'])}</small></aside>"
        )
        chunks.append(
            f"<p><small>验证归档 SHA-256　{escape(r['source_sha256'])}<br>研究清单 SHA-256　{escape(r['manifest_sha256'])}</small></p></article>"
        )
    return "".join(chunks) + "</html>"


def write(directory, results):
    save(directory / "validation.json", results)
    path = directory / "validation.html"
    path.write_text(page(results), encoding="utf8")
    return path


def review(folders, blocks=8, target=None, export=False, base="results"):
    from caen_autodaq.storage import unique

    from .audit import audit

    if not isinstance(folders, list) or not 1 <= len(folders) <= 6:
        raise ValueError("请提供 1–6 个研究目录")
    results = []
    for path in folders:
        folder = Path(path).resolve(strict=True)
        check = audit(folder, check_inputs=False)
        results.append(diagnose(folder, check["manifest_sha256"], blocks, target))
    report = str(write(unique(base, "validation_review"), results)) if export else None
    return dict(
        results=results,
        report=report,
        inputs_checked=False,
        note="仅复核研究清单与事件账本。需核实源波形及复验关系时使用 audit_run。",
    )
