"""Portable offline summaries. Never rank files across different data selections."""

import json
from html import escape
from pathlib import Path
from urllib.parse import quote

from ..storage import asjson


def text(value):
    return escape(str(value))


def number(value):
    return "—" if value is None else f"{value:.6g}"


def page(path, title, body, data):
    details = text(json.dumps(json.loads(asjson(data)), ensure_ascii=False, indent=2))
    path.write_text(
        f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{text(title)}</title><style>
body{{max-width:1120px;margin:36px auto;color:#1b3042;padding:0 20px;font:15px/1.7 system-ui,sans-serif}}
header{{font:600 13px system-ui;letter-spacing:.1em;color:#526374;border-bottom:2px solid #1e495f;padding-bottom:12px}}
h1{{font-size:26px;margin-bottom:5px}}h2{{font-size:18px;margin-top:28px}}
a{{color:#135ba3}}table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}
th,td{{padding:8px;text-align:left;border-bottom:1px solid #ced8de}}th{{background:#edf2f6}}
section{{overflow:auto}}p,pre,td{{overflow-wrap:anywhere}}small{{color:#546473}}
aside{{color:#93450b;background:#fff6eb;padding:9px 14px}}img{{width:100%}}
pre{{white-space:pre-wrap;background:#f2f6f8;padding:16px}}summary{{cursor:pointer}}details{{margin:24px 0}}
@media print{{details{{display:none}}tr,img{{break-inside:avoid}}}}</style>
<header>LABFLOW　/　ANALYSIS STUDIO</header><h1>{text(title)}</h1>{body}
<details><summary>检查完整参数与数值</summary><pre>{details}</pre></details></html>""",
        encoding="utf8",
    )
    return str(path)


def diagnosis(fit):
    if "error" in fit:
        return "无法拟合 · " + text(fit["error"])
    status = "通过" if fit.get("accepted") else "未通过"
    issues = [*fit.get("reasons", []), *fit.get("warnings", [])]
    return status + (" · " + text(" / ".join(issues)) if issues else "")


def peaks(fit):
    if not fit.get("accepted"):
        return "—"
    return "<br>".join(
        f"{number(p['resolution_pct'])} ± {number(p['resolution_se_pct'])}" for p in fit["peaks"]
    )


def method(item):
    info = item.get("shaping")
    if not info:
        return "记录标量"
    rate = info["sample_rate_hz"]
    clock = {"archive": "归档", "provided": "手动", "unknown": "未知"}[info["clock_source"]]
    return (
        text(info["method"])
        + "<br><small>"
        + (f"{rate / 1e6:.9g} MS/s · " if rate else "")
        + f"时基{clock}</small>"
    )


def single(out, data):
    params = data["parameters"]
    filename = Path(data["input"]["path"]).name
    body = [
        f'<p>{text(filename)}　·　{text(data["created"])}　·　<a href="summary.json">数值摘要</a></p>'
    ]
    if "rows" in data:
        body.append(
            f'<p>通道 {text(params["channel"])}　/　{text(params["trace"])}　·　选中 {data["rows"]:,} 行　·　<a href="analysis.h5">分析数据</a></p>'
        )
        if "shaping" in data:
            body.append(
                f"<p>{method(data)}　·　基线 {params['pre']} 点　·　噪声 RMS 中位数 {number(data['noise']['rms_median'])}　·　堆积候选 {data['pileup_candidates']:,}　·　边界候选 {data['edge_candidates']:,}</p>"
            )
            body.append("<aside>候选标志未用于剔除。选中行数不代表通过质量筛选的有效事件数。</aside>")
        body.append(
            "<h2>峰拟合</h2><section><table><tr><th>来源</th><th>拟合计数</th><th>峰位</th><th>FWHM</th><th>相对峰宽 ± 标准误 (%)</th><th>质量检查</th></tr>"
        )
        for key, label in (
            ("pc", "离线成形"),
            ("recorded", "记录值"),
            ("recorded_energy", "记录 energy"),
        ):
            if key not in data:
                continue
            fit = data[key]
            kept = fit.get("peaks", []) if fit.get("accepted") else []
            centers = "<br>".join(number(p["centroid"]) for p in kept) or "—"
            widths = "<br>".join(number(p["fwhm"]) for p in kept) or "—"
            body.append(
                f"<tr><td>{label}</td><td>{fit.get('fit_entries', '—')}</td><td>{centers}</td><td>{widths}</td><td>{peaks(fit)}</td><td>{diagnosis(fit)}</td></tr>"
            )
        body.append(
            "</table></section><small>相对峰宽按 FWHM / 峰位计算。未做能量刻度。拟合未通过时仅在完整数值中保留诊断结果。</small>"
        )
    body.append(
        f'<h2>分析图</h2><img src="analysis.png" alt="分析图"><p>源文件 SHA-256　{text(data["sha256"])}</p>'
    )
    return page(out / "report.html", "离线分析", "".join(body), data)


def comparison(folder, results):
    failures = sum("error" in r for r in results)
    body = [
        f'<p>{len(results)} 个输入　·　处理失败 {failures} 个　·　<a href="comparison.json">数值索引</a></p>',
        "<aside>每份归档独立处理。请核对探针、时基、选区和峰身份后再比较。相对峰宽未经能量刻度。</aside>",
        "<section><table><tr><th>文件</th><th>方法</th><th>选中行</th><th>RMS 中位数</th><th>相对峰宽 ± 标准误 (%)</th><th>质量检查</th></tr>",
    ]
    for item in results:
        name = text(Path(item["source"]).name)
        if "error" in item:
            body.append(f'<tr><td>{name}</td><td colspan="5">处理失败 · {text(item["error"])}</td></tr>')
            continue
        link = "../" + quote(Path(item["report"]).relative_to(folder.parent).as_posix())
        fit = item.get("pc") or item["recorded"]
        rms = number(item.get("noise", {}).get("rms_median"))
        body.append(
            f'<tr><td><a href="{link}">{name}</a></td><td>{method(item)}</td><td>{item["rows"]:,}</td><td>{rms}</td><td>{peaks(fit)}</td><td>{diagnosis(fit)}</td></tr>'
        )
    return page(folder / "comparison.html", "批量分析", "".join(body) + "</table></section>", results)
