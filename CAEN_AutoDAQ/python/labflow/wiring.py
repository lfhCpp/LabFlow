"""Declarative cable operations. No devices, file paths or acquisition commands."""

import csv
import io
import re
from uuid import uuid4

from .topology import Cable


def banks(model):
    if model.port_groups:
        return model.port_groups
    parts = {}
    for port in model.ports:
        match = re.fullmatch(r"([a-zA-Z_-]+)([0-9]+)", port.name)
        if match:
            parts.setdefault((match[1], port.direction, port.signal), []).append(
                (int(match[2]), port.name)
            )
    return {
        prefix: [label for _, label in sorted(pins)]
        for (prefix, _, _), pins in parts.items()
        if len(pins) > 1 and sum(k[0] == prefix for k in parts) == 1
    }


def select(model, value):
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        match = re.fullmatch(r"([\w-]+)(?:\[(\d+):(\d+)\])?", value)
        if match and match[1] in banks(model):
            labels = banks(model)[match[1]]
            if match[2] is None:
                return labels
            a, b = int(match[2]), int(match[3])
            if 0 <= a < b <= len(labels):
                return labels[a:b]
    raise ValueError("Use a port list or bank[start:stop] within range")


COLUMNS = ["output", "input", "logical", "excluded"]


def csv_rows(value):
    if not isinstance(value, str) or len(value.encode()) > 128000:
        raise ValueError("CSV exceeds 128000 bytes")
    rows = csv.reader(io.StringIO(value.removeprefix("\ufeff")), strict=True)
    if next(rows, None) != COLUMNS:
        raise ValueError(",".join(COLUMNS))
    result = []
    for i, row in enumerate(rows, 2):
        if len(row) != 4 or row[3] not in ("0", "1", ""):
            raise ValueError(f"Invalid CSV row {i}")
        result.append(dict(output=row[0], input=row[1], logical=row[2] or None, excluded=row[3] == "1"))
    return result


def export_rows(rows):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow(
            [row["output"], row["input"], row.get("logical") or "", int(row.get("excluded", False))]
        )
    return buf.getvalue()


def replace_bundle(
    graph,
    data,
    uid,
    *,
    source,
    target,
    id=None,
    name="",
    outputs=None,
    inputs=None,
    reverse=False,
    logical_start=None,
    rows=None,
    csv_text=None,
):
    a, b = (graph.catalog[graph.node(k).kind] for k in (source, target))
    previous = []
    if id is not None:
        previous = graph.bundles.get(id)
        if not previous:
            raise ValueError("Unknown bundle")
        uid = id
    if csv_text is not None:
        if rows is not None:
            raise ValueError("Choose rows or CSV")
        rows = csv_rows(csv_text)
    if rows is None:
        left, right = select(a, outputs), select(b, inputs)
        if len(left) != len(right) or type(reverse) is not bool:
            raise ValueError("Check port counts and order")
        if logical_start is not None and (type(logical_start) is not int or logical_start < 0):
            raise ValueError("Use a nonnegative logical_start")
        rows = [
            dict(output=x, input=y, logical=str(logical_start + i) if logical_start is not None else None)
            for i, (x, y) in enumerate(zip(left, right[::-1] if reverse else right, strict=True))
        ]
    elif outputs is not None or inputs is not None or reverse or logical_start is not None:
        raise ValueError("Use either ordered groups or explicit mapping")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        raise ValueError("A bundle needs 1–128 channels")
    data["cables"] = [w for w in data["cables"] if w.get("bundle") != uid]
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) - {*COLUMNS, "note"}:
            raise ValueError("Invalid channel mapping")
        key = previous[i].id if i < len(previous) else uuid4().hex[:12]
        if i < len(previous) and "note" not in row:
            row = dict(row, note=previous[i].note)
        data["cables"].append(
            Cable(id=key, bundle=uid, name=name, source=source, target=target, **row).model_dump()
        )
    return uid


def overview(graph):
    warnings = graph.warnings
    return dict(
        groups=[g.model_dump() for g in graph.groups],
        relations=[r.model_dump() for r in graph.relations],
        bundles=[
            dict(
                id=k,
                name=rows[0].name,
                source=rows[0].source,
                target=rows[0].target,
                count=len(rows),
                warning_count=sum(w.id in warnings for w in rows),
                mapped=sum(w.logical is not None for w in rows),
                excluded=sum(w.excluded for w in rows),
            )
            for k, rows in graph.bundles.items()
        ],
    )


def mapping(graph, node="", bundle="", logical="", offset=0, limit=32):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("offset >= 0, limit 1..64")
    if bundle and bundle not in graph.bundles:
        raise ValueError("Unknown bundle")
    rows = [
        w
        for w in graph.cables
        if (not node or node in (w.source, w.target))
        and (not bundle or w.bundle == bundle)
        and (not logical or w.logical == logical)
    ]
    warnings = graph.warnings
    page = rows[offset : offset + limit]
    result = dict(
        total=len(rows),
        next_offset=offset + limit if offset + limit < len(rows) else None,
        rows=[dict(**w.model_dump(), warnings=warnings.get(w.id, [])) for w in page],
    )
    if node:
        m = graph.catalog[graph.node(node).kind]
        result.update(port_groups=banks(m), ports=[p.name for p in m.ports])
    if not node and not bundle and not logical:
        result.update(overview(graph))
    return result


EDITABLE = (
    "add",
    "wire",
    "update",
    "remove",
    "title",
    "parameters",
    "context",
    "group",
    "bundle",
    "relation",
)


def edits(graph, operation, params, installed):
    """One review + one undo even for several declarative changes."""
    if operation == "batch":
        if (
            set(params) != {"steps"}
            or not isinstance(params["steps"], list)
            or not 1 <= len(params["steps"]) <= 64
        ):
            raise ValueError("Provide 1–64 canvas edits")
        steps = params["steps"]
    else:
        steps = [dict(operation=operation, params=params)]
    ids = []
    for step in steps:
        if (
            not isinstance(step, dict)
            or set(step) != {"operation", "params"}
            or step["operation"] not in EDITABLE
            or not isinstance(step["params"], dict)
        ):
            raise ValueError("Unsupported canvas edit")
        graph, key = graph.edit(step["operation"], installed=installed, **step["params"])
        ids.append(key)
    return graph, ids
