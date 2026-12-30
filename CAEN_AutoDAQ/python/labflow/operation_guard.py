"""Durable record of a pending write. A restarted service cannot infer its outcome."""

import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .workspace import now


def location():
    return Path.home() / "LabFlow" / "DeviceSafety"


def _folder():
    folder = location()
    folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    st = folder.stat()
    if folder.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise PermissionError("设备状态目录权限异常")
    return folder


def _sync(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _file(family, serial):
    key = hashlib.sha256(json.dumps([family, str(serial)]).encode()).hexdigest()
    return location() / ("Pending-" + key + ".json")


def require_clear(family, serial):
    if os.path.lexists(_file(family, serial)):
        raise PermissionError("同一仪器有未结束操作，请核对现场与任务菜单中的设备状态")


def _write(f, doc):
    f.write(json.dumps(doc, ensure_ascii=False, allow_nan=False).encode())
    f.flush()
    os.fsync(f.fileno())


@contextmanager
def protect(family, serial, action, directory):
    """Call confirmed only after the original stop/readback succeeds."""
    folder = _folder()
    path = _file(family, serial)
    uid = uuid4().hex
    stage = folder / (uid + ".tmp")
    doc = dict(
        id=uid, family=family, serial=str(serial), action=action, created=now(), directory=str(directory)
    )
    with stage.open("xb") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _write(f, doc)
            try:
                os.link(stage, path)
            except FileExistsError as exc:
                raise PermissionError("同一仪器仍有待核对操作") from exc
        finally:
            stage.unlink(missing_ok=True)
        _sync(folder)

        def confirmed():
            if not os.path.samestat(os.fstat(f.fileno()), path.lstat()):
                raise RuntimeError("设备状态文件已变化")
            path.unlink()
            _sync(folder)

        yield confirmed


@contextmanager
def _reviewable(path, exclusive=False):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        yield None
        return
    with os.fdopen(fd, "rb") as f:
        try:
            fcntl.flock(f, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
            return
        if not path.is_file() or not os.path.samestat(os.fstat(fd), path.lstat()):
            yield None
            return
        raw = f.read(16385)
        doc = json.loads(raw)
        if path != _file(doc["family"], doc["serial"]) or not all(
            isinstance(doc[k], str) for k in ("id", "serial", "action", "family", "created", "directory")
        ):
            raise ValueError("设备状态记录异常，请人工核对")
        yield dict(doc, sha256=hashlib.sha256(raw).hexdigest())


def pending():
    if not location().exists():
        return []
    unresolved = []
    for path in sorted(_folder().glob("Pending-*.json")):
        with _reviewable(path) as item:
            if item:
                unresolved.append(item)
    return unresolved


def acknowledge(item, serial, observation):
    """Local operator note only. No device command and no claim of automatic shutdown."""
    if not serial or serial != item["serial"] or not 3 <= len(observation.strip()) <= 500:
        raise ValueError("请核对完整序列号，并填写现场核实情况（3–500 字）")
    folder = _folder()
    path = _file(item["family"], serial)
    with _reviewable(path, exclusive=True) as actual:
        if not actual or actual != item:
            raise RuntimeError("状态已变化或有操作仍在进行，请重新核实")
        note = folder / ("Reviewed-" + uuid4().hex + ".json")
        with note.open("xb") as f:
            _write(
                f, dict(source="operator", record=actual, observation=observation.strip(), reviewed=now())
            )
        _sync(folder)
        path.unlink()
        _sync(folder)
        return note
