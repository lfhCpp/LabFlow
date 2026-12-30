"""Plan a new run from an interrupted record. Never edit or execute the previous run."""

from pathlib import Path

from .evidence import history, local, sha
from .raw_inventory import listing
from .topology import read_json


def review(space, snapshot, previous):
    if space.run or not space.journal.folder:
        raise ValueError("需要打开已有实验，且没有当前记录")
    rows = space.journal.records(limit=1)
    if not rows or rows[0]["id"] != previous:
        raise ValueError("接续仅适用于最近一条中断记录")
    prior = rows[0]
    if prior.get("finished") or prior["state"] not in ("paused", "running", "stopping"):
        raise ValueError("记录已结束")
    root = Path(prior["directory"])
    record = local(root, "run.json")
    context = local(root, "Metadata/context.json")
    if not prior.get("context_sha256") or sha(context) != prior["context_sha256"]:
        raise ValueError("旧记录接线快照缺失或校验失败，请核实后新建独立计划")
    original = read_json(context)
    identity = sha(record)
    if dict(read_json(record), directory=str(root)) != prior:
        raise ValueError("读取时旧记录发生变化")
    warnings = []
    if snapshot["layout"] != original["layout"]:
        warnings.append("画布与旧记录不同，请先核实接线")
    for key, binding in original.get("bindings", {}).items():
        new = snapshot.get("bindings", {}).get(key, {})
        if any(binding.get(field) != new.get(field) for field in ("device", "serial")):
            warnings.append(f"{key} 实物绑定变化，需核对仪器身份")
    raw = listing(root)
    unfinished = [
        x["title"] for x in prior.get("steps", []) if x["status"] not in ("completed", "skipped")
    ]
    plan = "复核中断原因、设备实际状态及已有文件"
    if unfinished:
        plan += "\n" + "\n".join(unfinished)
    else:
        plan += "\n核查已有结果与目标的差异"
    if len(plan) > 2000 or len(plan.splitlines()) > 60:
        raise ValueError("待办超出单次计划容量，请先核对并拆分计划")
    missing = []
    for rel in prior["results"]:
        if not local(root, rel).is_file():
            missing.append(rel)
    if missing:
        warnings.append(f"{len(missing)} 个登记文件缺失")
    jobs = history(prior)
    if any(j["state"] == "interrupted" for j in jobs):
        warnings.append("存在中断的分析，先核查文件，未自动重算")
    if sha(record) != identity or sha(context) != prior["context_sha256"]:
        raise ValueError("旧记录已变化")
    return dict(
        experiment_id=prior["experiment_id"],
        previous=previous,
        previous_state=prior["state"],
        previous_directory=str(root),
        record_sha256=identity,
        context_sha256=prior["context_sha256"],
        previous_progress=prior["progress"],
        last_message=prior["message"],
        goal=prior["goal"],
        requirements=prior.get("requirements"),
        plan=plan,
        revision=snapshot["revision"],
        warnings=warnings,
        raw_count=len(raw),
        raw_bytes=sum(x[2] for x in raw.values()),
        raw_paths=sorted(raw)[:100],
        analyses=jobs[:20],
        missing=missing[:40],
        hardware_state_verified=False,
    )


def verify_parent(root, record):
    ref = record.get("continuation")
    if not ref:
        return None
    if not ref["previous"].startswith("Run_") or Path(ref["previous"]).name != ref["previous"]:
        raise ValueError("非法中断来源")
    previous = local(root.parent, ref["previous"])
    source = local(previous, "run.json")
    context = local(previous, "Metadata/context.json")
    if sha(source) != ref["record_sha256"] or sha(context) != ref["context_sha256"]:
        raise ValueError("中断记录或原接线快照已经变化")
    original = read_json(source)
    if (
        original["experiment_id"] != record["experiment_id"]
        or original["id"] != ref["previous"]
        or original.get("finished")
    ):
        raise ValueError("中断来源归属不符")
    return dict(previous=original["id"], verified=True)
