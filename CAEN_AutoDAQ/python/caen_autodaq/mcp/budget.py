"""Bound compact replies without repeating actions or silently dropping data."""

import inspect
import json
import tempfile
import threading
import time
from collections import OrderedDict
from contextvars import ContextVar
from functools import wraps
from uuid import uuid4

from labflow.workspace import root

BUDGET = 24 * 1024
MAX_BYTES = 16 * 1024 * 1024
CLI = ContextVar("cli", default=False)
_lock = threading.Lock()
_pages = OrderedDict()


def _expire():
    now = time.monotonic()
    while _pages and next(iter(_pages.values()))[0] <= now:
        _pages.popitem(last=False)


def result_page(result_id: str, offset: int = 0, count: int = 1500) -> dict:
    """Slice the original compact JSON by character offset. Never repeats an instrument action."""
    if offset < 0 or not 1 <= count <= 1500:
        raise ValueError("offset >= 0, count 1..1500")
    with _lock:
        _expire()
        item = _pages.get(result_id)
    if not item or item[1] != root():
        raise ValueError(
            "Result expired, evicted or workspace changed. Check state and logs. Never retry writes."
        )
    raw = item[2]
    if offset >= len(raw):
        raise ValueError("Offset outside result")
    end = min(offset + count, len(raw))
    return dict(
        result_id=result_id,
        offset=offset,
        json_text=raw[offset:end],
        next_offset=end if end < len(raw) else None,
    )


def bounded(data):
    if not isinstance(data, dict):
        return data
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    size = len(raw.encode())
    formatted = size
    if size <= BUDGET and not CLI.get():
        formatted = len(json.dumps(data, ensure_ascii=False, indent=2).encode())
    if formatted <= BUDGET:
        return data
    note = dict(
        oversize=True,
        bytes=size,
        checked_bytes=formatted,
        budget_bytes=BUDGET,
        notice="Incomplete reply. Inspect the full result before proceeding. Do not repeat actions.",
    )
    for key in (
        "reason",
        "matched",
        "state",
        "status",
        "run_id",
        "revision",
        "output_id",
        "history_error",
        "guarded",
        "error",
    ):
        if key in data and len(str(data[key])) <= 256:
            note[key] = data[key]
    state = data.get("state") if isinstance(data.get("state"), dict) else data
    if isinstance(state.get("alerts"), dict) and state["alerts"]:
        note["alert_count"] = len(state["alerts"])
        note["alert_devices"] = [str(k)[:64] for k in list(state["alerts"])[:10]]
    if isinstance(state.get("supervised_outputs"), dict) and state["supervised_outputs"]:
        note["supervised_output_count"] = len(state["supervised_outputs"])
    if isinstance(data.get("events"), list):
        from labflow.telemetry import ALERT_KINDS

        note["alarm_events"] = [
            dict(device=str(e.get("device", ""))[:64], kind=e["kind"])
            for e in data["events"]
            if isinstance(e, dict) and e.get("kind") in ALERT_KINDS
        ][:10]
    if CLI.get():
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix="LabFlow-result-", suffix=".json", delete=False
        ) as f:
            f.write(raw)
            return dict(note, local_json=f.name)
    if size > MAX_BYTES:
        return dict(
            note,
            available=False,
            notice="Over 16 MiB. Use smaller read windows or local files. Do not repeat actions.",
        )
    uid = uuid4().hex
    with _lock:
        _expire()
        while len(_pages) >= 16 or sum(v[3] for v in _pages.values()) + size > MAX_BYTES:
            _pages.popitem(last=False)
        _pages[uid] = time.monotonic() + 300, root(), raw, size
    return dict(
        note,
        operation="result_page",
        params=dict(result_id=uid, offset=0),
        characters=len(raw),
        ttl_s=300,
    )


def limit_reply(fn):
    @wraps(fn)
    def sync(*args, **kw):
        return bounded(fn(*args, **kw))

    @wraps(fn)
    async def asynchronous(*args, **kw):
        return bounded(await fn(*args, **kw))

    return asynchronous if inspect.iscoroutinefunction(fn) else sync
