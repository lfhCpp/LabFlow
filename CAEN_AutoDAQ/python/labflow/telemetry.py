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


def _page(folder, cursor="", device="", limit=20, events_only=False, run_id="", tail=False):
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
        if device:
            where.append("device=?")
            args.append(device)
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
                if len(rows) >= limit or (size + len(raw) > 65536 and rows):
                    more = True
                    break
                rows.append(dict(id=idx, at=at, kind=kind, device=key, data=json.loads(raw)))
                size += len(raw)
        return dict(cursor=stream + ":" + str(rows[-1]["id"] if more else high), events=rows, more=more)


def history(cursor="", device="", limit=20, events_only=False, run_id="", timeout_s=0):
    folder = root()
    if not folder or not folder.is_dir():
        raise ValueError("Select an experiment root first")
    if type(timeout_s) is not int or not 0 <= timeout_s <= 60:
        raise ValueError("timeout_s must be 0..60")
    deadline = time.monotonic() + timeout_s
    while True:
        if root() != folder:
            raise ValueError("Experiment root changed")
        page = _page(folder, cursor, device, limit, events_only, run_id)
        left = deadline - time.monotonic()
        if page["events"] or left <= 0:
            return page
        cursor = page["cursor"]
        time.sleep(min(0.4, left))


def summary():
    from caen_autodaq.devices.client import status

    from .assisted import digest
    from .devices import catalog

    folder, models, profiles, errors = catalog()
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
        row.update(state=link["state"], monitor=link.get("monitor", {}))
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
    return dict(
        cursor=cursor,
        devices=out,
        acquisition=acq,
        service_running=service["running"],
        protocol=service.get("protocol"),
        errors=errors,
        guarded=bool(service.get("guard_error") or service.get("unconfirmed")),
        history_error=history_error or service.get("history_error"),
    )
