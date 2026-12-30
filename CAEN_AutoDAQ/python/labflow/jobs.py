"""One long analysis per MCP process. Real hardware commands use the desktop session."""

import threading
import uuid
from concurrent.futures import CancelledError
from copy import deepcopy

from caen_autodaq.storage import now

from .protocol import Protocol
from .study import run_study


class StudyJobs:
    def __init__(self, notice=None):
        self._notice = notice
        self._lock = threading.RLock()
        self._worker = None
        self._cancel = None
        self._states = {}

    def message(self, msg):
        if self._notice:
            try:
                self._notice(msg)
            except (RuntimeError, ValueError, OSError):
                pass

    def status(self, job_id):
        with self._lock:
            if job_id not in self._states:
                raise KeyError("unknown job in this MCP session")
            return deepcopy(self._states[job_id])

    def cancel(self, job_id):
        with self._lock:
            state = self.status(job_id)
            if state["state"] in ("running", "queued"):
                self._cancel.set()
                self._states[job_id]["cancel_requested"] = True
            return self.status(job_id)

    def start(self, path, protocol, *, validation_path=None, base="results"):
        p = Protocol.model_validate(protocol)

        def run(token, feed):
            return run_study(
                path, p, validation_path=validation_path, base=base, cancel=token, notify=feed
            )

        return self._submit(p.name, run)

    def campaign(self, recipe, *, base="results"):
        from .campaign import Campaign, execute, preflight

        plan = Campaign.model_validate(recipe)
        if preflight(plan)["live"]:
            raise PermissionError("only offline file campaigns can be submitted to this queue")

        def run(token, feed):
            return execute(plan, base=base, cancel=token, notify=feed)

        return self._submit(plan.protocol.name, run)

    def replicate(self, parent, *, later=False, validation_path=None, base="results"):
        from .replication import replicate

        def run(token, feed):
            return replicate(
                parent, validation_path=validation_path, later=later, base=base, cancel=token, notify=feed
            )

        return self._submit("冻结参数复验", run)

    def _submit(self, name, run):
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                raise RuntimeError("已有分析任务")
            job_id = uuid.uuid4().hex
            state = dict(job_id=job_id, state="queued", created=now(), name=name)
            self._states[job_id] = state
            if len(self._states) > 64:
                self._states.pop(next(iter(self._states)))
            token = self._cancel = threading.Event()

            def update(**kw):
                with self._lock:
                    state.update(updated=now(), **kw)

            def feed(item):
                update(progress=item)
                if item["stage"] == "frozen":
                    self.message(item["message"])

            def perform():
                try:
                    update(state="running")
                    self.message("开始离线实验 · " + name)
                    out = run(token, feed)
                    update(state=out["status"], result=out)
                    self.message(f"实验结束 · 有效 {out['valid']}/{out['target']} · {out['decision']}")
                except CancelledError:
                    update(state="cancelled")
                    self.message("离线实验已取消")
                except Exception as e:
                    update(state="failed", error=str(e))
                    self.message("离线实验失败 · " + str(e)[:180])

            self._worker = threading.Thread(target=perform, name=f"study-{job_id}", daemon=False)
            self._worker.start()
            return self.status(job_id)
