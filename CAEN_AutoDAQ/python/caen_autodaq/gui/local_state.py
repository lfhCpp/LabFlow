"""Private desktop preferences and recoverable declarative edits. No live sessions."""

import hashlib
import math
from pathlib import Path
from uuid import uuid4

from labflow.journal import Journal
from labflow.topology import Layout, read_json
from labflow.workspace import save, settings
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from .wiring_ui import t


def folder(p):
    root = str(p.host.space.path)
    return settings().parent / "Canvas" / hashlib.sha256(root.encode()).hexdigest()[:20]


def view_file(p, path):
    return folder(p) / (
        "View-" + hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()[:24] + ".json"
    )


def view_data(p):
    v = p.view
    c = v.mapToScene(v.viewport().rect().center())
    return dict(
        zoom=v.transform().m11(),
        x=c.x(),
        y=c.y(),
        ports=sorted(p.expanded),
        bundles=sorted(p.open_bundles),
        sides=p.sides.copy(),
    )


def remember_view(p):
    if not p.filename or not p.view.isVisible():
        return
    try:
        dst = view_file(p, p.filename)
        dst.parent.mkdir(parents=True, exist_ok=True)
        save(dst, view_data(p))
    except (ValueError, OSError):
        pass


def read_view(p, path):
    if path:
        try:
            return read_json(view_file(p, path))
        except (OSError, ValueError):
            pass


def restore_view(p, data):
    if not isinstance(data, dict):
        return False
    try:
        z, x, y = (float(data[k]) for k in ("zoom", "x", "y"))
        if not (0.0001 <= z <= 3 and all(math.isfinite(a) and abs(a) <= 60000 for a in (x, y))):
            return False
        nodes = {n.id for n in p.graph.nodes}
        ports = nodes.intersection(data["ports"])
        bundles = set(p.graph.bundles).intersection(data["bundles"])
        sides = {k: v for k, v in data["sides"].items() if k in nodes and v in ("front", "back", None)}
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False
    p.expanded, p.open_bundles, p.sides = ports, bundles, sides
    v = p.view
    v.initial_fit = True
    v.resetTransform()
    v.scale(z, z)
    v.render_graph()
    v.centerOn(x, y)
    if p.graph.nodes and not v.mapToScene(v.viewport().rect()).boundingRect().intersects(
        v.scene().itemsBoundingRect()
    ):
        v.fit()
    return True


def backup(p):
    if not p.dirty:
        return
    try:
        if not p.draft:
            p.draft = folder(p) / ("Draft-" + uuid4().hex + ".json")
        p.draft.parent.mkdir(parents=True, exist_ok=True)
        f = C.QSaveFile(str(p.draft))
        blob = p.graph.model_dump_json().encode()
        if len(blob) > 4000000:
            raise OSError(t("画布超过恢复文件上限", "Canvas exceeds recovery file limit"))
        if not f.open(C.QIODevice.WriteOnly) or f.write(blob) != len(blob) or not f.commit():
            raise OSError(f.errorString())
    except OSError as exc:
        p.note(t("恢复副本写入失败", "Recovery copy failed") + " · " + str(exc))


def retire(p):
    if p.draft:
        try:
            p.draft.unlink(missing_ok=True)
        except OSError as exc:
            p.note(str(exc))
        p.draft = None


def drafts(p):
    try:
        return sorted(
            (
                f
                for f in folder(p).glob("Draft-*.json")
                if f != p.draft and f.is_file() and not f.is_symlink()
            ),
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return []


def recover(p):
    try:
        p.check_edit()
        candidates = []
        for file in drafts(p):
            try:
                data = read_json(file)
                graph = Layout.model_validate(data)
                stamp = C.QDateTime.fromSecsSinceEpoch(int(file.stat().st_mtime)).toString(
                    "yyyy-MM-dd HH:mm:ss"
                )
                candidates.append((file, graph, stamp + "   " + graph.name + "  ·  " + file.stem[-6:]))
            except (ValueError, OSError):
                continue
        if not candidates:
            return p.message(t("没有可恢复的草稿", "No recoverable drafts"))
        labels = [r[2] for r in candidates]
        choice, ok = W.QInputDialog.getItem(
            p,
            t("恢复草稿", "Recover draft"),
            t("恢复为未绑定的新画布，不覆盖原文件", "Open unbound without overwriting the original"),
            labels,
            0,
            False,
        )
        if not ok or not p.discard():
            return
        p.check_edit()
        file, graph, _ = candidates[labels.index(choice)]
        p.load_project(graph, Journal(), None)
        p.draft = file
        p.dirty = True
        p.sync()
    except Exception as exc:
        p.message(exc)
