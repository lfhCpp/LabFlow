"""Portable links and independent checks for desktop-managed scientific runs."""

import hashlib
from html import escape
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4

from .topology import read_json


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def local(root, relative):
    path = root / relative
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("无效证据路径")
    return path


def jobs(record):
    root = Path(record["directory"])
    for path in sorted(local(root, "Analysis").glob("Job_*")):
        if not path.is_dir():
            continue
        uid = path.name[4:]
        try:
            if UUID(uid).hex != uid:
                raise ValueError("无效任务 ID")
            file = local(root, path.relative_to(root) / "status.json")
            state = read_json(file)
            if (state["job_id"], state["run_id"], state["experiment_id"]) != (
                uid,
                record["id"],
                record["experiment_id"],
            ):
                raise ValueError("记录归属不符")
            yield state
        except (OSError, ValueError, KeyError, TypeError) as exc:
            yield dict(job_id=uid, state="unreadable", error=str(exc))


def summary(item):
    result = item.get("result", {})
    return dict(
        job_id=item["job_id"],
        state=item["state"],
        kind=item.get("kind"),
        created=item.get("created"),
        valid=result.get("valid"),
        target=result.get("target"),
        report=result.get("report"),
        decision=result.get("decision"),
        error=item.get("error"),
    )


def history(record, live=None):
    if not record:
        return []
    out = []
    for item in jobs(record):
        if item["state"] == "running" and item["job_id"] != live:
            item["state"] = "interrupted"
        out.append(summary(item))
    return sorted(out, key=lambda v: v.get("created") or "", reverse=True)


def reviews(root, record):
    observed = []
    for ref in record.get("wiring_reviews", []):
        path = local(root, ref["file"])
        if ref["file"] not in record["results"] or sha(path) != ref["sha256"]:
            raise ValueError("接线核对文件与运行记录不符")
        row = read_json(path)
        if row["run_id"] != record["id"] or row["source"] != "operator":
            raise ValueError("错误的接线核对归属")
        observed.append(row)
    return observed


def audit_run(directory, recompute=False, local_only=False):
    """Read archived job requests and receipts. Do not execute recipes or modify files."""
    from .audit import audit
    from .raw_inventory import verify_raw
    from .recovery import verify_parent
    from .replication import verify_link

    root = Path(directory).expanduser().resolve(strict=True)
    record = read_json(local(root, "run.json"))
    if record["id"] != root.name:
        raise ValueError("请核对运行目录与编号")
    previous = Path(record["directory"])
    if not previous.is_absolute() or previous.name != record["id"] or ".." in previous.parts:
        raise ValueError("原运行目录与编号不符")
    external = set()
    relocated = set()

    def resolve_path(path):
        path = Path(path)
        if ".." in path.parts or not path.is_absolute():
            raise ValueError("无效的归档路径")
        if path.is_relative_to(previous):
            relative = path.relative_to(previous)
            resolved = local(root, relative)
            if resolved.resolve() != resolved:
                raise ValueError("运行内证据路径含链接")
            if resolved != path:
                relocated.add(str(relative))
            return resolved
        if local_only:
            raise ValueError("此记录依赖运行目录外的输入 · " + str(path))
        external.add(str(path))
        return path

    record["directory"] = str(root)
    ctx = local(root, "Metadata/context.json")
    if not record.get("context_sha256") or sha(ctx) != record["context_sha256"]:
        raise ValueError("缺少可核对的接线快照或快照已改变")
    for rel in record["results"]:
        if Path(rel).is_absolute() or not local(root, rel).is_file():
            raise ValueError("登记结果缺失或越界 · " + rel)
    checked = []
    other = []
    for item in jobs(record):
        if item["state"] == "unreadable":
            raise ValueError(item["error"])
        uid = item["job_id"]
        base = local(root, "Analysis/Job_" + uid)
        if (
            "receipts" in record
            and (item["state"] != "running" or uid in record["receipts"])
            and sha(local(base, "status.json")) != record["receipts"].get(uid)
        ):
            raise ValueError("分析回执已变化")
        req = local(base, "request.json")
        if sha(req) != item["request_sha256"]:
            raise ValueError("分析请求内容已改变")
        request = read_json(req)
        if any(item[k] != request[k] for k in ("job_id", "experiment_id", "run_id", "kind")):
            raise ValueError("分析请求归属不符")
        if item["state"] not in ("completed", "inconclusive", "running", "failed", "cancelled"):
            raise ValueError("未知分析状态")
        if item["state"] not in ("completed", "inconclusive"):
            if "result" in item or "audit" in item:
                raise ValueError("分析结果与状态冲突")
            other.append(summary(item))
            continue
        folder = local(base, item["study_relative"])
        report = folder / "report.html"
        if str(report.relative_to(root)) not in record["results"]:
            raise ValueError("未登记核验报告")
        check = (
            verify_link(
                folder,
                resolve_path(request["params"]["parent"]),
                recompute=recompute,
                resolve_path=resolve_path,
            )
            if item["kind"] == "replicate"
            else audit(folder, recompute=recompute, resolve_path=resolve_path)
        )
        s = read_json(folder / "summary.json")
        if (
            any(item["audit"][k] != check[k] for k in ("manifest_sha256", "valid", "target", "status"))
            or any(
                item["result"].get(k) != s.get(k) for k in ("decision", "chosen", "comparison", "status")
            )
            or item["state"] != check["status"]
            or any(item["result"][k] != check[k] for k in ("valid", "target"))
        ):
            raise ValueError("分析回执与研究归档不一致")
        if review := item.get("validation_review"):
            from .validation_review import diagnose

            data = local(base, "validation.json")
            if (
                sha(data) != review["data_sha256"]
                or sha(local(base, "validation.html")) != review["report_sha256"]
            ):
                raise ValueError("分段质量报告变化")
            computed = diagnose(folder, check["manifest_sha256"])
            if read_json(data) != [computed] or any(
                review[k] != computed[k] for k in ("yield_pct", "losses", "scanned")
            ):
                raise ValueError("验证段账本与分段汇总不一致")
        checked.append(
            dict(
                job_id=uid,
                split=s["split"],
                validation_after_freeze=s.get("validation_after_freeze", False),
                **check,
            )
        )
    if set(record.get("analysis_ids", [])) != {x["job_id"] for x in checked + other}:
        raise ValueError("分析任务清单不一致")
    from .acceptance import evaluate

    acceptance = evaluate(record)
    if record.get("finished"):
        if "receipts" in record and set(record["receipts"]) != set(record["analysis_ids"]):
            raise ValueError("分析回执不完整")
        if record.get("acceptance") != acceptance or (
            acceptance and record["state"] == "completed" and not acceptance["met"]
        ):
            raise ValueError("验收结果不一致")
    return dict(
        acceptance=acceptance,
        relocated=sorted(relocated),
        external_inputs=sorted(external),
        run_id=record["id"],
        record_state=record["state"],
        context_verified=True,
        operator_observations=len(reviews(root, record)),
        raw=verify_raw(record),
        continuation=verify_parent(root, record),
        registered_files_exist=len(record["results"]),
        studies=checked,
        other_jobs=other,
        note="核查接线快照、已建清单的原始文件、登记文件存在性及托管研究的来源、事件和结果。未核验外部报告内容或现场接线。",
    )


def write_index(r):
    root = Path(r["directory"])
    target = local(root, "Report/LabFlow.html")
    if target.exists():
        raise FileExistsError("已存在同名运行索引，保留原文件")

    def link(path, label):
        return f'<a href="../{quote(path, safe="/")}">{escape(label)}</a>'

    def text(v):
        return escape(str(v))

    stages = {
        "waiting": "待执行",
        "running": "进行中",
        "failed": "失败",
        "skipped": "跳过",
        "completed": "完成",
        "cancelled": "取消",
        "inconclusive": "证据不足",
        "interrupted": "中断",
    }
    parts = [
        f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>{text(r["goal"])} · LabFlow</title><style>
    body{{font:16px/1.65 system-ui,sans-serif;color:#152835;max-width:940px;margin:4% auto;padding:0 5%;overflow-wrap:anywhere}}
    header{{border-bottom:2px solid #163550;padding-bottom:12px;color:#385a72}}small,footer{{color:#597181}}
    h1,h2{{line-height:1.35}}h2{{font-size:19px;margin-top:2em}}a{{color:#075cba}}
    section{{border-left:3px solid #54748d;padding-left:18px;margin:24px 0}}li{{margin-bottom:6px}}
    footer{{margin-top:48px;border-top:1px solid #d6dee6;padding-top:16px}}b{{color:#135d55}}</style>
    <header>LabFlow　/　实验记录　·　{text(r["id"])}</header>
    <h1>{text(r["goal"])}</h1><small>{text(r["started"])} 至 {text(r["finished"])}　UTC</small>
    <p><b>{text(stages.get(r["state"], r["state"]))}</b>　{text(r["message"])}</p>
    """
    ]
    if r.get("acceptance"):
        check = r["acceptance"]
        label = "满足" if check["met"] else "未满足"
        parts.insert(
            1,
            "<section><b>研究验收 · "
            + label
            + "</b><p>"
            + text(check["description"])
            + "</p><p>"
            + text("；".join(check["missing"]))
            + "</p><small>"
            + text(check["note"])
            + "</small>　"
            + link("Metadata/requirements.json", "原始约定")
            + "</section>",
        )
    if r.get("continuation"):
        ref = r["continuation"]
        parts.insert(
            1,
            "<p>接续 "
            + text(ref["previous"])
            + "。本次仅承接计划，未重放设备指令或沿用旧授权。"
            + text("　".join(ref["warnings"]))
            + "</p>",
        )
    parts.append("<h2>计划与实际进度</h2><ol>")
    for step in r.get("steps", []):
        parts.append(
            f"<li>{text(stages.get(step['status'], step['status']))}　{text(step['title'])}</li>"
        )
    parts.append("</ol>")
    ctx = local(root, "Metadata/context.json")
    if sha(ctx) != r.get("context_sha256"):
        raise ValueError("接线快照校验失败")
    snapshot = read_json(ctx)
    if checkpoint := r.get("checkpoint"):
        parts.append("<h2>最近交接记录</h2><p>" + text(checkpoint["summary"]) + "</p>")
        for pending in checkpoint["pending"]:
            parts.append("<p>待核对　" + text(pending) + "</p>")
    if planning := snapshot.get("planning"):
        parts.append("<h2>确认的规划条件</h2><p>仅记录研究意图，不授予设备权限。</p>")
        for key, value in planning["fields"].items():
            parts.append(f"<p><b>{text(key)}</b>　{text(value)}</p>")
        for issue in planning["checks"]:
            parts.append("<p>计划时待核对　" + text(issue) + "</p>")
    if snapshot.get("layout", {}).get("nodes"):
        from .routes import connections
        from .topology import Layout

        graph = Layout.model_validate(snapshot["layout"])
        parts.append(
            "<h2>运行开始时的配置</h2><p>来自画布声明和启动时的绑定状态。实物接线、内部路由和输出状态须现场核实。</p>"
        )
        for key, title in (("valid_event", "有效事件"), ("limits", "调整范围"), ("stop", "停止条件")):
            parts.append(f"<p><b>{title}</b>　{text(getattr(graph.context, key) or '未填写')}</p>")
        parts.append("<ul>")
        for n in graph.nodes:
            model = graph.catalog[n.kind]
            bind = snapshot.get("bindings", {}).get(n.id, {})
            details = [n.id, bind.get("device"), bind.get("serial"), bind.get("status"), n.note]
            for field in model.parameters:
                if field.key in n.values:
                    details.append(f"{field.label} {n.values[field.key]} {field.unit}".strip())
                elif field.required:
                    details.append(field.label + " 未填写")
            parts.append(
                f"<li><b>{text(n.name)}</b>　" + " · ".join(text(d) for d in details if d) + "</li>"
            )
        parts.append("</ul><h2>接线清单</h2><ol>")
        observations = reviews(root, r)
        latest = observations[-1] if observations else None
        for edge in connections(graph):
            src = graph.node(edge["source"])
            dst = graph.node(edge["target"])
            parts.append(
                f"<li>{text(src.name)} [{text(src.id)}] · {text(edge['output'])} → {text(dst.name)} [{text(dst.id)}] · {text(edge['input'])}"
            )
            if latest and edge["id"] in latest["cables"]:
                label = {"match": "记录一致", "mismatch": "现场不符", "unchecked": "未核对"}[
                    latest["cables"][edge["id"]]
                ]
                parts.append(f"　<b>{label}</b>")
            for msg in [edge["name"], edge["note"], *edge["warnings"]]:
                if msg:
                    parts.append("　" + text(msg))
            parts.append("</li>")
        parts.append("</ol>")
        if latest:
            parts.append(
                f"<p>最近一次人工观察　{text(latest['observed_at'])}　{text(latest['note'])}</p>"
            )
    from .raw_inventory import inventory

    raw = inventory(r)
    if raw and raw["files"]:
        parts.append("<h2>原始文件</h2>")
        parts.append(
            f"<p>{len(raw['files'])} 个文件　{raw['bytes']:,} 字节　"
            + link("Metadata/raw.json", "SHA-256 清单")
            + "</p>"
        )
        for issue in raw["issues"]:
            parts.append(f"<p>{text(issue['file'])}　{text(issue['reason'])}</p>")
        for item in raw["files"]:
            if item["kind"] != "labflow":
                continue
            parts.append(
                "<section>"
                + link(item["file"], item["file"])
                + f"<p>{item['rows']:,} 行　{item['packets']:,} 原始包"
            )
            if item["raw_events"] is not None:
                unit = {"global_trigger": "全局触发", "qdc_hit": "QDC 命中"}.get(
                    item["event_unit"], "事件"
                )
                parts.append(f"　{item['raw_events']:,} {unit}")
            parts.append("　" + text("、".join(item["traces"])) + "</p>")
            if item.get("stop_reason"):
                parts.append("<small>停止原因　" + text(item["stop_reason"]) + "</small>")
            if item.get("counter_breaks"):
                parts.append(f"<p>计数器不连续 {item['counter_breaks']} 次，需核对回绕与丢数。</p>")
            parts.append("</section>")
        parts.append(
            "<small>文件摘要用于检查归档变化。原始触发数、命中数与记录行数均不可当作分析有效事件数。</small>"
        )
    elif raw is None:
        parts.append("<p>原始文件清单未完成核验。</p>")
    parts.append("<h2>离线分析</h2>")
    count = 0
    for item in sorted(jobs(r), key=lambda x: x.get("created", "")):
        count += 1
        parts.append(f"<section><small>{text(item.get('kind', ''))}　·　{text(item['job_id'])}</small>")
        if item.get("result"):
            rel = "Analysis/Job_" + item["job_id"] + "/" + item["study_relative"]
            s = read_json(local(root, rel + "/summary.json"))
            origin = {
                "same_file_later_rows": "同一文件后段留出",
                "same_origin_later_rows": "同源归档后段留出",
                "separate_files": "分文件验证",
            }.get(s["split"], s["split"])
            if s.get("replication", {}).get("mode") == "later":
                origin += " · 冻结参数复验"
            parts.append(
                f"<p><b>{text(origin)}　有效 {item['audit']['valid']:,} / {item['audit']['target']:,}</b>　扫描 {s.get('validation', {}).get('scanned', 0):,} 行</p>"
            )
            parts.append(
                f"<small>{text(s['plan']['name'])}　·　CH {s['plan']['channel']}　·　{text(s['plan']['trace'])}　·　{text(s['plan']['unit'])}</small>"
            )
            if review := item.get("validation_review"):
                parts.append(
                    "<p>"
                    + link("Analysis/Job_" + item["job_id"] + "/validation.html", "分段质量与剔除明细")
                    + f"　有效数 / 扫描行 {review['yield_pct']:.2f}%</p>"
                )
            for method in s.get("paired", []):
                fit = method["fit"]
                if fit["accepted"] and fit["peaks"]:
                    peak = fit["peaks"][0]
                    parts.append(
                        f"<p>{text(method['method'])}　R = {peak['resolution_pct']:.3f}% ± {peak['resolution_se_pct']:.3f}%（拟合标准误）　峰区 {fit['entries']:,} 条</p>"
                    )
                if fit.get("warnings") or fit.get("reasons"):
                    flags = fit.get("warnings", []) + fit.get("reasons", [])
                    parts.append(
                        "<small>拟合提示　"
                        + text(method["method"])
                        + "　"
                        + text(" · ".join(flags).replace("sparse_bins", "存在稀疏谱道"))
                        + "</small>"
                    )
            comp = s.get("comparison") or {}
            if comp.get("status") == "estimated":
                lo, hi = comp["ci95_pp"]
                parts.append(
                    f"<p>候选减参考 {comp['delta_pp']:+.3f} 个百分点，近似 95% 区间 [{lo:+.3f}, {hi:+.3f}]</p>"
                )
            parts.append(
                f"<p>{text(s['decision'])}</p>"
                + link(rel + "/report.html", "拟合与诊断")
                + "　"
                + link(rel + "/protocol.json", "分析协议")
                + "　"
                + link(rel + "/manifest.json", "文件校验清单")
            )
        else:
            parts.append(
                f"<p>{text(stages.get(item['state'], item['state']))}　{text(item.get('error', ''))}</p>"
            )
        parts.append("</section>")
    if not count:
        parts.append("<p>无工作台托管的分析。</p>")
    parts.append("<h2>登记文件与记录</h2><ul>")
    for name in dict.fromkeys([*r["results"], "Metadata/context.json", "run.json", "Logs/events.jsonl"]):
        parts.append("<li>" + link(name, name) + "</li>")
    parts.append(
        "</ul><footer>各项分析分开统计。同一来源的反复处理可能包含相同事件，不能直接相加。请核对时基、单位、峰区、拟合警告与原始记录。记录结束不代表所有步骤或科学结论已通过验收。</footer></html>"
    )
    tmp = target.with_name(uuid4().hex + ".tmp")
    tmp.write_text("".join(parts), encoding="utf8")
    tmp.replace(target)
    return target
