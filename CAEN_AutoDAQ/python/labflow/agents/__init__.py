"""Trusted session adapters. Never import code from an experiment directory."""

from functools import cache
from importlib import import_module
from pkgutil import iter_modules

DEFAULT = "codex"


@cache
def adapters():
    return {
        name: import_module(f"{__name__}.{name}")
        for _, name, _ in iter_modules(__path__)
        if not name.startswith("_")
    }


def selected(meta):
    name = meta.get("agent", DEFAULT)
    if not isinstance(name, str) or name not in adapters():
        raise ValueError("Unknown agent. Select an installed adapter.")
    return name


def session(meta, name):
    # Preserve the original fields for existing clients and experiments.
    if name == DEFAULT:
        return meta.get("thread"), bool(meta.get("pending"))
    rows = meta.get("agent_sessions")
    row = rows.get(name) if isinstance(rows, dict) else None
    if not isinstance(row, dict):
        return None, False
    thread = row.get("thread")
    return thread if isinstance(thread, str) else None, bool(row.get("pending"))


def check_scope(meta, scope):
    name = selected(meta)
    thread, _ = session(meta, name)
    if not thread or scope != [name, meta.get("id"), thread]:
        raise PermissionError("LabFlow session changed. Reopen the agent from the active experiment.")
