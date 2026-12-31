"""Bounded, reviewed actions on a leased connection. No automatic retry."""

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from labflow.operation_guard import protect, require_clear
from labflow.tek import _check_cancel, _log

from ..storage import unique


@contextmanager
def reviewed(base, identity, action, params, snapshot, confirm, cancel, cleanup):
    serial = identity["serial"]
    family = identity["family"]
    require_clear(family, serial)
    before = snapshot()
    plan = dict(action=action, serial=serial, identity=identity, before=before, proposed=params)
    _check_cancel(cancel)
    if not callable(confirm) or confirm(deepcopy(plan)) is not True:
        raise PermissionError("Operator approval required")
    if snapshot() != before:
        raise RuntimeError("Device or settings changed during review")
    _check_cancel(cancel)
    folder = unique(Path(base), action)
    log = folder / "audit.jsonl"
    _log(log, "approved", **plan)
    with protect(family, serial, action, folder) as confirmed:
        try:
            try:
                _check_cancel(cancel)
                yield folder
            finally:
                try:
                    cleanup()
                finally:
                    after = snapshot()
                    _log(log, "after", settings=after)
                confirmed()
        except BaseException as exc:
            _log(log, "failed", error=str(exc))
            raise
    _log(log, "complete")
