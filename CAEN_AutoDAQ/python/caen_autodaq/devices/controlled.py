"""Bounded, reviewed actions on a leased connection. No automatic retry."""

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from labflow.operation_guard import protect, require_clear
from labflow.tek import _check_cancel, _log

from ..storage import unique


@contextmanager
def reviewed(
    base, identity, action, params, snapshot, confirm, cancel, cleanup, *, policy=None, module=None
):
    serial = identity["serial"]
    family = identity["family"]
    require_clear(family, serial)
    before = snapshot()
    plan = dict(action=action, serial=serial, identity=identity, before=before, proposed=params)
    review = getattr(cancel, "detector_review", None)
    if review:
        from labflow.detectors import check_readback

        check_readback(action, params, review["channels"], before)
        plan["detector_review"] = review
    if action == "hv_enable":
        cancel.expected_settings = deepcopy(before)
    if policy:
        plan["policy"] = policy.model_dump()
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
                if policy and policy.readback == "verify":
                    if policy.settling_s and cancel.wait(policy.settling_s):
                        raise InterruptedError("Cancelled during settling")
                    observed = snapshot()
                    _log(log, "readback", settings=observed)
                    expected = cancel.expected_settings if action == "hv_enable" else before
                    if module.verify(action, deepcopy(params), deepcopy(expected), observed) is not True:
                        raise RuntimeError("Action readback mismatch")
            finally:
                try:
                    cleanup()
                finally:
                    after = snapshot()
                    _log(log, "after", settings=after)
                if policy and policy.recovery == "restore" and after != before:
                    raise RuntimeError("Original settings not restored")
                if policy and policy.recovery == "off" and module.verify_off(action, after) is not True:
                    raise RuntimeError("Output shutdown unverified")
                if policy and policy.lifecycle == "maintained":
                    cancel.off_verified = True
                if policy is None:
                    confirmed()
            if policy is not None:
                confirmed()
        except BaseException as exc:
            _log(log, "failed", error=str(exc))
            raise
    _log(log, "complete")
