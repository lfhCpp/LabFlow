"""Evaluate predeclared evidence requirements, independent of effect direction."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .evidence import local, sha
from .topology import read_json


class Requirements(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    min_valid: int = Field(ge=1)
    channel: int = Field(ge=0)
    trace: str = Field(min_length=1, max_length=80, pattern=r"^\S+$")
    verification: Literal["holdout", "replicate", "separate_archive"] = "holdout"
    min_roi_entries: int = Field(default=1, ge=1)
    require_interval: bool = True


def describe(req):
    mode = {
        "holdout": "留出验证",
        "replicate": "留出验证及冻结参数复验",
        "separate_archive": "留出验证及另一来源归档的冻结参数复验",
    }[req["verification"]]
    interval = "，需要差值区间" if req["require_interval"] else ""
    return f"CH {req['channel']} / {req['trace']} · {mode} · 每段至少 {req['min_valid']:,} 个有效事件，两个谱各至少 {req['min_roi_entries']:,} 个峰区计数{interval}"


def extract(record, uid):
    """Quick receipt and summary check. Full replay remains in audit_run."""
    root = Path(record["directory"])
    base = local(root, "Analysis/Job_" + uid)
    receipt = local(base, "status.json")
    if sha(receipt) != record["receipts"][uid]:
        raise ValueError("任务回执变化")
    item = read_json(receipt)
    if (item["job_id"], item["run_id"], item["experiment_id"]) != (
        uid,
        record["id"],
        record["experiment_id"],
    ):
        raise ValueError("任务归属变化")
    if sha(local(base, "request.json")) != item["request_sha256"]:
        raise ValueError("分析请求变化")
    if item["state"] not in ("completed", "inconclusive"):
        return None
    folder = local(base, item["study_relative"])
    manifest = local(folder, "manifest.json")
    audit = item["audit"]
    if not audit["ok"] or not audit["inputs_checked"] or sha(manifest) != audit["manifest_sha256"]:
        raise ValueError("分析清单变化")
    summary = local(folder, "summary.json")
    files = read_json(manifest)
    if sha(summary) != files["summary.json"] or sha(local(folder, "report.html")) != files["report.html"]:
        raise ValueError("研究摘要或报告变化")
    s = read_json(summary)
    link = s.get("replication") or {}
    if link and (
        not audit.get("parent_verified")
        or link["parent_manifest_sha256"] != audit["parent_manifest_sha256"]
    ):
        raise ValueError("复验缺少上游核验")
    return dict(
        job_id=uid,
        manifest=audit["manifest_sha256"],
        parent=link.get("parent_manifest_sha256"),
        mode=link.get("mode"),
        split=s["split"],
        status=s["status"],
        trace=s["plan"]["trace"],
        channel=s["plan"]["channel"],
        valid=s.get("validation", {}).get("valid", 0),
        target=audit["target"],
        fits=[
            dict(accepted=m["fit"].get("accepted", False), entries=m["fit"].get("entries", 0))
            for m in s.get("paired", [])
        ],
        interval=(s.get("comparison") or {}).get("status") == "estimated",
    )


def evaluate(record):
    if not record or not record.get("requirements"):
        return None
    req = Requirements.model_validate(record["requirements"])
    missing = []
    try:
        contract = local(Path(record["directory"]), "Metadata/requirements.json")
        if sha(contract) != record["requirements_sha256"] or read_json(contract) != req.model_dump():
            missing.append("验收条件变化")
    except (OSError, ValueError, KeyError):
        missing.append("验收条件无法核实")
    studies = []
    for uid in record["analysis_ids"]:
        if uid not in record["receipts"]:
            missing.append(uid[:8] + " 尚无结束回执")
            continue
        try:
            entry = extract(record, uid)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError) as exc:
            missing.append(uid[:8] + " 回执核对失败 · " + str(exc)[:140])
            continue
        if entry:
            studies.append(entry)
    selected = []

    def check(item, label):
        selected.append(item["job_id"])
        if (item["channel"], item["trace"]) != (req.channel, req.trace):
            missing.append(label + "通道或波形与约定不符")
        if item["status"] != "completed":
            missing.append(label + "未得出可用的拟合结果")
        if item["valid"] < max(req.min_valid, item["target"]):
            missing.append(f"{label}有效事件 {item['valid']:,} / {max(req.min_valid, item['target']):,}")
        if len(item["fits"]) != 2 or not all(
            v["accepted"] and v["entries"] >= req.min_roi_entries for v in item["fits"]
        ):
            missing.append(label + "双谱拟合或峰区计数不足")
        if req.require_interval and not item["interval"]:
            missing.append(label + "缺少差值区间")

    primary = next((v for v in studies if not v["parent"]), None)
    if primary is None:
        missing.append("需要本次运行的留出研究")
    else:
        check(primary, "首段")
        if req.verification != "holdout":
            other = req.verification == "separate_archive"
            repeat = next(
                (
                    v
                    for v in studies
                    if v["parent"] == primary["manifest"]
                    and (not other or (v["mode"] == "new_file" and v["split"] == "separate_files"))
                ),
                None,
            )
            if not repeat:
                missing.append("需要另一来源归档的冻结参数复验" if other else "需要首段冻结参数复验")
            else:
                check(repeat, "复验")
    return dict(
        met=not missing,
        description=describe(req.model_dump()),
        missing=missing,
        selected=selected,
        evidence=studies,
        note="按登记顺序使用首个研究结果和首个符合来源要求的直接复验，分别计数。未判定改善方向、物理刻度或新采集。",
    )
