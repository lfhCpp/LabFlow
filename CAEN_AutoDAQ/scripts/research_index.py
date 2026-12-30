"""Assemble an offline index for a completed study and its linked replication."""

import argparse
import json
import os
from html import escape
from pathlib import Path
from urllib.parse import quote

from labflow.inputs import digest
from labflow.publication import STYLE, table
from labflow.replication import verify_link


def load(folder, name="summary.json"):
    return json.loads((folder / name).read_text(encoding="utf8"))


def build(original, repeated, first_review, next_review, output):
    audit = verify_link(repeated, original, check_inputs=False)
    if audit["status"] != "completed":
        raise ValueError("replication has not passed statistical checks")
    stats = []
    review = []
    links = []
    summaries = []
    for label, path, extra in [("首次验证", original, first_review), ("冻结复验", repeated, next_review)]:
        s = load(path)
        summaries.append(s)
        sha = digest(path / "manifest.json")
        index = load(extra, "manifest.json")
        files = list(extra.iterdir())
        if not all(p.is_file() and not p.is_symlink() for p in files):
            raise ValueError("unexpected review file type")
        if {p.name: digest(p) for p in files if p.name != "manifest.json"} != index:
            raise ValueError("invalid pulse review manifest")
        r = load(extra)
        if (
            r["parent_manifest_sha256"] != sha
            or r["valid"] != s["validation"]["valid"]
            or r["source_sha256"] != s["validation_source"]["sha256"]
        ):
            raise ValueError("wrong pulse review")
        v = s["validation"]
        c = s["comparison"]
        lo, hi = c["ci95_pp"]
        stats.append(
            [
                label,
                f"{v['first_row']:,} – {v['last_row']:,}",
                f"{v['scanned']:,}",
                f"{v['valid']:,}",
                *[f"{f['fit']['peaks'][0]['resolution_pct']:.3f}%" for f in s["paired"]],
                f"{c['delta_pp']:+.3f}",
                f"[{lo:+.3f}, {hi:+.3f}]",
            ]
        )
        rise = r["rise_samples"]
        cases = r["discrepancies"]
        review.append(
            [
                label,
                r["roi_reference"],
                r["roi_candidate"],
                r["roi_both"],
                f"{rise['median']:.2f}" if rise else "—",
                cases["count"],
            ]
        )
        group = []
        for title, doc in [
            ("能谱和统计", path / "report.html"),
            ("前沿与差异波形", extra / "report.html"),
            ("事件账本", path / "events.h5"),
            ("实验协议", path / "protocol.json"),
            ("冻结设置", path / "frozen.json"),
            ("操作日志", path / "operations.jsonl"),
            ("差异记录", extra / "discrepancies.csv"),
        ]:
            if not doc.is_file():
                raise FileNotFoundError(doc)
            url = quote(os.path.relpath(doc, output.parent))
            group.append(f"<a href='{url}'>{title}</a>")
        links.append(f"<h2>{label}</h2><p>" + "　·　".join(group) + "</p><code>" + sha + "</code>")
    first, second = summaries
    warning = (
        "同一个历史文件的不重叠区间。两段共用原训练数据，不能当作两次独立采集。"
        if second["replication"]["mode"] == "later"
        else "使用另一份验证文件，采集条件和独立性仍需人工核对。"
    )
    html = (
        "<!doctype html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        "<title>LabFlow · 实验与复验</title>"
        + STYLE
        + "<main><header>LABFLOW　/　RESEARCH SUMMARY<h1>"
        + escape(first["plan"]["name"])
        + "</h1>"
        + escape(warning)
        + "</header><section><h2>配对验证</h2><p>参考为 "
        + escape(first["paired"][0]["method"])
        + "，训练选定 "
        + escape(first["chosen"])
        + "。时间参数按采样点计。R 为峰半高全宽与峰位之比。差值和配对分块区间均用百分点表示。行号从零开始，含末行。</p>"
        + table(
            ["阶段", "验证行号", "扫描", "有效", "参考 R", "候选 R", "候选减参考", "近似 95% 区间"], stats
        )
        + "<p>每行区间单独估计，不合并统计。拟合警告、样本来源及单位见各自的能谱报告。清单核对只证明文件内部一致。</p></section>"
        + "<section><h2>前沿和峰区复核</h2>"
        + table(
            ["阶段", "参考峰区", "候选峰区", "共同峰区", "参考区上升时间中位数（点）", "待复核"], review
        )
        + "<p>待复核行仅作提示，仍计入原统计。可通过差异记录表的 archive_row 回到原始归档，逐条检查。</p></section>"
        + "".join("<section>" + x + "</section>" for x in links)
        + "</main></html>"
    )
    with output.open("x", encoding="utf8") as stream:
        stream.write(html)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("original", "repeated", "first_review", "next_review", "output"):
        parser.add_argument(name, type=Path)
    build(**vars(parser.parse_args()))
