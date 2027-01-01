"""Model-checked VISA dialects. No user-provided SCPI or automatic output enable."""

import math
import time

import numpy as np
from caen_autodaq.devices.controlled import reviewed
from caen_autodaq.storage import Archive
from caen_autodaq.storage import verify as verify_archive
from labflow import tek
from labflow.instruments import match_visa
from labflow.wave_records import prepare_waveform, waveform_meta

# The loader binds INTERFACE from the verified instrument document.
INTERFACE = globals().get("INTERFACE")


def config(p):
    return dict(visa=p.connection.address, serial=p.serial, firmware=p.firmware)


def identity(dev, p):
    if INTERFACE in ("scope", "generator"):
        return tek.verified(dev, INTERFACE, config(p), bool(p.firmware))[1]
    reply = dev.query("*IDN?").strip()
    vendor, model, serial, fw = (s.strip() for s in reply.split(",", 3))
    if (
        match_visa(vendor, model) != p.instrument
        or model != p.model
        or serial != p.serial
        or not fw
        or (p.firmware and fw != p.firmware)
    ):
        raise PermissionError("Unexpected VISA vendor, model, serial or firmware")
    return dict(idn=reply, model=model, serial=serial, firmware=fw, family=vendor)


def settings(dev, p, info):
    if INTERFACE == "scope":
        return tek._read(dev, ["ACQ:STATE", "ACQ:MODE", "TRIG:A:MODE", "HOR:RECO", "CH1:SCA", "CH1:COUP"])
    if INTERFACE == "generator":
        return tek._read(
            dev,
            [
                v
                for i in range(1, int(info["model"][-1]) + 1)
                for v in (f"OUTP{i}:STAT", f"SOUR{i}:FREQ", f"SOUR{i}:VOLT", f"SOUR{i}:VOLT:OFFS")
            ],
        )
    if p.instrument == "dg1000z":
        return tek._read(
            dev,
            [f":OUTP{i}" for i in (1, 2)]
            + [f":SOUR{i}:{k}" for i in (1, 2) for k in ("FUNC", "VOLT", "VOLT:OFFS")],
        )
    if p.instrument == "ds1000z":
        return tek._read(dev, [":TRIG:STAT", ":WAV:SOUR", ":WAV:MODE", ":WAV:FORM"])
    return tek._read(dev, [":OPER:COND", ":WAV:SOUR", ":WAV:FORM", ":WAV:UNS"])


def upload(dev, p, info, request, base, confirm, cancel, root):
    rigol = p.instrument == "dg1000z"
    count = 2 if rigol else int(info["model"][-1])
    ch = request.channel
    if ch > count:
        raise ValueError("Channel unavailable")
    codes, plan = prepare_waveform(request, p.instrument, root)
    outputs = [f"OUTP{i}" if rigol else f"OUTP{i}:STAT" for i in range(1, count + 1)]
    source = f"SOUR{ch}"

    def off():
        if any(v not in ("0", "OFF") for v in tek._read(dev, outputs).values()):
            raise PermissionError("All outputs must be OFF. Check the instrument.")

    def snapshot():
        if dev.query("*IDN?").strip() != info["idn"]:
            raise PermissionError("Instrument changed")
        off()
        return tek._read(
            dev,
            [
                *outputs,
                source + ":FUNC" if rigol else source + ":FUNC:SHAP",
                source + ":VOLT",
                source + ":VOLT:OFFS",
            ],
        )

    target = "VOLATILE" if rigol else f"EMEMory{ch}"
    plan.update(
        destination=target,
        overwrite=True,
        output="Must remain OFF. No amplitude or playback rate programmed.",
        effect="Selects volatile waveform. Use sample rate mode to avoid interpolation."
        if rigol
        else "Replaces edit memory only.",
    )
    with reviewed(base, info, "upload_waveform", plan, snapshot, confirm, cancel, off) as folder:
        tek._check_cancel(cancel)
        off()
        if rigol:
            dev.write(source + ":DATA:DAC VOLATILE," + ",".join(str(int(v)) for v in codes))
        else:
            dev.write_binary_values(
                "DATA:DATA " + target + ",", codes, datatype="H", is_big_endian=True, header_fmt="ieee"
            )
        off()
        tek._require(tek._read(dev, ["*OPC"]), {"*OPC": 1})
        tek._check_cancel(cancel)
        if rigol:
            points = int(dev.query(source + ":DATA:POIN? VOLATILE"))
            if points != len(codes):
                raise RuntimeError("Instrument changed point count. Check sample-rate mode.")
            indices = sorted({0, points // 4, points // 2, 3 * points // 4, points - 1})
            for i in indices:
                if int(dev.query(f"{source}:DATA:VAL? VOLATILE,{i + 1}")) != int(codes[i]):
                    raise RuntimeError("DAC readback mismatch")
            check = dict(mode="sampled", indices=indices)
        else:
            actual = dev.query_binary_values(
                "DATA:DATA? " + target,
                datatype="H",
                is_big_endian=True,
                container=np.array,
                header_fmt="ieee",
            )
            if not np.array_equal(actual, codes):
                raise RuntimeError("Edit memory readback mismatch")
            check = dict(mode="full", points=len(codes))
        tek._log(folder / "audit.jsonl", "readback", check=check)
    return dict(**plan, readback=check, output_enabled=False, audit=str(folder / "audit.jsonl"))


def scale_bytes(pre, codes, rigol):
    fields = np.asarray([float(s) for s in pre.split(",")])
    if fields.shape != (10,) or not np.isfinite(fields).all():
        raise ValueError("Invalid waveform preamble")
    fmt, mode, n, _, dt, x0, xref, gain, y0, yref = fields
    if (
        fmt != 0
        or mode != 0
        or dt <= 0
        or gain <= 0
        or codes.ndim != 1
        or n != len(codes)
        or not 2 <= n <= 1000000
    ):
        raise ValueError("Require normal BYTE record with matching point count")
    values = codes.astype(float) - yref
    volts = (values - y0) * gain if rigol else values * gain + y0
    return float(dt), float(x0 - dt * xref), volts


def frame(dev, p, info, request, base, confirm, cancel):
    channels = request.channels
    is_tek = INTERFACE == "scope"
    rigol = p.instrument == "ds1000z"
    ks = not is_tek and not rigol
    n = 4 if rigol or info["model"].startswith("MDO4") else int(info["model"][-2 if ks else -1])
    if max(channels) > n:
        raise ValueError("Unavailable analog channel")
    old_timeout = dev.timeout
    state = "ACQ:STATE" if is_tek else ":TRIG:STAT" if rigol else ":OPER:COND"

    def running():
        v = dev.query(state + "?").strip().upper()
        return v != "STOP" if rigol else bool(int(v) & (8 if ks else 1))

    def channel(i):
        return f"CH{i}" if is_tek else f"CHAN{i}"

    enabled = [f"SEL:CH{i}" if is_tek else f":CHAN{i}:DISP" for i in channels]
    source = "DATA:SOURCE" if is_tek else ":WAV:SOUR"
    transfer = (
        ["DATA:ENCDG", "DATA:WIDTH", "DATA:START", "DATA:STOP", "ACQ:STOPA", "HOR:RECO"]
        if is_tek
        else [":WAV:FORM", ":WAV:MODE", ":WAV:STAR", ":WAV:STOP"]
        if rigol
        else [":WAV:FORM", ":WAV:UNS", ":WAV:POIN"]
    )

    def snapshot():
        if dev.query("*IDN?").strip() != info["idn"] or running():
            raise PermissionError("Confirm scope identity and stop acquisition first")
        result = tek._read(dev, [source, state, *enabled, *transfer])
        tek._require(result, {k: 1 for k in enabled})
        if is_tek:
            tek._require(
                tek._read(dev, ["HEADER", "ACQ:MODE"]), {"HEADER": 0, "ACQ:MODE": ("SAM", "SAMPLE")}
            )
        return result

    def stop():
        try:
            if running():
                dev.write("ACQ:STATE STOP" if is_tek else ":STOP")
            if running():
                raise RuntimeError("STOP unconfirmed")
        finally:
            dev.timeout = old_timeout

    plan = dict(
        request.model_dump(),
        effect="One stopped frame. Transfer settings retained. Final STOP.",
        format="RIBINARY" if is_tek else "BYTE",
        mode="display" if rigol else "normal",
    )
    with reviewed(base, info, "capture_frame", plan, snapshot, confirm, cancel, stop) as folder:
        if request.fresh:
            if is_tek:
                dev.write("ACQ:STOPA SEQ")
                tek._require(tek._read(dev, ["ACQ:STOPA"]), {"ACQ:STOPA": ("SEQ", "SEQUENCE")})
                dev.write("ACQ:STATE RUN")
            elif rigol:
                dev.write(":SING")
                if not running():
                    raise RuntimeError(
                        "Cannot confirm a new trigger. Inspect the stopped frame and read with fresh=false."
                    )
            else:
                dev.timeout = int(request.timeout_s * 1000)
                dev.write(":DIG " + ",".join(channel(i) for i in channels))
                tek._require(tek._read(dev, ["*OPC"]), {"*OPC": 1})
                dev.timeout = old_timeout
            deadline = time.monotonic() + request.timeout_s
            while running():
                tek._check_cancel(cancel)
                if time.monotonic() > deadline:
                    raise TimeoutError("Scope trigger timeout")
                time.sleep(0.03)
            if is_tek:
                tek._require(tek._read(dev, ["ACQ:NUMACQ"]), {"ACQ:NUMACQ": 1})
        rows = []
        calibration = {}
        axis = None
        for i in channels:
            tek._check_cancel(cancel)
            if running():
                raise RuntimeError("Scope resumed during transfer")
            dev.write(source + " " + channel(i))
            actual = dev.query(source + "?").strip().upper().replace("CHANNEL", "CHAN")
            if actual != channel(i):
                raise RuntimeError("Waveform source mismatch")
            if is_tek:
                points = int(dev.query("HOR:RECO?"))
                if not 2 <= points <= 1000000:
                    raise ValueError("Set record length to at most 1 Mpoint")
                for cmd in ("DATA:ENCDG RIBINARY", "DATA:WIDTH 1", "DATA:START 1", f"DATA:STOP {points}"):
                    dev.write(cmd)
                cal, codes, volts = tek.read_curve(dev, points)
                dt, origin = cal["dt_s"], cal["x_origin_s"]
                pre = cal["preamble"]
            else:
                dev.write(":WAV:FORM BYTE")
                if rigol:
                    dev.write(":WAV:MODE NORM")
                    dev.write(":WAV:STAR 1")
                    dev.write(":WAV:STOP 1200")
                else:
                    dev.write(":WAV:UNS 1")
                    tek._require(tek._read(dev, [":WAV:UNS"]), {":WAV:UNS": 1})
                pre = dev.query(":WAV:PRE?").strip()
                codes = dev.query_binary_values(
                    ":WAV:DATA?", datatype="B", container=np.array, header_fmt="ieee"
                )
                dt, origin, volts = scale_bytes(pre, codes, rigol)
            if axis and axis != (dt, origin, len(codes)):
                raise RuntimeError("Channels have incompatible time axes")
            axis = dt, origin, len(codes)
            calibration[str(i)] = pre
            rows.append(dict(channel_id=i, frame=0, scope_codes=codes, volts=volts))
        snapshot()
        path = folder / "frame.h5"
        meta = waveform_meta(
            info,
            dt_s=dt,
            origin=origin,
            trace="volts",
            units={"volts": "V", "scope_codes": "code"},
            description="Analog frame, channel preambles recorded",
            format="VISA scope",
            calibration=calibration,
            request=plan,
        )
        with Archive(path, meta) as archive:
            archive.append(rows)
    if verify_archive(path)["rows"] != len(channels):
        raise RuntimeError("Frame verification failed")
    return dict(
        path=str(path),
        trace="volts",
        channels=channels,
        points=axis[2],
        dt_s=dt,
        audit=str(folder / "audit.jsonl"),
    )


def run_reviewed(dev, p, info, action, spec, base, confirm, cancel, root):
    if INTERFACE in ("scope", "generator"):
        info = dict(info, family="Tektronix")
        if action in ("capture", "burst"):
            fn = tek.capture_scope if action == "capture" else tek.generator_step
            with tek.managed(INTERFACE, dev, config(p)):
                return fn(base=base, confirm=confirm, cancel=cancel, **spec)
    if action == "upload_waveform":
        return upload(dev, p, info, spec, base, confirm, cancel, root)
    if action == "capture_frame":
        return frame(dev, p, info, spec, base, confirm, cancel)
    raise ValueError(action)


def screenshot(dev, key, msg, before, root, confirm, refresh):
    from pathlib import Path
    from uuid import uuid4

    from caen_autodaq.storage import now
    from labflow.workspace import save

    directory = dev.query("FILESYSTEM:CWD?").strip()
    fmt = dev.query("SAVE:IMAGE:FILEFORMAT?").strip().upper()
    if fmt != "PNG":
        raise ValueError("请在示波器面板将图像格式设为 PNG，关闭响应头")
    name = "LF" + uuid4().hex[:12] + ".png"
    folder = Path(msg["folder"]).resolve()
    if not folder.is_relative_to(Path(root) / "Experiments"):
        raise ValueError("无效归档目录")
    plan = dict(
        device=key,
        serial=before["identity"]["serial"],
        instrument_directory=directory,
        file=name,
        before=before,
    )
    if not confirm or not confirm(plan):
        raise PermissionError("未批准截图")
    if dev.query("FILESYSTEM:CWD?").strip() != directory:
        raise ValueError("存储位置已变化")
    if (
        refresh()["identity"] != before["identity"]
        or dev.query("SAVE:IMAGE:FILEFORMAT?").strip().upper() != fmt
    ):
        raise ValueError("设备身份或图像格式已变化")
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / name
    audit = path.with_suffix(".json")
    save(audit, plan)
    try:
        dev.write(f'SAVE:IMAGE "{name}"')
        if dev.query("*OPC?").strip() != "1":
            raise RuntimeError("截图未完成")
        dev.write(f'FILESYSTEM:READFILE "{name}"')
        raw = dev.read_raw()
        if len(raw) > 16000000 or not raw.startswith(b"\x89PNG\r\n\x1a\n") or b"IEND" not in raw[-16:]:
            raise ValueError("返回内容不是完整 PNG")
        with path.open("xb") as out:
            out.write(raw)
        return dict(file=str(path), serial=plan["serial"], at=now(), source="instrument")
    except Exception as exc:
        plan["error"] = str(exc)
        raise
    finally:
        try:
            plan["after"] = refresh()
        except Exception as exc:
            plan["readback_error"] = str(exc)

            raise
        finally:
            save(audit, plan)


_armed = None


def _commands(p, info, action, a):
    c = a.get("channel", 1)
    rigol = p.instrument in ("dg1000z", "ds1000z")
    keysight = p.instrument == "infiniivision3000t"
    if INTERFACE in ("scope", "visa_scope"):
        count = (
            4 if rigol or info["model"].startswith("MDO4") else int(info["model"][-2 if keysight else -1])
        )
        if not 1 <= c <= count:
            raise ValueError("Missing scope channel")
        ch = f"CHAN{c}" if rigol or keysight else f"CH{c}"
        if action == "timebase":
            return {"TIM:SCAL" if rigol or keysight else "HOR:SCA": a["seconds_div"]}
        if action == "vertical":
            return {ch + ":SCA": a["volts_div"], ch + ":OFFS": a["offset_v"]}
        if action == "edge_trigger":
            slope = a["slope"]
            if rigol or keysight:
                return {
                    "TRIG:MODE": "EDGE",
                    "TRIG:EDGE:SOUR": ch,
                    "TRIG:EDGE:SLOP": "POS" if slope == "rise" else "NEG",
                    ("TRIG:LEV" if keysight else "TRIG:EDGE:LEV"): a["level_v"],
                }
            return {
                "TRIG:A:TYP": "EDGE",
                "TRIG:A:EDGE:SOU": ch,
                "TRIG:A:EDGE:SLO": "RISE" if slope == "rise" else "FALL",
                "TRIG:A:LEV:" + ch: a["level_v"],
            }
        raise ValueError("Unsupported scope operation")
    if not 1 <= c <= (2 if rigol else int(info["model"][-1])):
        raise ValueError("Missing generator channel")
    out = f"OUTP{c}" if rigol else f"OUTP{c}:STAT"
    if action in ("signal_off", "signal_hold"):
        return {out: 0 if action == "signal_off" else 1}
    if action != "signal_setup" or abs(a["offset_v"]) + a["vpp"] / 2 > 0.5:
        raise ValueError("50 ohm peak exceeds 0.5 V")
    s = f"SOUR{c}:"
    return {
        s + ("FUNC" if rigol else "FUNC:SHAP"): a["shape"],
        s + "FREQ": a["hz"],
        s + "VOLT": a["vpp"],
        s + "VOLT:OFFS": a["offset_v"],
    }


def action_snapshot(dev, p, info, action, params):
    if action == "signal_enable":
        action = "signal_hold"
    cmds = _commands(p, info, action, params)
    values = tek._read(dev, cmds)
    if INTERFACE in ("generator", "visa_awg") and action != "signal_off":
        ch = params["channel"]
        s = f"SOUR{ch}:"
        extra = [f"OUTP{ch}:IMP", s + "VOLT:UNIT"]
        if p.instrument == "dg1000z":
            extra.extend(["OUTP1", "OUTP2", "COUP:AMPL", "COUP:FREQ", "COUP:PHAS"])
            if action == "signal_hold":
                extra.extend(
                    s + k
                    for k in (
                        "FUNC",
                        "VOLT",
                        "VOLT:OFFS",
                        "FREQ",
                        "MOD",
                        "SWE:STAT",
                        "BURS",
                        "HARM",
                        "SUM",
                    )
                )
        else:
            extra.extend(f"OUTP{i}:STAT" for i in range(1, int(info["model"][-1]) + 1))
            if info["model"].endswith("2"):
                extra.extend(s + k + ":CONC" for k in ("VOLT", "FREQ", "PHAS"))
        values.update(tek._read(dev, extra))
    return dict(expected=cmds, actual=values)


def _matches(actual, expected):
    if isinstance(expected, str):
        return actual.replace("CHANNEL", "CHAN") == expected
    if actual in ("ON", "OFF"):
        return int(actual == "ON") == expected
    return math.isclose(float(actual), expected, rel_tol=1e-6, abs_tol=1e-10)


def execute(dev, p, action, params, folder, cancel):
    global _armed
    info = identity(dev, p)
    snap = action_snapshot(dev, p, info, action, params)
    vals = snap["actual"]
    targets = snap["expected"]
    if action in ("signal_setup", "signal_hold"):
        s = f"SOUR{params['channel']}:"
        for key, value in vals.items():
            if key.endswith(":IMP"):
                ok = float(value) == 50
            elif key.endswith(":UNIT"):
                ok = value == "VPP"
            elif key.startswith(("OUTP", "COUP:")) or key.endswith(":CONC"):
                ok = value in ("OFF", "0")
            else:
                continue
            if not ok:
                raise PermissionError("Require uncoupled outputs OFF, 50 ohm load and VPP")
        if action == "signal_hold":
            if (
                p.instrument != "dg1000z"
                or any(
                    vals[s + k] not in ("0", "OFF") for k in ("MOD", "SWE:STAT", "BURS", "HARM", "SUM")
                )
                or vals[s + "FUNC"] not in ("SIN", "SQU", "RAMP")
                or not 1 <= float(vals[s + "FREQ"]) <= 1e6
                or not 0.02 <= float(vals[s + "VOLT"]) <= 1
                or not abs(float(vals[s + "VOLT:OFFS"])) + float(vals[s + "VOLT"]) / 2 <= 0.5
            ):
                raise PermissionError("Require bounded basic waveform in continuous mode")
            if hasattr(cancel, "arm"):
                cancel.arm()
            _armed = next(iter(targets))
    for key, value in targets.items():
        tek._check_cancel(cancel)
        dev.write(f"{key} {value}")
        if not _matches(dev.query(key + "?").strip().upper(), value):
            raise RuntimeError("Readback mismatch: " + key)
    if action == "signal_hold":
        if hasattr(cancel, "sample"):
            while not cancel.wait(0.5):
                actual = action_snapshot(dev, p, info, action, params)["actual"]
                if not _matches(actual[_armed], 1) or any(
                    actual[k] != v for k, v in vals.items() if k != _armed
                ):
                    raise RuntimeError("Signal generator output or settings changed")
                cancel.sample(
                    settings(dev, p, info),
                    True,
                    frequency_hz=float(actual[s + "FREQ"]),
                    vpp=float(actual[s + "VOLT"]),
                )
        elif cancel.wait(params["seconds"]):
            raise InterruptedError()
        cleanup(dev, p, action)
    return dict(applied=targets)


def verify(action, params, before, observed):
    if action in ("signal_hold", "signal_enable"):
        return observed == before and verify_off(action, observed)
    return all(_matches(observed["actual"][k], v) for k, v in before["expected"].items()) and all(
        observed["actual"][k] == v for k, v in before["actual"].items() if k not in before["expected"]
    )


def cleanup(dev, p, action):
    global _armed
    key, _armed = _armed, None
    if key:
        dev.write(key + " OFF")


def verify_off(action, after):
    return all(after["actual"][k] in ("0", "OFF") for k in after["expected"])


def sustain(dev, p, action, params, folder, guard):
    if action != "signal_enable" or p.instrument != "dg1000z":
        raise ValueError("Unknown maintained action")
    return execute(dev, p, "signal_hold", params, folder, guard)
