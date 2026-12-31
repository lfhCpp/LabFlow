"""Model-checked VISA dialects. No user-provided SCPI or automatic output enable."""

import time

import numpy as np
from caen_autodaq.devices.controlled import reviewed
from caen_autodaq.storage import Archive, verify
from labflow import tek
from labflow.instruments import match_visa
from labflow.wave_records import prepare_waveform, waveform_meta


def identity(dev, p):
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
    is_tek = p.instrument == "scope"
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
    if verify(path)["rows"] != len(channels):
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
    if action == "upload_waveform":
        return upload(dev, p, info, spec, base, confirm, cancel, root)
    if action == "capture_frame":
        return frame(dev, p, info, spec, base, confirm, cancel)
    raise ValueError(action)
