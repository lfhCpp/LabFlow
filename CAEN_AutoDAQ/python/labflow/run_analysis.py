"""Run-bound offline studies. Only the UI thread publishes artifacts to Workspace."""

import threading
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

from .evidence import sha
from .topology import read_json
from .workspace import now, save


def _absolute(value):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError("请提供 WSL 绝对路径")
    return value


def prepare(kind, params):
    from .protocol import Protocol

    if not isinstance(params, dict):
        raise ValueError("需要参数对象")
    if kind == "study" and not params.keys() - {"path", "validation_path", "protocol"}:
        _absolute(params["path"])
        if params.get("validation_path") is not None:
            _absolute(params["validation_path"])
        return dict(params, protocol=Protocol.model_validate(params["protocol"]))
    if kind == "replicate" and not params.keys() - {"parent", "later", "validation_path"}:
        _absolute(params["parent"])
        later = params.get("later", False)
        if type(later) is not bool or later == (params.get("validation_path") is not None):
            raise ValueError("复验请选择后段留出或独立归档")
        if not later:
            _absolute(params["validation_path"])
        return params
    if kind == "campaign":
        from .campaign import Campaign, preflight

        plan = Campaign.model_validate(params)
        if preflight(plan)["live"]:
            raise PermissionError("实验分析只接受文件来源")
        for source in [plan.training, plan.validation]:
            if source:
                _absolute(source.path)
        return dict(plan=plan)
    raise ValueError("不支持的任务或参数")


def _worker(kind, params, base, cancel, notify):
    from .audit import audit
    from .campaign import execute
    from .replication import replicate, verify_link
    from .study import run_study

    runner = {"study": run_study, "replicate": replicate, "campaign": execute}[kind]
    out = runner(**params, base=base, cancel=cancel, notify=notify)
    if cancel.is_set():
        raise CancelledError()
    notify(dict(stage="audit", message="正在回读来源、核验事件账本与报告"))
    folder = Path(out["folder"])
    check = verify_link(folder, params["parent"]) if kind == "replicate" else audit(folder)
    if not check["ok"] or any(check[key] != out[key] for key in ("status", "valid", "target")):
        raise ValueError("报告与核验结果不一致")
    outcome = dict(
        result=out, audit=check, state=out["status"], study_relative=str(folder.relative_to(base))
    )
    if "validation" in read_json(folder / "summary.json"):
        from .validation_review import diagnose, write

        notify(dict(stage="review", message="核对验证段计数、基线与剔除原因"))
        if cancel.is_set():
            raise CancelledError()
        validation = diagnose(folder, check["manifest_sha256"])
        report = write(base, [validation])
        outcome["validation_review"] = dict(
            report=str(report),
            report_sha256=sha(report),
            data_sha256=sha(base / "validation.json"),
            yield_pct=validation["yield_pct"],
            losses=validation["losses"],
            scanned=validation["scanned"],
        )
    return outcome


class RunAnalysis:
    def __init__(self):
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="labflow-analysis")
        self.future = None
        self.state = {}
        self.progress = {}
        self.token = threading.Event()

    @property
    def busy(self):
        return self.future is not None

    def start(self, space, kind, params, request_id=None):
        run = space.run
        if not run or run["state"] != "running":
            raise ValueError("请先建立运行记录")
        uid = uuid4().hex if request_id is None else UUID(request_id).hex
        if uid in run["analysis_ids"]:
            from .evidence import local

            original = local(Path(run["directory"]), f"Analysis/Job_{uid}/request.json")
            previous = self.status(run, uid)
            if sha(original) != previous["request_sha256"]:
                raise ValueError("原始请求已改变")
            saved = read_json(original)
            if (saved["kind"], saved["params"]) != (kind, params):
                raise ValueError("同一请求编号不能更换参数")
            return dict(previous, reused=True)
        if self.busy:
            raise ValueError("请等待当前分析结束")
        parsed = prepare(kind, params)
        root = Path(run["directory"])
        base = root / "Analysis" / ("Job_" + uid)
        if not base.resolve().is_relative_to(root.resolve()):
            raise ValueError("分析目录越界")
        base.mkdir()
        state = dict(
            run_id=run["id"],
            experiment_id=run["experiment_id"],
            job_id=uid,
            kind=kind,
            created=now(),
            directory=str(base),
            state="running",
        )
        save(base / "request.json", dict(**state, params=params))
        state["request_sha256"] = sha(base / "request.json")
        save(base / "status.json", state)
        space.update(run["id"], "登记分析 · " + uid, analysis_id=uid)
        self.state = state
        self.progress = {}
        self.token = threading.Event()
        self.future = self.pool.submit(_worker, kind, parsed, base, self.token, self._notify)
        return self.snapshot()

    def _notify(self, item):
        self.progress = dict(item)

    def snapshot(self):
        return dict(self.state, progress=self.progress) if self.state else {}

    def status(self, run, job_id):
        if not run or UUID(job_id).hex != job_id:
            raise ValueError("无效分析编号")
        if self.state.get("job_id") == job_id and self.state["run_id"] == run["id"]:
            return self.snapshot()
        root = Path(run["directory"])
        path = root / "Analysis" / ("Job_" + job_id) / "status.json"
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("任务路径越界")
        data = read_json(path)
        if (
            data["job_id"] != job_id
            or data["run_id"] != run["id"]
            or data["experiment_id"] != run["experiment_id"]
        ):
            raise ValueError("任务归属不符")
        if data["state"] == "running":
            return dict(data, state="interrupted")
        return data

    def cancel(self):
        if self.busy:
            self.token.set()
            self.state["cancel_requested"] = True
        return self.snapshot()

    def collect(self, space):
        if not self.busy or not self.future.done():
            return None
        future, self.future = self.future, None
        run = space.run
        state = self.state
        try:
            outcome = future.result()
            if (
                self.token.is_set()
                or not run
                or run["id"] != state["run_id"]
                or run["state"] != "running"
            ):
                raise CancelledError()
            state.update(outcome)
        except CancelledError:
            state.update(state="cancelled")
        except Exception as exc:
            state.update(state="failed", error=str(exc)[:500])
        state.update(finished=now())
        base = Path(state["directory"])
        result = state.get("result")
        message = "离线分析 · " + state["state"]
        if result:
            message += f" · 有效 {result['valid']}/{result['target']} · {result['decision']}"
        elif state.get("error"):
            message += " · " + state["error"]
        save(base / "status.json", self.snapshot())
        from .telemetry import notify

        notify(
            space.path,
            "analysis_finished",
            run_id=state["run_id"],
            job_id=state["job_id"],
            state=state["state"],
        )
        if run and run["id"] == state["run_id"]:
            space.update(
                run["id"], message, result=result["report"] if result else None, receipt=state["job_id"]
            )
        return message
