"""Experiment identity and durable notes. No credentials, permits or equipment handles."""

import re
from pathlib import Path
from uuid import UUID, uuid4

from . import agents
from .topology import read_json
from .workspace import now, save


class Journal:
    def __init__(self):
        self.folder = None
        self.meta = {}
        self.latest = None

    def find(self, base, filename):
        if not base or not filename:
            return
        file = Path(filename).resolve()
        for path in (base / "Experiments").glob("*/Sessions/experiment.json"):
            if path.is_symlink() or not path.resolve().is_relative_to(base.resolve()):
                continue
            try:
                data = read_json(path)
                UUID(str(data["id"]))
                if data.get("thread"):
                    UUID(str(data["thread"]))
                folder = path.parents[1]
                if str(file) != data.get("source") and file not in (
                    folder / "topology.json",
                    folder / Path(data.get("relative", "topology.json")).name,
                ):
                    continue
                self.folder = folder
                self.meta = data
                self.load_latest()
                return
            except (KeyError, TypeError, OSError, ValueError):
                continue

    def records(self, limit=20, before=None):
        if not self.folder:
            return []
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("每次查询 1 到 100 条记录")
        root = self.folder / "Runs"
        if root.is_symlink():
            raise ValueError("运行目录不可为链接")
        records = []
        for folder in sorted(root.glob("Run_*"), reverse=True):
            if folder.is_symlink() or (before and folder.name >= before):
                continue
            path = folder / "run.json"
            try:
                if path.is_symlink():
                    continue
                r = read_json(path)
                if (
                    not isinstance(r, dict)
                    or r.get("experiment_id") != self.meta["id"]
                    or r.get("id") != folder.name
                ):
                    continue
                if not all(
                    isinstance(r.get(k), str) for k in ("goal", "plan", "message", "started", "state")
                ):
                    continue
                if (
                    r["state"]
                    not in ("running", "paused", "stopping", "completed", "cancelled", "failed")
                    or type(r.get("progress")) is not int
                ):
                    continue
                if not isinstance(r.get("steps", []), list) or not all(
                    isinstance(step, dict)
                    and isinstance(step.get("title"), str)
                    and step.get("status") in ("waiting", "running", "completed", "skipped", "failed")
                    for step in r.get("steps", [])
                ):
                    continue
                r["directory"] = str(folder)
                records.append(r)
                if len(records) == limit:
                    break
            except (OSError, ValueError, TypeError, KeyError):
                continue
        return records

    def load_latest(self):
        records = self.records(1)
        self.latest = records[0] if records else None

    def history(self, active, limit=20, before=None):
        items = []
        for r in self.records(limit, before):
            index = Path(r["directory"]) / "Report" / "LabFlow.html"
            state = (
                r["state"] if r.get("finished") or (active and active["id"] == r["id"]) else "interrupted"
            )
            items.append(
                dict(
                    id=r["id"],
                    goal=r["goal"],
                    state=state,
                    started=r["started"],
                    finished=r.get("finished"),
                    directory=r["directory"],
                    results=r.get("results", []),
                    index=str(index)
                    if r.get("index") == "Report/LabFlow.html"
                    and index.is_file()
                    and index.resolve().is_relative_to(Path(r["directory"]))
                    else None,
                )
            )
        return dict(
            experiment_id=self.meta.get("id"),
            runs=items,
            before=items[-1]["id"] if len(items) == limit else None,
        )

    def commit(self, **changes):
        meta = dict(self.meta, **changes)
        save(self.folder / "Sessions" / "experiment.json", meta)
        self.meta = meta

    def ensure(self, space, layout, filename=None):
        if not space.path:
            raise ValueError("请先选择实验根目录")
        if not self.folder:
            self.find(space.path, filename)
        if not self.folder:
            uid = uuid4().hex
            folder = space.experiment(layout["name"])
            if (
                folder.name in ("", ".", "..", "Manual")
                or folder.parent != space.path / "Experiments"
                or folder.is_symlink()
            ):
                raise ValueError("请换一个实验名称")
            if (
                (folder / "Sessions").exists()
                or (folder / "topology.json").exists()
                or (folder / "Runs").exists()
                or (
                    (folder / "experiment.json").exists()
                    and Path(filename or ".").resolve() != folder / "experiment.json"
                )
            ):
                folder = folder.with_name(folder.name + "-" + uid[:8])
            (folder / "Sessions").mkdir(parents=True, exist_ok=False)
            self.folder = folder
            self.meta = dict(id=uid, created=now(), thread=None)
        for name, text in {
            "AGENTS.md": "通过 agent_handoff 只读检查实验上下文、绑定、接线和运行编号。根据任务自主规划，通过 create_run 提交，交接用 record_checkpoint。所有仪器操作经 LabFlow 设备服务。授权不会跨运行恢复。先读计划、记忆和最近运行摘要，区分实测和推断。",
            "MEMORY.md": "# 已核实的实验事实",
            "Notebook.md": "# 实验记录",
            "Plan.md": "# 实验计划",
        }.items():
            f = self.folder / name
            if not f.exists():
                f.write_text(text + "\n", encoding="utf8")
        if filename and Path(filename).resolve() != self.folder / "topology.json":
            src = Path(filename).resolve()
            self.commit(
                source=str(src), relative=src.name if src.parent == self.folder else "topology.json"
            )
        else:
            self.commit()
        save(self.folder / "topology.json", layout)
        return self.folder

    def reference(self):
        """Only return local, declarative provenance on explicit request."""
        source = self.meta.get("reused_from")
        if not source or not self.folder:
            return None
        path = self.folder / "Sessions" / "reference.json"
        try:
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError("Unexpected link")
            data = read_json(path)
            if not isinstance(data, dict) or any(data.get(k) != v for k, v in source.items()):
                raise ValueError("Reference mismatch")
            return data
        except (ValueError, OSError, TypeError, AttributeError):
            return {"unavailable": True}

    def fork(self, space, graph, name):
        """Create a separate local project. Keep historical inputs inert and traceable."""
        from .evidence import jobs, local, sha
        from .topology import Layout

        if space.run or not isinstance(name, str) or not name.strip() or name.strip() == graph.name:
            raise ValueError("Choose a different experiment name while idle")
        copy = Layout.model_validate(dict(graph.model_dump(), name=name.strip()))
        target = space.experiment(copy.name)
        if target.name.casefold() == "manual" or target.parent.is_symlink() or target.exists():
            raise ValueError("Choose an unused experiment directory")
        prior = self.latest or {}
        reference = dict(
            experiment_id=self.meta.get("id"),
            name=graph.name,
            layout_sha256=graph.revision,
            run_id=prior.get("id"),
            state=prior.get("state"),
            directory=prior.get("directory"),
            results=prior.get("results", []),
            analyses=[],
        )
        if prior:
            root = Path(prior["directory"])
            for job in jobs(prior):
                row = dict(job_id=job["job_id"], kind=job.get("kind"), state=job["state"])
                try:
                    path = local(root, "Analysis/Job_" + job["job_id"] + "/request.json")
                    if sha(path) != job.get("request_sha256"):
                        raise ValueError("Unverified request")
                    request = read_json(path)
                    if any(request[k] != job[k] for k in ("run_id", "experiment_id", "job_id", "kind")):
                        raise ValueError("Mismatched request")
                    row["request_sha256"] = job["request_sha256"]
                    if job["kind"] == "study":
                        row["protocol"] = request["params"]["protocol"]
                except (OSError, ValueError, KeyError, TypeError):
                    row["unverified"] = True
                reference["analyses"].append(row)
        draft = (
            {k: prior[k] for k in ("goal", "plan", "requirements") if k in prior}
            if prior
            else self.meta.get("draft", {})
        )
        if not prior and self.meta.get("reused_from"):
            previous = self.reference()
            if previous and not previous.get("unavailable"):
                reference["analyses"] = previous.get("analyses", [])
                reference["results"] = previous.get("results", [])
                reference["directory"] = previous.get("directory")
                reference["reference_run_id"] = previous.get("reference_run_id", previous.get("run_id"))
        if (
            not isinstance(draft, dict)
            or not isinstance(draft.get("plan", ""), str)
            or len(draft.get("plan", "")) > 6000
        ):
            raise ValueError("Invalid plan")
        fresh = Journal()
        target.mkdir(exist_ok=False)
        (target / "Sessions").mkdir()
        fresh.folder = target
        fresh.meta = dict(
            id=uuid4().hex,
            created=now(),
            thread=None,
            reused_from={
                k: reference[k] for k in ("experiment_id", "name", "layout_sha256", "run_id", "state")
            },
            draft=draft,
        )
        fresh.ensure(space, copy.model_dump())
        save(target / "Sessions" / "reference.json", reference)
        if draft.get("plan"):
            fresh.append("Plan.md", draft["plan"])
        return fresh, copy

    def set_session(self, name, key=None, pending=False):
        if name not in agents.adapters():
            raise ValueError("Unknown agent")
        if name == agents.DEFAULT:
            self.commit(thread=key, pending=pending)
        else:
            sessions = dict(self.meta.get("agent_sessions", {}))
            sessions[name] = dict(thread=key, pending=pending)
            self.commit(agent_sessions=sessions)

    def bind(self, thread, name=agents.DEFAULT):
        key = str(UUID(thread))
        prior, _ = agents.session(self.meta, name)
        if prior and prior != key:
            raise ValueError("已绑定其他会话，请先解除")
        for f in self.folder.parent.glob("*/Sessions/experiment.json"):
            if (
                f.parents[1] != self.folder
                and not f.is_symlink()
                and f.resolve().is_relative_to(self.folder.parent.resolve())
                and agents.session(read_json(f), name)[0] == key
            ):
                raise ValueError("该会话已关联另一实验")
        self.set_session(name, key)
        self.append("Notebook.md", "绑定 " + agents.adapters()[name].label + " " + key)

    def append(self, file, text):
        if file not in ("Notebook.md", "MEMORY.md", "Plan.md") or not text.strip() or len(text) > 6000:
            raise ValueError("无效记录")
        path = self.folder / file
        if path.is_symlink():
            raise ValueError("拒绝写入链接")
        with path.open("a", encoding="utf8") as stream:
            stream.write("\n- " + now() + "  " + text + "\n")

    def snapshot(self, notes=False):
        if not self.folder:
            return {}
        d = dict(
            id=self.meta["id"],
            directory=str(self.folder),
            agent=self.meta.get("agent", agents.DEFAULT),
            agent_sessions={name: agents.session(self.meta, name)[0] for name in agents.adapters()},
            thread=self.meta.get("thread"),
            pending=self.meta.get("pending", False),
            last_run=self.latest,
        )
        if "reused_from" in self.meta:
            d["reused_from"] = self.meta["reused_from"]
            d["reference_file"] = str(self.folder / "Sessions" / "reference.json")
            if notes:
                d["draft"] = self.meta.get("draft", {})
        if notes:
            for name in ("Plan.md", "Notebook.md", "MEMORY.md"):
                f = self.folder / name
                if f.is_file() and not f.is_symlink():
                    with f.open("rb") as stream:
                        stream.seek(max(0, f.stat().st_size - 12000))
                        d[name] = stream.read(12000).decode("utf8", "replace")
        return d


def steps(plan):
    return [
        dict(title=re.sub(r"^\s*(?:[-*]|\d+[.)、])\s*", "", line)[:250], status="waiting")
        for line in plan.splitlines()
        if line.strip()
    ][:60]
