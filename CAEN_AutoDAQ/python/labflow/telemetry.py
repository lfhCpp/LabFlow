"""Root-local event ledger. Queries never open instruments."""

import json
import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from .workspace import now, root


def location(folder):
    db = Path(folder) / "Monitoring" / "history.sqlite3"
    if db.parent.is_symlink() or any(
        Path(str(db) + s).is_symlink() for s in ("", "-journal", "-wal", "-shm")
    ):
        raise ValueError("Invalid monitoring path")
    return db


def append(folder, kind, device="", **data):
    db = location(folder)
    if not db.parent.parent.is_dir():
        raise ValueError("Monitoring root unavailable")
    db.parent.mkdir(exist_ok=True)
    body = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(body.encode()) > 65536:
        raise ValueError("Event exceeds 64 KiB")
    with closing(sqlite3.connect(db, timeout=2)) as con, con:
        con.execute("PRAGMA trusted_schema=OFF")
        con.execute("BEGIN IMMEDIATE")
        con.execute("CREATE TABLE IF NOT EXISTS meta(id INTEGER PRIMARY KEY, stream TEXT)")
        con.execute("INSERT OR IGNORE INTO meta VALUES(1,?)", (uuid4().hex,))
        con.execute(
            "CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, kind TEXT, device TEXT, body TEXT)"
        )
        con.execute("CREATE INDEX IF NOT EXISTS by_device ON events(device,id)")
        con.execute("CREATE INDEX IF NOT EXISTS by_kind ON events(kind,id)")
        con.execute(
            "INSERT INTO events(at,kind,device,body) VALUES(?,?,?,?)", (now(), kind, device, body)
        )


def notify(folder, kind, **data):
    try:
        append(folder, kind, **data)
    except Exception:
        logging.getLogger(__name__).exception("Unable to journal %s", kind)


def _sparse(data, previous):
    """Keep a complete row if the identity, field set or list structure changed."""
    if any(
        data.get(k) != previous.get(k) for k in ("instrument", "serial", "origin", "units", "meaning")
    ):
        return data
    values, old = data.get("values"), previous.get("values")
    if not isinstance(values, dict) or not isinstance(old, dict) or values.keys() != old.keys():
        return data
    delta = {k: v for k, v in values.items() if v != old[k]}
    if "channels" in delta:
        rows, prior = values["channels"], old["channels"]
        if not isinstance(rows, list) or not isinstance(prior, list) or len(rows) != len(prior):
            return data
        if not all(
            isinstance(a, dict)
            and isinstance(b, dict)
            and a.keys() == b.keys()
            and "channel" in a
            and a["channel"] == b["channel"]
            for a, b in zip(rows, prior, strict=True)
        ):
            return data
        delta["channels"] = [
            dict(channel=a["channel"], **{k: v for k, v in a.items() if v != b[k]})
            for a, b in zip(rows, prior, strict=True)
            if a != b
        ]
    return dict(data, values=delta, partial=True)


def _page(
    folder,
    cursor="",
    device="",
    limit=20,
    events_only=False,
    run_id="",
    tail=False,
    interrupt=False,
    scope=None,
    changes=False,
):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    db = location(folder)
    if not db.exists():
        if cursor or run_id:
            raise ValueError("No matching history")
        return dict(cursor="", events=[], more=False)
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        con.execute("PRAGMA trusted_schema=OFF")
        con.execute("BEGIN")
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='events'").fetchone():
            if cursor or run_id:
                raise ValueError("History unavailable")
            return dict(cursor="", events=[], more=False)
        stream = con.execute("SELECT stream FROM meta WHERE id=1").fetchone()[0]
        high = con.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
        start = 0
        if cursor:
            token, seq = cursor.split(":")
            start = int(seq)
            if token != stream or not 0 <= start <= high:
                raise ValueError("Cursor not valid in this workspace")
        where = ["id>?"]
        args = [start]
        if run_id:
            edges = dict(
                con.execute(
                    "SELECT kind,id FROM events WHERE kind IN ('run_started','run_finished') AND json_extract(body,'$.run_id')=?",
                    (run_id,),
                )
            )
            if "run_started" not in edges:
                raise ValueError("Unknown run in monitoring history")
            where.append("id BETWEEN ? AND ?")
            args.extend([edges["run_started"], edges.get("run_finished", high)])
        if interrupt:
            # Surface the earliest pending alarm even behind a large backlog.
            alarm = con.execute(
                "SELECT id,at,kind,device,body FROM events WHERE id>? AND kind IN ("
                + ",".join("?" for _ in ALERT_KINDS)
                + ") ORDER BY id LIMIT 1",
                [start, *ALERT_KINDS],
            ).fetchone()
            if alarm:
                idx, at, kind, key, raw = alarm
                return dict(
                    cursor=f"{stream}:{idx}",
                    events=[dict(id=idx, at=at, kind=kind, device=key, data=json.loads(raw))],
                    more=idx < high,
                )
        if scope is not None:
            # Include run-wide events and all safety signals, even for unbound devices.
            ids = sorted(scope | {""})
            where.append(
                "(device IN (SELECT value FROM json_each(?)) OR kind IN ("
                + ",".join("?" for _ in ALERT_KINDS)
                + "))"
            )
            args.extend([json.dumps(ids), *ALERT_KINDS])
        elif device:
            where.append("device=?")
            args.append(device)
        if changes:
            where.append("kind != 'heartbeat'")
        if events_only:
            where.append("kind NOT IN ('sample','changed','heartbeat')")
        rows = []
        more = False
        if not tail:
            sql = (
                "SELECT id,at,kind,device,body FROM events WHERE "
                + " AND ".join(where)
                + " ORDER BY id LIMIT ?"
            )
            size = 0
            for idx, at, kind, key, raw in con.execute(sql, [*args, limit + 1]):
                cost = len(raw.encode()) + len(key.encode()) + 128
                if len(rows) >= limit or (size + cost > (10000 if changes else 65536) and rows):
                    more = True
                    break
                data = json.loads(raw)
                if changes and kind == "changed":
                    prior = con.execute(
                        "SELECT kind,body FROM events WHERE device=? AND id<? "
                        "AND kind IN ('connected','disconnected','sample','changed','heartbeat','monitor_failed') "
                        "ORDER BY id DESC LIMIT 1",
                        (key, idx),
                    ).fetchone()
                    if prior and prior[0] in ("sample", "changed", "heartbeat"):
                        data = _sparse(data, json.loads(prior[1]))
                rows.append(dict(id=idx, at=at, kind=kind, device=key, data=data))
                size += cost
        return dict(cursor=stream + ":" + str(rows[-1]["id"] if more else high), events=rows, more=more)


def history(
    cursor="",
    device="",
    limit=20,
    events_only=False,
    run_id="",
    timeout_s=0,
    *,
    scope=None,
    changes=False,
):
    folder = root()
    if not folder or not folder.is_dir():
        raise ValueError("Select an experiment root first")
    if type(timeout_s) is not int or not 0 <= timeout_s <= 60:
        raise ValueError("timeout_s must be 0..60")
    deadline = time.monotonic() + timeout_s
    while True:
        if root() != folder:
            raise ValueError("Experiment root changed")
        page = _page(folder, cursor, device, limit, events_only, run_id, scope=scope, changes=changes)
        left = deadline - time.monotonic()
        if page["events"] or left <= 0:
            return page
        cursor = page["cursor"]
        time.sleep(min(0.4, left))


def summary(scope=None):
    from caen_autodaq.devices.client import status

    from .assisted import digest
    from .devices import catalog

    folder, models, profiles, errors = catalog(scope)
    # Take the cursor first. A concurrent change may appear twice but cannot be missed.
    history_error = None
    try:
        cursor = _page(folder, tail=True)["cursor"]
    except (ValueError, OSError, sqlite3.Error) as exc:
        history_error = type(exc).__name__
        cursor = None
    service = status()
    out = {}
    for key, p in profiles.items():
        m = models[p.instrument]
        spec = m.monitor
        row = out[key] = dict(
            instrument=m.id,
            serial=p.serial,
            state="disconnected",
            source=spec.source if spec else "undeclared",
        )
        link = service["links"].get(key)
        if not link:
            continue
        if link["root"] != str(folder) or link["fingerprint"] != digest(
            dict(profile=p.model_dump(), model=m.model_dump())
        ):
            row["state"] = "profile_changed"
            continue
        row.update(
            state=link["state"],
            monitor=link.get("monitor", {}),
            output=link.get("output"),
            alert=link.get("alert"),
        )
        if link["state"] != "ready" or not spec:
            continue
        if spec.source == "acquisition":
            continue
        snap = link.get("observation") or {}
        if snap.get("identity") and snap["identity"] == link["identity"]:
            from datetime import UTC, datetime

            row["at"] = snap["at"]
            age = (datetime.now(UTC) - datetime.fromisoformat(snap["at"])).total_seconds()
            if spec.ttl_s and 0 <= age <= spec.ttl_s:
                row.update(
                    values=snap["settings"], units=spec.units, meaning=spec.meaning, origin=snap["origin"]
                )
            else:
                row["stale"] = True
                row["monitor"] = dict(row["monitor"], alarm=None)
    board = service.get("caen", {})
    acq = {
        k: board[k]
        for k in ("connected", "active", "stage", "events", "event_unit", "seconds", "needs_reconnect")
        if k in board
    }
    if board.get("connected"):
        acq["serial"] = board["board"]["serial"]
    if scope is not None and not any(m.role == "dt5740" for m in models.values()):
        acq = {k: v for k, v in acq.items() if k in ("active", "needs_reconnect")}
    return dict(
        emergency=service.get("emergency"),
        scan=service.get("scan"),
        supervised_outputs={
            k: {
                field: v["output"].get(field)
                for field in ("id", "phase", "channel", "step", "target_v", "remaining_s", "last_warning")
            }
            for k, v in service["links"].items()
            if v["root"] == str(folder)
            and v.get("output")
            and v["output"].get("phase") != "off"
            and not out.get(k, {}).get("output")
        },
        cursor=cursor,
        devices=out,
        alerts={
            k: v["alert"]
            for k, v in service["links"].items()
            if v.get("alert") and v["root"] == str(folder)
        },
        acquisition=acq,
        service_running=service["running"],
        protocol=service.get("protocol"),
        errors=errors,
        guarded=bool(service.get("guard_error") or service.get("unconfirmed")),
        history_error=history_error or service.get("history_error"),
    )


ALERT_KINDS = ("protection", "alarm", "monitor_failed", "current_warning", "output_failed")


def wait(cursor="", timeout_s=20, device="", include_changes=False, condition=None, *, scope=None):
    """Local wait only. Never probe devices, run user expressions, or send commands."""
    from caen_autodaq.devices.client import status

    folder = root()
    if not folder or not folder.is_dir() or type(timeout_s) is not int or not 0 <= timeout_s <= 60:
        raise ValueError("Select workspace and timeout 0..60 seconds")
    kind = None
    if condition is not None:
        if not isinstance(condition, dict):
            raise ValueError("Condition must be an object")
        kind = condition.get("state")
        if kind in ("stable", "off"):
            if (
                set(condition) - {"step"} != {"state", "output_id"}
                or (
                    "step" in condition
                    and (kind != "stable" or type(condition["step"]) is not int or condition["step"] < 0)
                )
                or not device
                or not isinstance(condition["output_id"], str)
                or not condition["output_id"]
            ):
                raise ValueError("Supply device and output_id")
        elif kind == "events":
            if (
                set(condition) != {"state", "minimum"}
                or type(condition["minimum"]) is not int
                or condition["minimum"] < 1
            ):
                raise ValueError("Specify a positive acquisition count")
        elif condition != {"state": "alert"}:
            raise ValueError("Unknown wait condition")
    deadline = time.monotonic() + timeout_s
    while True:
        if root() != folder:
            raise ValueError("Workspace changed")
        page = _page(
            folder,
            cursor,
            device,
            20,
            not include_changes,
            interrupt=True,
            scope=scope,
            changes=scope is not None,
        )
        if any(e["kind"] in ALERT_KINDS for e in page["events"]):
            return dict(page, reason="alert", matched=False)
        if not kind and page["events"]:
            return dict(page, reason="event")
        cursor = page["cursor"]
        if kind:
            svc = status()
            links = {k: v for k, v in svc["links"].items() if v["root"] == str(folder)}
            if svc.get("emergency", {}).get("latched") and kind != "off":
                return dict(page, matched=False, reason="emergency_stop", emergency=svc["emergency"])
            alerts = {k: v["alert"] for k, v in links.items() if v.get("alert")}
            if alerts or svc.get("guard_error") or svc.get("unconfirmed") or svc.get("history_error"):
                return dict(page, matched=False, reason="alert", alerts=alerts)
            if kind in ("stable", "off"):
                link = links.get(device, {})
                row = link.get("output") or {}
                if row.get("id") != condition["output_id"] or row.get("phase") == "unknown":
                    return dict(page, matched=False, reason="output_unavailable")
                if row["phase"] == "off":
                    return dict(page, matched=kind == "off", reason="off", output=row)
                if kind == "stable" and row.get("step", 0) > condition.get("step", 0):
                    return dict(page, matched=False, reason="step_changed", output=row)
                if (
                    row["phase"] == "stable"
                    and kind == "stable"
                    and row.get("step", 0) == condition.get("step", 0)
                ):
                    from .panels import current_observation

                    if current_observation(link):
                        return dict(page, matched=True, reason="stable", output=row)
            elif kind == "events":
                board = svc["caen"]
                if device and (
                    links.get(device, {}).get("driver") != "dt5740"
                    or links[device]["serial"] != str((board.get("board") or {}).get("serial"))
                ):
                    return dict(page, matched=False, reason="device_unavailable")
                count = board.get("events", 0)
                if (
                    not board.get("connected")
                    or board.get("needs_reconnect")
                    or board.get("stage") == "failed"
                ):
                    return dict(page, matched=False, reason="board_unavailable")
                if count >= condition["minimum"] or not board.get("active"):
                    return dict(
                        page,
                        matched=count >= condition["minimum"],
                        reason="events" if count >= condition["minimum"] else "stopped",
                        count=count,
                        unit=board.get("event_unit"),
                    )
        left = deadline - time.monotonic()
        if left <= 0:
            return dict(page, matched=False, reason="timeout")
        if not page["more"]:
            time.sleep(min(0.35, left))
