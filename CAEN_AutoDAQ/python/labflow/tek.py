"""Linux Tektronix workflows. Only local approval callbacks can authorize writes."""

import fcntl
import json
import math
import os
import re
import time
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path

import numpy as np
from caen_autodaq.storage import Archive, now, unique, verify

_MODELS = {
    "scope": r"MDO(?:3(?:01|02|03|05|10)[24]|4(?:01|02|03|05|10)4[BC]?(?:-[36])?)",
    "generator": r"AFG31(?:02|05|10|15|25)[12]",
}
_FIELDS = ("visa", "serial", "firmware")


def describe() -> dict:
    """Report exact local allowlist entries. Never enumerate VISA resources."""
    return {
        kind: {key: os.getenv(f"AUTODAQ_{kind.upper()}_{key.upper()}", "").strip() for key in _FIELDS}
        for kind in _MODELS
    }


def _config(kind, active=False):
    if kind not in _MODELS:
        raise ValueError("scope or generator required")
    cfg = describe()[kind]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", cfg["serial"]):
        raise PermissionError("set exact local AUTODAQ_" + kind.upper() + "_SERIAL")
    if not re.fullmatch(
        r"(?:TCPIP0?::[A-Za-z0-9.-]+(?:::inst0)?|USB0?::(?:0[xX][0-9A-Fa-f]+|[0-9]+)::"
        r"(?:0[xX][0-9A-Fa-f]+|[0-9]+)::[A-Za-z0-9_-]+(?:::[0-9]+)?)::INSTR",
        cfg["visa"],
    ):
        raise PermissionError("exact USBTMC or VXI-11 AUTODAQ_" + kind.upper() + "_VISA required")
    if active and not re.search(r"FV:\s*v?\d", cfg["firmware"], re.I):
        raise PermissionError(
            "pin the reviewed fourth *IDN? field in AUTODAQ_" + kind.upper() + "_FIRMWARE"
        )
    return cfg


_lease = ContextVar("tek_lease", default=None)


@contextmanager
def managed(kind, d, cfg):
    token = _lease.set((kind, d, cfg))
    try:
        yield
    finally:
        _lease.reset(token)


@contextmanager
def _open(kind, active=False):
    lease = _lease.get()
    if lease:
        driver, d, cfg = lease
        if kind != driver:
            raise ValueError("wrong lease")
        yield verified(d, kind, cfg, active)
        return
    cfg = _config(kind, active)
    import pyvisa

    directory = Path.home() / ".local/share/caen-autodaq/locks"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ("tek-" + cfg["serial"])).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        manager = pyvisa.ResourceManager("@py")
        with manager.open_resource(cfg["visa"], open_timeout=3000) as d:
            d.timeout = 3000
            d.write_termination = "\n"
            d.read_termination = None
            yield verified(d, kind, cfg, active)


def verified(d, kind, cfg, active):
    idn = d.query("*IDN?").strip()
    manufacturer, model, serial, firmware = (part.strip() for part in idn.split(",", 3))
    if (
        manufacturer.upper().removeprefix(":") != "TEKTRONIX"
        or not re.fullmatch(_MODELS[kind], model)
        or serial != cfg["serial"]
        or not firmware
        or (active and firmware != cfg["firmware"])
    ):
        raise PermissionError("unapproved instrument or firmware: " + idn)
    return (
        d,
        {
            "idn": idn,
            "kind": kind,
            "model": model,
            "serial": serial,
            "firmware": firmware,
            "visa": cfg["visa"],
        },
    )


def probe(kind: str) -> dict:
    """Explicitly requested, allowlisted *IDN? only."""
    with _open(kind) as (_, identity):
        return identity


def _guard(confirm, cancel):
    if os.getenv("AUTODAQ_PERMISSION") != "supervised" or not callable(confirm):
        raise PermissionError("requires AUTODAQ_PERMISSION=supervised and local operator approval")
    _check_cancel(cancel)


def _check_cancel(cancel):
    if cancel is not None and (cancel() if callable(cancel) else cancel.is_set()):
        raise InterruptedError("cancelled")


def _log(path, status, **fields):
    with path.open("a", encoding="utf-8") as f:
        print(
            json.dumps(dict(utc=now(), status=status, **fields), ensure_ascii=False, allow_nan=False),
            file=f,
        )
        f.flush()
        os.fsync(f.fileno())


def _read(d, commands):
    return {k: d.query(k + "?").strip().upper() for k in commands}


def _require(actual, expected):
    for cmd, wanted in expected.items():
        if isinstance(wanted, str):
            ok = actual[cmd] == wanted
        elif isinstance(wanted, tuple):
            ok = actual[cmd] in wanted
        else:
            ok = math.isclose(float(actual[cmd]), wanted, rel_tol=1e-8, abs_tol=0)
        if not ok:
            raise RuntimeError(f"{cmd} readback {actual[cmd]!r} expected {wanted}")


@contextmanager
def _authorized(d, base, identity, action, before, proposed, limits, stop, confirm, cancel):
    from .operation_guard import protect, require_clear

    require_clear("Tektronix", identity["serial"])
    plan = dict(action=action, **identity, before=before, proposed=proposed, limits=limits)
    _guard(confirm, cancel)
    if confirm(deepcopy(plan)) is not True:
        raise PermissionError("operator declined")
    _guard(confirm, cancel)
    if d.query("*IDN?").strip() != identity["idn"] or _read(d, before) != before:
        raise RuntimeError("instrument or settings changed while waiting for approval")
    directory = unique(base, action)
    audit = directory / "audit.jsonl"
    _log(audit, "approved", **plan)
    _guard(confirm, cancel)
    try:
        with protect("Tektronix", identity["serial"], action, directory) as confirmed:
            try:
                yield directory
            finally:
                # Do not touch the filesystem or poll cancellation until shutdown has been attempted.
                cmd, value = stop
                try:
                    d.write(cmd + " " + value)
                    _require(_read(d, [cmd]), {cmd: 0})
                except BaseException as exc:
                    try:
                        d.write(cmd + " " + value)
                        _require(_read(d, [cmd]), {cmd: 0})
                    except BaseException as retry:
                        exc.add_note("shutdown retry failed: " + str(retry))
                    else:
                        raise RuntimeError(f"{cmd} 第二次关断才获确认，请复核仪器状态") from exc
                    raise RuntimeError(f"未确认 {cmd} 已关闭，请立即在仪器面板检查并手动关闭！") from exc
                after = _read(d, before)
                _log(audit, "after", settings=after)
                _require(after, {cmd: 0})
                if identity["kind"] == "generator":
                    _afg_error(d)
                confirmed()
    except BaseException as exc:
        exc.add_note(str(audit))
        try:
            _log(audit, "failed", error=repr(exc))
        except OSError as err:
            exc.add_note(str(err))
        raise
    _log(audit, "complete")


def _number(value, low, high):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError(f"must be in [{low}, {high}]")


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"integer in [{low}, {high}] required")


def _scope_shot(d, expected, points, timeout_s, cancel):
    _check_cancel(cancel)
    _require(_read(d, expected), expected)
    deadline = time.monotonic() + timeout_s
    d.write("ACQ:STATE RUN")
    while True:
        _check_cancel(cancel)
        state = int(d.query("ACQ:STATE?"))
        if time.monotonic() >= deadline:
            raise TimeoutError("single sequence timed out")
        if not state:
            break
        time.sleep(0.05)
    _require(_read(d, ["*OPC", "ACQ:NUMACQ"]), {"*OPC": 1, "ACQ:NUMACQ": 1})
    _require(_read(d, expected), expected)
    return read_curve(d, points)


def read_curve(d, points):
    fmt = {"PT_FMT": "Y", "XUNIT": ('"S"', "S"), "YUNIT": ('"V"', "V"), "BN_FMT": "RI", "BYT_NR": 1}
    scale = ("XINCR", "XZERO", "PT_OFF", "YMULT", "YZERO", "YOFF")
    pre = {k: d.query("WFMOUTPRE:" + k + "?").strip().upper() for k in (*fmt, *scale)}
    _require(pre, fmt)
    dt, x0, ref, gain, zero, offset = [float(pre[k]) for k in scale]
    if not all(math.isfinite(float(pre[k])) for k in scale) or dt <= 0 or gain <= 0 or ref != 0:
        raise ValueError("invalid WFMOUTPRE")
    codes = d.query_binary_values("CURVE?", datatype="b", container=np.array, header_fmt="ieee")
    if codes.shape != (points,) or codes.dtype != np.int8:
        raise ValueError("wrong CURVE? length or encoding")
    volts = (codes.astype(np.float64) - offset) * gain + zero
    if not np.isfinite(volts).all():
        raise ValueError("invalid voltage scaling")
    return {"dt_s": dt, "x_origin_s": x0, "preamble": pre}, codes, volts


def capture_scope(
    base="data", channel=1, points=10000, shots=1, timeout_s=10.0, *, confirm=None, cancel=None
) -> dict:
    """Acquire separate, fresh single sequences from one selected voltage input."""
    _integer(channel, 1, 4)
    _integer(points, 32, 1_000_000)
    _integer(shots, 1, 100_000)
    _number(timeout_s, 0.1, 300)
    _guard(confirm, cancel)
    limits = dict(channel=channel, points=points, shots=shots, trigger_timeout_s=timeout_s)
    with _open("scope", True) as (d, identity):
        if identity["model"].startswith("MDO3") and channel > int(identity["model"][-1]):
            raise ValueError("channel unavailable")
        ch = f"CH{channel}"
        fixed = {
            "HEADER": 0,
            "ACQ:STATE": 0,
            "ACQ:MODE": ("SAM", "SAMPLE"),
            "TRIG:A:MODE": ("NORM", "NORMAL"),
            "SEL:" + ch: 1,
        }
        settings = {
            "ACQ:STOPA": "SEQ",
            "DATA:SOURCE": ch,
            "DATA:ENCDG": "RIBINARY",
            "DATA:WIDTH": 1,
            "DATA:START": 1,
            "DATA:STOP": points,
        }
        before = _read(
            d, [*fixed, *settings, "HOR:RECO", ch + ":SCA", ch + ":COUP", ch + ":POS", ch + ":OFFS"]
        )
        _require(before, fixed)
        if int(before["HOR:RECO"]) < points:
            raise ValueError("record shorter than requested")
        proposed = dict(settings, sequence="RUN per shot, final STOP; transfer settings retained")
        with (
            _authorized(
                d,
                base,
                identity,
                "capture_scope",
                before,
                proposed,
                limits,
                ("ACQ:STATE", "STOP"),
                confirm,
                cancel,
            ) as folder,
            ExitStack() as stack,
        ):
            for cmd, value in settings.items():
                d.write(f"{cmd} {value}")
            expected = {
                **before,
                **fixed,
                **settings,
                "ACQ:STOPA": ("SEQ", "SEQUENCE"),
                "DATA:ENCDG": ("RIB", "RIBINARY"),
            }
            path = folder / "scope.h5"
            for n in range(shots):
                cal, codes, volts = _scope_shot(d, expected, points, timeout_s, cancel)
                if n == 0:
                    initial = cal
                    meta = dict(
                        **identity,
                        **cal,
                        **limits,
                        waveform_schema="labflow.waveform.v1",
                        sample_rate_hz=1 / cal["dt_s"],
                        format="Tektronix MDO",
                        unit="V",
                        trace="volts",
                        trace_units={"volts": "V", "scope_codes": "code"},
                        before=before,
                        trace_identity=ch + " DATA RIBINARY 1 byte",
                        settings=settings,
                    )
                    archive = stack.enter_context(Archive(path, meta))
                elif cal != initial:
                    raise ValueError("waveform calibration changed")
                archive.append([dict(channel_id=channel, scope_codes=codes, volts=volts)])
            _check_cancel(cancel)
    if verify(path)["rows"] != shots:
        raise RuntimeError("archive count mismatch")
    return dict(
        **identity,
        **limits,
        path=str(path),
        audit=str(folder / "audit.jsonl"),
        dt_s=initial["dt_s"],
        x_origin_s=initial["x_origin_s"],
        trace="volts",
        unit="V",
        rows=shots,
    )


def _burst_plan(channel, shape, hz, vpp, offset_v, seconds):
    _integer(channel, 1, 2)
    if shape not in ("SIN", "SQU", "RAMP"):
        raise ValueError("SIN, SQU or RAMP required")
    _number(hz, 1, 1_000_000)
    _number(vpp, 0.02, 1.0)
    _number(offset_v, 0, 0)
    _number(seconds, 0.05, 10)
    cycles = round(hz * seconds)
    if not 1 <= cycles <= 1_000_000 or not math.isclose(hz * seconds, cycles, abs_tol=1e-8, rel_tol=0):
        raise ValueError("duration must span 1..1000000 integer cycles")
    limit = float(os.getenv("AUTODAQ_MAX_PEAK_V", "0"))
    if not vpp / 2 <= limit <= 0.5:
        raise PermissionError("require Vpp/2 <= AUTODAQ_MAX_PEAK_V <= 0.5 at 50 ohm")
    return dict(
        channel=channel,
        shape=shape,
        hz=hz,
        vpp=vpp,
        offset_v=offset_v,
        seconds=seconds,
        cycles=cycles,
        max_peak_v=limit,
        load_ohms=50,
    )


def _afg_error(d):
    result = d.query("SYST:ERR?").strip()
    if int(result.split(",")[0]) != 0:
        raise RuntimeError("AFG: " + result)


def generator_step(
    base="data",
    channel=1,
    shape="SIN",
    hz=1000.0,
    vpp=0.1,
    offset_v=0.0,
    seconds=1.0,
    *,
    confirm=None,
    cancel=None,
) -> dict:
    """Operator-attended, hardware counted burst. Never enable continuous output."""
    limits = _burst_plan(channel, shape, hz, vpp, offset_v, seconds)
    _guard(confirm, cancel)
    with _open("generator", True) as (d, identity):
        n = int(identity["model"][-1])
        if channel > n:
            raise ValueError("channel unavailable")
        s = f"SOUR{channel}:"
        out = f"OUTP{channel}:STAT"
        fixed = {f"OUTP{i}:STAT": 0 for i in range(1, n + 1)}
        if n > 1:
            for i in (1, 2):
                for key in ("VOLT", "FREQ", "PHAS"):
                    fixed[f"SOUR{i}:{key}:CONC"] = 0
        fixed.update(
            {
                "TRIG:SOUR": "EXT",
                f"OUTP{channel}:IMP": 50,
                f"OUTP{channel}:POL": "NORM",
                s + "RMOD": "BURS",
                s + "BURS:STAT": 1,
                s + "BURS:MODE": "TRIG",
                s + "BURS:IDLE": "DC",
                s + "BURS:TDEL": 0,
                s + "VOLT:UNIT": "VPP",
                s + "VOLT:OFFS": 0,
                s + "FREQ:MODE": "CW",
                s + "COMB:FEED": ('""', '" "'),
            }
        )
        settings = {
            s + "FUNC:SHAP": shape,
            s + "FREQ": hz,
            s + "VOLT": vpp,
            s + "BURS:NCYC": limits["cycles"],
        }
        before = _read(d, [*fixed, *settings])
        _require(before, fixed)
        proposed = dict(
            settings,
            sequence=f"{out} ON, *TRG once, {out} OFF; settings retained",
            acknowledge="确认现场值守、Basic 模式、50 Ω 实际负载，断开外触发输入，允许读取错误队列，通信中断时立即手动关断",
        )
        with _authorized(
            d, base, identity, "generator_step", before, proposed, limits, (out, "OFF"), confirm, cancel
        ) as folder:
            _afg_error(d)
            for cmd, value in settings.items():
                _check_cancel(cancel)
                d.write(f"{cmd} {value}")
            _require(_read(d, ["*OPC"]), {"*OPC": 1})
            actual = _read(d, before)
            _require(actual, {**fixed, **settings})
            if float(actual[s + "VOLT"]) / 2 > limits["max_peak_v"]:
                raise RuntimeError("readback exceeds local peak limit")
            _afg_error(d)
            _log(folder / "audit.jsonl", "configured", settings=actual)
            _guard(confirm, cancel)
            if (
                _burst_plan(channel, shape, hz, vpp, offset_v, seconds) != limits
                or _read(d, before) != actual
            ):
                raise RuntimeError("AFG settings changed")
            _check_cancel(cancel)
            d.write(out + " ON")
            _require(_read(d, [out]), {out: 1})
            _check_cancel(cancel)
            d.write("*TRG")
            deadline = time.monotonic() + seconds
            while (remaining := deadline - time.monotonic()) > 0:
                _check_cancel(cancel)
                time.sleep(min(0.02, remaining))
    return dict(
        **identity,
        **limits,
        output=False,
        path=str(folder / "audit.jsonl"),
        trigger_sent=True,
        emission_verified=False,
    )
