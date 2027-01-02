"""MHV-4 USB ASCII. Commands are fixed here, never supplied by a model file."""

import re
import time
from decimal import Decimal
from pathlib import Path

from labflow.bias import check_write, ramp_plan, ramp_timeout


def usb_identity(p):
    from serial.tools.list_ports import comports

    path = Path(p.connection.address).resolve(strict=True)
    if not any(Path(d.device) == path and d.serial_number == p.serial for d in comports()):
        raise PermissionError("MHV-4 USB serial mismatch")
    return dict(model=p.model, serial=p.serial, verification="USB serial only / 仅核对 USB 序列号")


def mhv_reader(port, term, timeout):
    def read(cmd, ch=None, value=None):
        if cmd not in (
            "RU",
            "RI",
            "RP",
            "RUP",
            "RUL",
            "RIL",
            "RRA",
            "SRA",
            "SU",
            "SUL",
            "SIL",
            "OFF",
            "ON",
            "RTC",
        ) or (ch is not None if cmd in ("RRA", "SRA") else type(ch) is not int or not 0 <= ch < 4):
            raise ValueError("Invalid MHV-4 query")
        if cmd.startswith("S"):
            if (
                type(value) is not int
                or not 0 <= value <= {"SRA": 3, "SU": 8000, "SUL": 8000, "SIL": 20000}[cmd]
            ):
                raise ValueError("Bad MHV-4 setting")
        elif value is not None:
            raise ValueError("Unexpected argument")
        request = " ".join(str(x) for x in (cmd, ch, value) if x is not None).encode("ascii")
        wire = request + term.encode("ascii")
        if port.write(wire) != len(wire):
            raise OSError("Short MHV-4 write")
        deadline = time.monotonic() + timeout
        line = bytearray()
        echoed = False
        for _ in range(1024):
            port.timeout = max(0, deadline - time.monotonic())
            byte = port.read(1)
            if not byte:
                raise TimeoutError("MHV-4: check echo and line ending")
            if byte not in (b"\r", b"\n"):
                line.extend(byte)
                continue
            value = bytes(line).strip()
            line.clear()
            if not value:
                continue
            if not echoed:
                if not value.endswith(request):
                    raise OSError("Unexpected MHV-4 echo")
                echoed = True
                continue
            reply = value.decode("ascii")
            if not reply.isprintable() or re.search(r"err|invalid|unknown|\?", reply, re.I):
                raise OSError("Invalid MHV-4 response")
            return reply
        raise OSError("Oversize MHV-4 reply")

    return read


def connect(stack, p):
    from caen_autodaq.devices.transports import transport

    usb_identity(p)
    return transport(stack, p, "mhv4", serial_reader=mhv_reader)


def identity(dev, p):
    return usb_identity(p)


def settings(dev, p, info):
    return dict(
        channels=[
            dict(channel=i, voltage_raw=dev("RU", i), current_raw=dev("RI", i), polarity_raw=dev("RP", i))
            for i in range(4)
        ]
    )


_armed = None
_RATES = (5, 25, 100, 500)
_CHANGES = {
    "hv_voltage": ("SU", "preset_v", 10),
    "hv_current": ("SIL", "current_ua", 1000),
    "hv_limit": ("SUL", "limit_v", 10),
}


def _number(reply, unit):
    # Only accept explicit engineering units. Never guess units from raw digits.
    match = re.fullmatch(
        r"(?:[^\d+-]*[:=]\s*)?([+-]?\d{1,8}(?:\.\d{1,6})?)\s*(" + unit + r")", reply.strip(), re.I
    )
    if not match:
        raise OSError("Unverified MHV-4 reply format or unit")
    return float(Decimal(match[1]) / (1000 if match[2].lower() == "na" else 1))


def _on(raw):
    match = re.fullmatch(r"(?:ON\s*[:=]?\s*(.+)|(.+?)\s+ON)", raw, re.I)
    if not match:
        raise RuntimeError("Missing explicit ON status")
    return abs(_number(match[1] or match[2], "V"))


def _off(dev, ch):
    # A zero reading alone does not prove that the output is disabled.
    raw = dev("RU", ch)
    match = re.fullmatch(r"(?:OFF\s*[:=]?\s*(.+)|(.+?)\s+OFF)", raw, re.I)
    return bool(match and abs(_number(match[1] or match[2], "V")) <= 0.5)


def action_snapshot(dev, p, info, action, params):
    if action == "hv_ramp":
        return dict(
            speed=_number(dev("RRA"), "V/s"),
            off=[_off(dev, i) for i in range(4)],
            limits={k: v.model_dump() for k, v in p.bias_limits.items()},
        )
    ch = params["channel"]
    if action == "hv_off":
        return dict(channel=ch, off=_off(dev, ch))
    lim = p.bias_limits.get(str(ch))
    extra = {"temperature": dev("RTC", ch)} if action in ("hv_hold", "hv_enable") else {}
    return dict(
        **extra,
        channel=ch,
        limits=lim.model_dump() if lim else None,
        off=_off(dev, ch),
        polarity=dev("RP", ch),
        preset_v=_number(dev("RUP", ch), "V"),
        limit_v=_number(dev("RUL", ch), "V"),
        current_ua=_number(dev("RIL", ch), "nA|uA"),
        speed=_number(dev("RRA"), "V/s"),
    )


def execute(dev, p, action, params, folder, cancel):
    if cancel.is_set():
        raise InterruptedError()
    if action == "hv_off":
        _shutdown(dev, params["channel"])
        return dict(off=True)
    s = action_snapshot(dev, p, None, action, params)
    review = getattr(cancel, "detector_review", None)
    if review and action == "hv_hold":
        from labflow.detectors import check_readback

        check_readback(action, params, review["channels"], s)
    if action == "hv_settings":
        return s
    if action == "hv_ramp":
        speed = params["speed"]
        if (
            not all(s["off"])
            or len(p.bias_limits) != 4
            or any(speed > v.ramp_v_s for v in p.bias_limits.values())
        ):
            raise PermissionError("Board-wide ramp: require four limits and OFF")
        dev("SRA", None, _RATES.index(speed))
        return dict(speed=speed)
    ch = params["channel"]
    lim = p.bias_limits.get(str(ch))
    if not lim or not s["off"] or s["polarity"] != lim.polarity:
        raise PermissionError("Check polarity, local limits and explicit OFF response")
    if action == "hv_hold":
        return _hold(dev, p, ch, s, lim, params, cancel)
    command, key, factor = _CHANGES[action]
    cap = min(800, lim.voltage_v)
    if key == "current_ua":
        cap = min(20, lim.current_ua)
    elif key == "preset_v":
        cap = min(cap, s["limit_v"])
    elif s["preset_v"] > params["value"]:
        raise ValueError("Lower the preset before lowering the limit")
    value = Decimal(str(params["value"])) * factor
    if not 0 <= params["value"] <= cap or int(value) != value or (key == "current_ua" and not value):
        raise ValueError("Out of range or invalid resolution")
    dev(command, ch, int(value))
    return {key: params["value"]}


def verify(action, params, before, observed):
    if action == "hv_off":
        return observed["off"]
    if action in ("hv_settings", "hv_hold", "hv_enable"):
        return before == observed
    if action == "hv_ramp":
        return observed == dict(before, speed=params["speed"])
    return observed == dict(before, **{_CHANGES[action][1]: params["value"]})


def _shutdown(dev, ch):
    dev("OFF", ch)
    rate = _number(dev("RRA"), "V/s")
    # An interrupted downward step can leave the actual voltage above the preset.
    raw = dev("RU", ch)
    off = re.fullmatch(r"(?:OFF\s*[:=]?\s*(.+)|(.+?)\s+OFF)", raw, re.I)
    remaining = abs(_number(off[1] or off[2], "V")) if off else _on(raw)
    end = time.monotonic() + ramp_timeout(remaining, 0, rate, rate)
    while time.monotonic() < end:
        if _off(dev, ch):
            return
        time.sleep(0.2)
    raise RuntimeError("OFF not confirmed, check front panel")


def scan_settings(profile, snapshot, target):
    if (
        not snapshot["off"]
        or snapshot["temperature"].upper() != "OFF"
        or snapshot["speed"] not in _RATES
        or snapshot["speed"] > snapshot["limits"]["ramp_v_s"]
        or snapshot["limit_v"] > snapshot["limits"]["voltage_v"]
    ):
        raise PermissionError("Verify MHV-4 OFF, RTC OFF and limits")
    return dict(snapshot, preset_v=target)


def adjustment_plan(p, s, start, target, remaining, stable):
    return ramp_plan(
        start,
        target,
        min(800, s["limit_v"], s["limits"]["voltage_v"]),
        s["speed"],
        s["speed"],
        remaining,
        stable,
    )


def _hold(dev, p, ch, s, lim, params, cancel):
    global _armed
    # The USB manual does not guarantee status text. Fail closed on raw numbers.
    if (
        s["temperature"].upper() != "OFF"
        or not 0 < s["preset_v"] <= s["limit_v"] <= min(lim.voltage_v, 800)
        or not 0 < s["current_ua"] <= min(lim.current_ua, 20)
        or s["speed"] not in _RATES
        or s["speed"] > lim.ramp_v_s
        or s["preset_v"] != params["voltage_v"]
        or s["current_ua"] != params["current_ua"]
        or not 1 <= params["seconds"] <= (3600 if hasattr(cancel, "arm") else 30)
        or cancel.is_set()
    ):
        raise PermissionError(
            "Check preset, current, hardware limit, ramp and temperature compensation OFF"
        )
    maintained = hasattr(cancel, "arm")
    timeout = adjustment_plan(
        p, s, 0, s["preset_v"], params["seconds"] if maintained else None, params.get("stable_s", 0)
    )
    if maintained:
        cancel.arm()
    _armed = ch
    dev("ON", ch)
    start = time.monotonic()
    stable = None
    settled_once = False
    while True:
        if cancel.wait(0.2):
            if maintained:
                cleanup(dev, p, "hv_hold")
                return dict(channel=ch, reason=cancel.reason)
            raise InterruptedError()
        raw = dev("RU", ch)
        volts = _on(raw)
        raw_i = dev("RI", ch)
        amps = abs(_number(raw_i, "nA|uA"))
        if maintained and amps >= s["current_ua"]:
            cancel.trip("overcurrent", current_ua=amps, limit_ua=s["current_ua"], voltage_v=volts)
            raise RuntimeError("Current reached hardware setpoint")
        live = action_snapshot(dev, p, None, "hv_hold", params)
        if volts > s["limit_v"] or amps >= s["current_ua"] or live != dict(s, off=False):
            if maintained:
                cancel.trip(
                    "overcurrent" if amps >= s["current_ua"] else "hv_fault",
                    current_ua=amps,
                    limit_ua=s["current_ua"],
                    voltage_v=volts,
                )
            raise RuntimeError("Unexpected MHV-4 reading or settings changed")
        now = time.monotonic()
        settled = abs(volts - s["preset_v"]) <= 0.5 and volts > 0
        if maintained:
            values = dict(
                channels=[
                    dict(channel=ch, voltage_raw=raw, current_raw=raw_i, polarity_raw=s["polarity"])
                ]
            )
            cancel.sample(values, settled, voltage_v=volts, current_ua=amps)

            def apply(target, volts=volts, settled=settled, live=live):
                nonlocal timeout
                timeout = adjustment_plan(
                    p, s, volts, target, cancel.end - time.monotonic(), params["stable_s"]
                )
                if not settled or action_snapshot(dev, p, None, "hv_hold", params) != live:
                    raise PermissionError("Settings changed before adjustment")
                fresh = _on(dev("RU", ch))
                if (
                    not 0 < fresh <= s["limit_v"]
                    or abs(fresh - s["preset_v"]) > 0.5
                    or abs(_number(dev("RI", ch), "nA|uA")) >= s["current_ua"]
                ):
                    raise PermissionError("Bias no longer stable or current limit reached")
                check_write(cancel)
                dev("SU", ch, int(Decimal(str(target)) * 10))
                read = action_snapshot(dev, p, None, "hv_hold", params)
                expected = dict(s, preset_v=target)
                _on(dev("RU", ch))
                if read != dict(expected, off=False):
                    raise RuntimeError("Live bias readback mismatch")
                s.update(expected)
                return expected, read

            if cancel.consume_adjustment(s, live, apply):
                start = time.monotonic()
                stable = None
                settled_once = False
                continue
        if settled:
            settled_once = True
            if stable is None:
                stable = now
            if not maintained and now - stable >= params["seconds"]:
                cleanup(dev, p, "hv_hold")
                return dict(channel=ch, measured_v=volts, measured_ua=amps, hold_s=now - stable)
        elif settled_once or now - start > timeout:
            raise RuntimeError("Voltage not stable")


def cleanup(dev, p, action):
    global _armed
    ch, _armed = _armed, None
    if ch is not None:
        _shutdown(dev, ch)


def verify_off(action, after):
    return after["off"] is True


def sustain(dev, p, action, params, folder, guard):
    if action != "hv_enable":
        raise ValueError("Unknown maintained action")
    return execute(dev, p, "hv_hold", params, folder, guard)


def check_limits(p, values):
    for row in values.get("channels", []):
        ch = row["channel"]
        lim = p.bias_limits.get(str(ch))
        if lim:
            try:
                current = abs(_number(row["current_raw"], "nA|uA"))
            except OSError:
                return dict(reason="current_unit_unknown", channel=ch)
            if current >= lim.current_ua:
                return dict(reason="overcurrent", channel=ch, current_ua=current, limit_ua=lim.current_ua)
