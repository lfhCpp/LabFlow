"""CAEN N14xx USB VCP. Polling is MON only. Writes target one reviewed channel."""

import re
import time
from decimal import Decimal

from labflow.bias import check_write, ramp_plan, ramp_timeout

BOARD = ("BDNAME", "BDNCH", "BDSNUM", "BDFREL", "BDILK", "BDALARM")
CHANNEL = ("VMON", "IMON", "POL", "STAT")


def caen_command(address, field):
    if type(address) is not int or not 0 <= address <= 31 or field not in BOARD + CHANNEL:
        raise ValueError("Invalid CAEN monitor request")
    group = "CH:4," if field in CHANNEL else ""
    return f"$BD:{address:02},CMD:MON,{group}PAR:{field}"


def caen_value(dev, p, field):
    addr = p.board_address
    reply = dev.query(caen_command(addr, field))
    prefix = f"#BD:{addr:02},CMD:OK,VAL:"
    if len(reply) > 512 or not reply.startswith(prefix) or not reply.isprintable():
        raise OSError("Invalid CAEN response: " + field)
    parts = [v.strip() for v in reply[len(prefix) :].split(";")]
    if len(parts) != (4 if field in CHANNEL else 1) or not all(parts):
        raise OSError("Incomplete CAEN response: " + field)
    return parts if field in CHANNEL else parts[0]


def identity(dev, p):
    model = caen_value(dev, p, "BDNAME")
    if model != p.model or caen_value(dev, p, "BDNCH") != "4":
        raise OSError("CAEN model or channel count mismatch")
    serial = caen_value(dev, p, "BDSNUM")
    fw = caen_value(dev, p, "BDFREL")
    if (
        not re.fullmatch("[0-9]+", serial)
        or int(serial) != int(p.serial)
        or (p.firmware and fw != p.firmware)
    ):
        raise OSError("CAEN serial or firmware mismatch")
    return dict(model=model, serial=serial, firmware=fw, channels=4)


def settings(dev, p, info):
    settings = dict(interlock=caen_value(dev, p, "BDILK"), alarm=caen_value(dev, p, "BDALARM"))
    if settings["interlock"] not in ("YES", "NO") or not settings["alarm"].isdecimal():
        raise OSError("Unexpected N14xx interlock or alarm response")
    values = {k: caen_value(dev, p, k) for k in CHANNEL}
    if (
        not all(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", v) for k in ("VMON", "IMON") for v in values[k])
        or not all(v in ("+", "-") for v in values["POL"])
        or not all(v.isdecimal() for v in values["STAT"])
    ):
        raise OSError("Unexpected CAEN channel data")
    settings["channels"] = [
        dict(
            channel=i,
            VMON_V=values["VMON"][i],
            IMON_uA=values["IMON"][i],
            polarity=values["POL"][i],
            status=values["STAT"][i],
        )
        for i in range(4)
    ]

    return settings


_FIELDS = {"hv_voltage": "VSET", "hv_current": "ISET", "hv_ramp_up": "RUP", "hv_ramp_down": "RDW"}
_RATINGS = {"N1419": (500, 200, 50), "N1470": (8000, 3000, 500), "N1471": (5500, 300, 50)}
_armed = None


def _query(dev, p, ch, field):
    if (
        type(ch) is not int
        or ch not in range(4)
        or field not in (*_FIELDS.values(), "PDWN", "MAXV", "POL", "STAT", "VMON", "IMON")
    ):
        raise ValueError("Invalid channel or field")
    prefix = f"#BD:{p.board_address:02},CMD:OK,VAL:"
    reply = dev.query(f"$BD:{p.board_address:02},CMD:MON,CH:{ch},PAR:{field}")
    if len(reply) > 128 or not reply.startswith(prefix):
        raise OSError("Invalid channel response")
    raw = reply[len(prefix) :].strip()
    if field == "PDWN":
        if raw not in ("RAMP", "KILL"):
            raise OSError("Unknown shutdown mode")
        return raw
    if field == "POL":
        if raw not in ("+", "-"):
            raise OSError("Bad polarity")
        return raw
    if not re.fullmatch(r"[+-]?\d{1,9}(?:\.\d{1,8})?", raw):
        raise OSError("Bad numeric reply")
    return float(raw)


def _write(dev, p, ch, field, value=None):
    if type(ch) is not int or ch not in range(4) or p.model not in _RATINGS:
        raise ValueError("No broadcast or unreviewed model")
    if field in _FIELDS.values() and value is not None:
        suffix = ",VAL:" + format(Decimal(str(value)), "f")
    elif field in ("ON", "OFF") and value is None:
        suffix = ""
    else:
        raise ValueError("Unknown SET field")
    if (
        dev.query(f"$BD:{p.board_address:02},CMD:SET,CH:{ch},PAR:{field}" + suffix)
        != f"#BD:{p.board_address:02},CMD:OK"
    ):
        raise OSError("SET not acknowledged. Check panel. Do not replay.")


def action_snapshot(dev, p, info, action, params):
    ch = params["channel"]
    if action == "hv_off":
        return dict(channel=ch, STAT=_query(dev, p, ch, "STAT"))
    state = {k: _query(dev, p, ch, k) for k in ("STAT", "POL", "VSET", "ISET", "MAXV", "RUP", "RDW")}
    if action in ("hv_enable", "hv_hold"):
        state["PDWN"] = _query(dev, p, ch, "PDWN")
    limit = p.bias_limits.get(str(ch))
    return dict(
        state,
        channel=ch,
        limits=limit.model_dump() if limit else None,
        alarm=caen_value(dev, p, "BDALARM"),
        interlock=caen_value(dev, p, "BDILK"),
    )


def _safe(s):
    return s["alarm"].isdigit() and int(s["alarm"]) == 0 and s["interlock"] == "NO"


def _zero(dev, p, ch):
    return _query(dev, p, ch, "STAT") == 0 and abs(_query(dev, p, ch, "VMON")) <= 0.5


def _shutdown(dev, p, ch):
    _write(dev, p, ch, "OFF")
    remaining = abs(_query(dev, p, ch, "VMON"))
    rate = _query(dev, p, ch, "RDW")
    end = time.monotonic() + ramp_timeout(remaining, 0, rate, rate)
    while time.monotonic() < end:
        if _zero(dev, p, ch):
            return
        time.sleep(0.2)
    raise RuntimeError("OFF or discharge not verified. Check panel immediately")


def scan_settings(profile, snapshot, target):
    if (
        not profile.firmware
        or snapshot["STAT"] != 0
        or snapshot["PDWN"] != "RAMP"
        or not _safe(snapshot)
        or max(snapshot["RUP"], snapshot["RDW"])
        > min(snapshot["limits"]["ramp_v_s"], _RATINGS[profile.model][2])
    ):
        raise PermissionError("Verify CAEN OFF, alarm, ramps and interlock")
    return dict(snapshot, VSET=target)


def adjustment_plan(p, s, start, target, remaining, stable):
    cap = min(_RATINGS[p.model][0], s["limits"]["voltage_v"], s["MAXV"])
    if p.model == "N1470" and Decimal(str(target)) % Decimal("0.2"):
        raise PermissionError("N1470 requires 0.2 V increments")
    return ramp_plan(start, target, cap, s["RUP"], s["RDW"], remaining, stable)


def execute(dev, p, action, params, folder, cancel):
    global _armed
    ch = params["channel"]
    if action == "hv_off":
        _shutdown(dev, p, ch)
        return dict(channel=ch, off=True)
    s = action_snapshot(dev, p, None, action, params)
    review = getattr(cancel, "detector_review", None)
    if review and action == "hv_hold":
        from labflow.detectors import check_readback

        check_readback(action, params, review["channels"], s)
    if action == "hv_settings":
        return s
    v, i, r = _RATINGS[p.model]
    lim = p.bias_limits.get(str(ch))
    if not lim or lim.polarity != s["POL"] or not _safe(s) or not _zero(dev, p, ch):
        raise PermissionError("Check limits, polarity, OFF, alarm and interlock")
    vmax = min(v, lim.voltage_v, s["MAXV"])
    imax = min(i, lim.current_ua)
    ramp = min(r, lim.ramp_v_s)
    if cancel.is_set():
        raise InterruptedError()
    if action in _FIELDS:
        field = _FIELDS[action]
        target = Decimal(str(params["value"]))
        cap = {"VSET": vmax, "ISET": imax, "RUP": ramp, "RDW": ramp}[field]
        places = {"VSET": 1, "ISET": 2, "RUP": 0, "RDW": 0}[field]
        if (
            not 0 <= target <= Decimal(str(cap))
            or (field != "VSET" and not target)
            or round(target, places) != target
            or (field == "VSET" and p.model == "N1470" and target % Decimal("0.2"))
        ):
            raise ValueError("Out of limits or unsupported precision")
        _write(dev, p, ch, field, params["value"])
        return dict(channel=ch, field=field, target=params["value"])
    if (
        action != "hv_hold"
        or not 0 < s["VSET"] <= vmax
        or not 0 < s["ISET"] <= imax
        or not 0 < s["RUP"] <= ramp
        or not 0 < s["RDW"] <= ramp
        or s["PDWN"] != "RAMP"
        or min(s["RUP"], s["RDW"]) < 1
        or params["voltage_v"] != s["VSET"]
        or params["current_ua"] != s["ISET"]
        or not 1 <= params["seconds"] <= (3600 if hasattr(cancel, "arm") else 30)
    ):
        raise PermissionError("Check setpoints and bounded ramp times")
    maintained = hasattr(cancel, "arm")
    timeout = adjustment_plan(
        p, s, 0, s["VSET"], params["seconds"] if maintained else None, params.get("stable_s", 0)
    )
    ramp_state = 3
    if maintained:
        cancel.arm()
    _armed = ch
    _write(dev, p, ch, "ON")
    start = time.monotonic()
    stable = None
    settled_once = False
    while True:
        if cancel.wait(0.2):
            if maintained:
                cleanup(dev, p, action)
                return dict(channel=ch, reason=cancel.reason)
            raise InterruptedError("Cancelled")
        u = abs(_query(dev, p, ch, "VMON"))
        current = abs(_query(dev, p, ch, "IMON"))
        if maintained and current >= s["ISET"]:
            cancel.trip("overcurrent", current_ua=current, limit_ua=s["ISET"], voltage_v=u)
            raise RuntimeError("Current reached hardware setpoint")
        live = action_snapshot(dev, p, None, action, params)
        now = time.monotonic()
        if (
            live["STAT"] not in (1, ramp_state)
            or dict(live, STAT=0) != s
            or u > vmax
            or current >= s["ISET"]
        ):
            if maintained:
                cancel.trip(
                    "overcurrent" if current >= s["ISET"] else "hv_fault",
                    current_ua=current,
                    limit_ua=s["ISET"],
                    voltage_v=u,
                    status=live["STAT"],
                    alarm=live["alarm"],
                    interlock=live["interlock"],
                )
            raise RuntimeError("Unexpected status, voltage, current or changed settings")
        settled = live["STAT"] == 1 and u > 0 and abs(u - s["VSET"]) <= 0.5
        if maintained:
            values = dict(
                alarm=live["alarm"],
                interlock=live["interlock"],
                channels=[
                    dict(
                        channel=ch,
                        VMON_V=str(u),
                        IMON_uA=str(current),
                        polarity=live["POL"],
                        status=str(int(live["STAT"])),
                    )
                ],
            )
            cancel.sample(values, settled, voltage_v=u, current_ua=current)

            def apply(target, u=u, settled=settled, live=live):
                nonlocal timeout, ramp_state
                timeout = adjustment_plan(
                    p, s, u, target, cancel.end - time.monotonic(), params["stable_s"]
                )
                ramp_state = 3 if target > s["VSET"] else 5
                if not settled or action_snapshot(dev, p, None, action, params) != live:
                    raise PermissionError("Settings changed before adjustment")
                fresh = abs(_query(dev, p, ch, "VMON"))
                if (
                    not 0 < fresh <= vmax
                    or abs(fresh - s["VSET"]) > 0.5
                    or abs(_query(dev, p, ch, "IMON")) >= s["ISET"]
                ):
                    raise PermissionError("Bias no longer stable or current limit reached")
                check_write(cancel)
                _write(dev, p, ch, "VSET", target)
                read = action_snapshot(dev, p, None, action, params)
                expected = dict(s, VSET=target)
                if read["STAT"] not in (1, ramp_state) or dict(read, STAT=0) != expected:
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
                cleanup(dev, p, action)
                return dict(channel=ch, measured_v=u, measured_ua=current, hold_s=now - stable)
        elif settled_once or now - start > timeout:
            raise RuntimeError("Voltage not stable")


def verify(action, params, before, observed):
    if action == "hv_off":
        return observed["STAT"] == 0
    if action in ("hv_hold", "hv_enable"):
        return observed == before and observed["STAT"] == 0
    if action == "hv_settings":
        return before == observed
    return observed == dict(before, **{_FIELDS[action]: params["value"]})


def cleanup(dev, p, action):
    global _armed
    ch, _armed = _armed, None
    if ch is not None:
        _shutdown(dev, p, ch)


def verify_off(action, after):
    return after["STAT"] == 0


def sustain(dev, p, action, params, folder, guard):
    if action != "hv_enable":
        raise ValueError("Unknown maintained action")
    return execute(dev, p, "hv_hold", params, folder, guard)


def check_limits(p, values):
    for row in values.get("channels", []):
        ch = row["channel"]
        lim = p.bias_limits.get(str(ch))
        if not lim and not int(row["status"]) & 8:
            continue
        current = abs(float(row["IMON_uA"]))
        volts = abs(float(row["VMON_V"]))
        if int(row["status"]) & 8 or (lim and current >= lim.current_ua):
            return dict(
                reason="overcurrent",
                channel=ch,
                current_ua=current,
                limit_ua=lim.current_ua if lim else None,
                voltage_v=volts,
            )
        if volts > lim.voltage_v or row["polarity"] != lim.polarity:
            return dict(reason="bias_limit", channel=ch, voltage_v=volts, limit_v=lim.voltage_v)
