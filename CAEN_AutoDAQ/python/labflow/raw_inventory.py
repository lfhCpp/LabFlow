"""Inventory closed acquisition files. Never open an active acquisition for repair."""

import hashlib
import json
import os
import threading
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path

from .workspace import now, save


def _stamp(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def listing(root):
    raw = root / "Raw"
    if raw.is_symlink() or not raw.is_dir():
        raise ValueError("原始数据目录缺失或为链接")
    entries = {}

    def fail(exc):
        raise exc

    for directory, dirs, files in os.walk(raw, onerror=fail):
        for name in dirs + files:
            item = Path(directory) / name
            if item.is_symlink():
                raise ValueError("Raw 内含链接，未跟随 " + str(item.relative_to(raw)))
        for name in files:
            item = Path(directory) / name
            if not item.is_file() or not item.resolve().is_relative_to(raw.resolve()):
                raise ValueError("无效原始文件 " + name)
            entries[item.relative_to(root).as_posix()] = _stamp(item.stat())
    return entries


def _hash(path, cancel=None):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(4 * 1024 * 1024):
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            h.update(chunk)
    return h.hexdigest()


def _archive(path, cancel):
    import h5py
    from caen_autodaq.storage import inspect
    from caen_autodaq.storage.integrity import check_seal

    with h5py.File(path, "r") as f:
        if f.attrs.get("schema") != "caen-autodaq-1":
            return dict(kind="external_hdf5")
        seal = check_seal(f, cancel=cancel)
    info = inspect(path)
    meta = info["metadata"]
    summary = info.get("run_summary", {})
    out = dict(
        kind="labflow",
        integrity=seal,
        operation=summary.get("operation"),
        rows=info["rows"],
        packets=info["packets"],
        state=info["state"],
        traces=info["traces"],
        source=meta.get("format"),
        source_state=meta.get("source_state"),
        raw_events=summary.get("events"),
        event_unit=summary.get("event_unit"),
        stop_reason=summary.get("stop_reason"),
        stop_confirmed=summary.get("stop_confirmed"),
        partial=bool(summary.get("partial")),
        target_reached=summary.get("target_reached"),
        topology_sha256=meta.get("topology_sha256"),
    )
    issues = []
    if (
        info["state"] != "closed"
        or meta.get("source_state", "closed") != "closed"
        or summary.get("partial")
    ):
        issues.append("归档未完整关闭")
    if summary.get("error") or summary.get("target_reached") is False:
        issues.append("采集异常或未达到原始目标")
    if (
        summary.get("rows", info["rows"]) != info["rows"]
        or summary.get("packets", info["packets"]) != info["packets"]
    ):
        issues.append("采集计数与提交记录不一致")
    if (
        "acquisition_config" in meta
        and not meta.get("redecoded_from")
        and (not summary.get("started") or not summary.get("stop_confirmed"))
    ):
        issues.append("缺少采集启动或停止确认")
    if summary.get("counter_breaks"):
        out["counter_breaks"] = summary["counter_breaks"]
    if issues:
        out["issues"] = issues
    return out


def _capture_log(path):
    last = None
    with path.open(encoding="utf8") as stream:
        for line in stream:
            if line.strip():
                last = json.loads(line)
    if not isinstance(last, dict):
        raise ValueError("缺少操作日志")
    if path.name == "audit.jsonl":
        state = last.get("status")
        return dict(
            kind="instrument_log",
            last_operation=state,
            issues=[] if state == "complete" else ["仪器操作缺少完成记录"],
        )
    op = last.get("operation")
    out = dict(kind="instrument_log", last_operation=op)
    if path.parent.name.startswith("run_"):
        if op != "finished" or last.get("error") or not last.get("stop_confirmed"):
            out["issues"] = ["采集日志未确认正常停止"]
        if not (path.parent / "experiment.h5").is_file():
            out["issues"] = ["采集日志对应的波形文件缺失"]
    return out


def scan(root, stamp, cancel, cache, notify):
    files = []
    issues = []
    for index, (name, identity) in enumerate(sorted(stamp.items())):
        if cancel.is_set():
            raise CancelledError()
        notify(index, len(stamp), name)
        path = root / name
        if (
            path.is_symlink()
            or not path.resolve().is_relative_to((root / "Raw").resolve())
            or _stamp(path.stat()) != identity
        ):
            raise RuntimeError("检查期间原始文件发生变化")
        if (
            name in cache
            and cache[name][0] == identity
            and path.name not in ("operations.jsonl", "audit.jsonl")
        ):
            item = cache[name][1]
        else:
            item = dict(file=name, bytes=identity[2], sha256=_hash(path, cancel), kind="file")
            try:
                if path.suffix.lower() in (".h5", ".hdf5"):
                    item.update(_archive(path, cancel))
                elif path.name in ("audit.jsonl", "operations.jsonl"):
                    item.update(_capture_log(path))
            except (OSError, ValueError, TypeError, RuntimeError, KeyError, IndexError) as exc:
                item["issues"] = ["文件信息无法核实 · " + str(exc)[:200]]
        for issue in item.get("issues", []):
            issues.append(dict(file=name, reason=issue))
        files.append(item)
    digests = {row["file"]: row["sha256"] for row in files}
    for item in files:
        if item.get("topology_sha256") and item.get("operation") != "redecode":
            name = str(Path(item["file"]).with_name("experiment.json"))
            if digests.get(name) != item["topology_sha256"]:
                issues.append(dict(file=item["file"], reason="采集时接线快照缺失或不符"))
    if listing(root) != stamp:
        raise RuntimeError("检查期间原始文件发生变化")
    return dict(files=files, issues=issues, bytes=sum(x["bytes"] for x in files))


def inventory(record):
    from .evidence import local

    root = Path(record["directory"])
    ref = record.get("raw_inventory")
    if not ref or ref.get("incomplete"):
        return None
    path = local(root, "Metadata/raw.json")
    if _hash(path) != ref["sha256"]:
        raise ValueError("原始文件清单已改变")
    saved = json.loads(path.read_text(encoding="utf8"))
    if saved["run_id"] != record["id"] or saved["experiment_id"] != record["experiment_id"]:
        raise ValueError("原始文件清单归属不符")
    return saved


def verify_raw(record):
    from caen_autodaq.storage import verify

    root = Path(record["directory"])
    saved = inventory(record)
    if saved is None:
        return dict(indexed=False, reason="旧记录或未完成清单核验")
    stamp = listing(root)
    if sorted(stamp) != sorted(x["file"] for x in saved["files"]):
        raise ValueError("Raw 中的文件清单已变化")
    results = []
    for entry in saved["files"]:
        name = entry["file"]
        if entry["bytes"] != stamp[name][2] or entry["sha256"] != _hash(root / name):
            raise ValueError("原始文件内容变化 · " + name)
        if entry["kind"] == "labflow" and not entry.get("issues"):
            info = verify(root / name)
            results.append(
                dict(file=name, integrity=info["integrity"], rows=info["rows"], packets=info["packets"])
            )
    if stamp != listing(root):
        raise RuntimeError("原始文件在检查期间有变化")
    return dict(
        indexed=True, files=len(stamp), bytes=saved["bytes"], archives=results, issues=saved["issues"]
    )


class RawTracker:
    """One reader per desktop. Invalidate on run switch or observed file changes."""

    def __init__(self):
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="labflow-raw")
        self.job = None
        self.cancel = threading.Event()
        self.uid = None
        self.stamp = None
        self.cache = {}
        self.payload = None
        self.due = 0
        self.progress = {}

    def reset(self, uid=None):
        self.cancel.set()
        self.uid = uid
        self.stamp = None
        self.payload = None
        self.cache = {}
        self.job = None
        self.progress = {}
        self.due = 0

    def close(self):
        self.reset()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def poll(self, run, idle, force=False):
        uid = run["id"] if run else None
        if uid != self.uid:
            self.reset(uid)
        if not run:
            return
        if not idle:
            if self.job:
                self.cancel.set()
                self.job = self.stamp = self.payload = None
            self.due = 0
            self.progress = dict(state="waiting")
            return
        root = Path(run["directory"])
        if self.job:
            if not self.job.done():
                return
            job, self.job = self.job, None
            try:
                self.payload = job.result()
                self.cache = {
                    row["file"]: (self.stamp[row["file"]], row) for row in self.payload["files"]
                }
            except Exception as exc:
                self.stamp = None
                self.progress = dict(state="error", error=str(exc))
                self.due = time.monotonic() + 5
                return
        elif not force and time.monotonic() < self.due:
            return
        self.due = time.monotonic() + 4
        try:
            stamp = listing(root)
        except (OSError, ValueError) as exc:
            self.progress = dict(state="error", error=str(exc))
            self.stamp = self.payload = None
            return
        if stamp != self.stamp:
            self.stamp = stamp
            self.payload = None
            if stamp:
                self.cancel = threading.Event()
                token = self.cancel

                def notify(done, total, file):
                    if self.cancel is token and not token.is_set():
                        self.progress = dict(state="checking", done=done, total=total, file=file)

                notify(0, len(stamp), "")
                self.job = self.pool.submit(scan, root, stamp, token, self.cache, notify)
                return
            self.payload = dict(files=[], issues=[], bytes=0)
        self.progress = dict(
            state="ready",
            files=len(stamp),
            bytes=self.payload["bytes"],
            issues=self.payload["issues"][:15],
        )

    def page(self, record, offset=0, limit=40):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("无效分页范围")
        if record.get("finished"):
            raw = inventory(record)
            state = "sealed" if raw else "unindexed"
        elif self.uid == record["id"]:
            state = self.progress.get("state", "pending")
            raw = self.payload if state == "ready" else None
        else:
            state = "interrupted"
            raw = None
        items = raw["files"] if raw else []
        return dict(
            run_id=record["id"],
            directory=record["directory"],
            state=state,
            entries=items[offset : offset + limit],
            total=len(items) if raw else None,
            next_offset=offset + limit if offset + limit < len(items) else None,
            issues=raw["issues"][:50] if raw else [],
            error=self.progress.get("error") if state == "error" else None,
        )

    def seal(self, run, completed):
        self.poll(run, True, True)
        if self.progress.get("state") != "ready":
            if completed:
                raise RuntimeError(self.progress.get("error", "原始文件清单核验中，请稍后重试"))
            return dict(incomplete=True, reason="原始文件未完成核验")
        if completed and self.payload["issues"]:
            raise ValueError("存在未完成或损坏的采集，请核对后按实际情况结束记录")
        root = Path(run["directory"])
        path = root / "Metadata" / "raw.json"
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError("无效原始清单路径")
        save(
            path,
            dict(
                version=1,
                run_id=run["id"],
                experiment_id=run["experiment_id"],
                created=now(),
                **self.payload,
            ),
        )
        return dict(sha256=_hash(path), files=len(self.payload["files"]), bytes=self.payload["bytes"])
