"""Timing and representability checks shared by supervised bias plugins."""

import math
import time
from decimal import Decimal


def ramp_timeout(start_v, target_v, up, down):
    if (
        not all(type(x) in (int, float) and math.isfinite(x) for x in (start_v, target_v, up, down))
        or min(start_v, target_v) < 0
        or min(up, down) <= 0
    ):
        raise ValueError("Invalid voltage or ramp readback")
    travel = abs(target_v - start_v) / (up if target_v > start_v else down)
    if travel > 3600:
        raise PermissionError("Ramp exceeds supervised duration")
    return max(20, math.ceil(travel * 1.2) + 5)


def ramp_plan(start, target, ceiling, up, down, remaining=None, stable=0):
    if not 0 < target <= ceiling or Decimal(str(target)) % Decimal("0.1"):
        raise PermissionError("Target outside limits or precision")
    ramp_timeout(target, 0, up, down)
    timeout = ramp_timeout(start, target, up, down)
    if (
        remaining is not None
        and remaining <= abs(target - start) / (up if target > start else down) + stable
    ):
        raise PermissionError("Insufficient authorized time for ramp and stability")
    return timeout


def check_write(guard):
    guard.check_deadline(time.monotonic())
    if guard.is_set():
        raise InterruptedError("Output no longer authorized")
