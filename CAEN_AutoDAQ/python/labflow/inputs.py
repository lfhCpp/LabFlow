"""Shared waveform adapters. Never infer a timebase, hardware model or trace provenance."""

import csv
import hashlib
from pathlib import Path

import h5py
import numpy as np

from .waveform import rate_hz, recorded_period, sample_period, timing


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _indices(channel):
    if channel is not None and (type(channel) is not int or channel < 0):
        raise ValueError("invalid channel")


def read_trace(
    path,
    *,
    trace="raw_adc",
    row=0,
    channel=None,
    time_column="seconds",
    dt_s=None,
    sample_rate_hz=None,
    unit=None,
):
    """Open one physical record, named CSV time/value columns, or an explicit HDF5 vector/matrix."""
    _indices(channel)
    path = Path(path).expanduser().resolve()
    if row < 0:
        raise ValueError("negative row")
    dt_s = sample_period(dt_s=dt_s, sample_rate_hz=sample_rate_hz)
    clock = "provided" if dt_s is not None else "unknown"
    meta = {"path": str(path), "row": row, "trace": trace}
    t = None
    if path.suffix.lower() == ".csv":
        if row or channel is not None:
            raise ValueError("CSV is one record, choose its signal column by name")
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            for names in reader:
                cols = [n.strip() for n in names]
                if trace in cols and time_column in cols:
                    break
            else:
                raise ValueError("missing time and signal headers")
            if cols.count(trace) != 1 or cols.count(time_column) != 1 or trace == time_column:
                raise ValueError("ambiguous CSV columns")
            i, j = cols.index(time_column), cols.index(trace)
            records = [(float(r[i]), float(r[j])) for r in reader if r and any(c.strip() for c in r)]
        if len(records) < 2:
            raise ValueError("empty CSV")
        t, x = np.asarray(records).T
        meta.update(format="CSV", time_column=time_column)
    else:
        with h5py.File(path, "r") as f:
            if f.attrs.get("sim") or f.attrs.get("simulation"):
                raise ValueError("only measured data supported")
            if f.attrs.get("schema") == "caen-autodaq-1":
                from caen_autodaq.storage import metadata, rows

                if f.attrs["state"] != "closed":
                    raise ValueError("requires closed archive")
                if trace not in f["waveforms"]:
                    raise ValueError("waveform missing")
                r = rows(f, row, row + 1, {"channel_id", "board", "probe", "analog_probe", trace})
                if not r or trace not in r[0]:
                    raise ValueError("row has no requested trace")
                x = r[0].pop(trace)
                meta.update(r[0])
                if channel is not None and meta["channel_id"] != channel:
                    raise ValueError("channel mismatch")
                info = metadata(f)
                if info.get("sim") or info.get("simulation"):
                    raise ValueError("only measured data supported")
                meta.update(
                    waveform_schema=info.get("waveform_schema"),
                    model=info.get("model"),
                    serial=info.get("serial"),
                    format=info.get("format", "archive"),
                    trace_identity=info.get("trace_identity", "unverified"),
                )
                native = recorded_period(info)
                if info.get("x_origin_s") is not None:
                    meta["time_origin_s"] = float(info["x_origin_s"])
                if native is not None:
                    dt_s = recorded_period(info, dt_s)
                    clock = "archive"
                native_unit = info.get("trace_units", {}).get(trace, info.get("unit"))
                if native_unit and unit and native_unit != unit:
                    raise ValueError("unit mismatch")
                unit = unit or native_unit
            else:
                ds = f[trace]
                if ds.attrs.get("sim") or ds.attrs.get("simulation"):
                    raise ValueError("only measured data supported")
                for attrs in (ds.attrs, f.attrs):
                    if "dt_s" in attrs or "sample_rate_hz" in attrs:
                        dt_s = recorded_period(attrs, dt_s)
                        clock = "HDF5"
                    if "unit" in attrs:
                        if unit and unit != attrs["unit"]:
                            raise ValueError("unit mismatch")
                        unit = str(attrs["unit"])
                    if "channel" in attrs:
                        if channel is not None and channel != attrs["channel"]:
                            raise ValueError("wrong channel")
                        channel = meta["channel_id"] = int(attrs["channel"])
                if channel is not None and "channel_id" not in meta:
                    raise ValueError("unknown/wrong channel")
                if ds.ndim == 2:
                    x = ds[row]
                elif ds.ndim == 1 and not row:
                    x = ds[:]
                else:
                    raise ValueError("select a 1D trace or a row of a 2D dataset")
                if time_column in f:
                    t = f[time_column][:] if f[time_column].ndim == 1 else f[time_column][row]
                if trace == "volts":
                    unit = unit or "V"
                meta.update(format="HDF5", instrument=str(f.attrs.get("idn", "unverified")))
    if t is not None:
        if len(t) != len(x):
            raise ValueError("axis length mismatch")
        actual = timing(t)
        if time_column == "sample":
            if actual != 1:
                raise ValueError("non-unit sample index")
            meta["sample_origin"] = float(t[0])
            actual = dt_s
        if dt_s is not None and not np.isclose(dt_s, actual, rtol=1e-5, atol=0):
            raise ValueError("sample interval conflicts with recorded axis")
        dt_s = actual
        if time_column != "sample":
            meta["time_origin_s"] = float(t[0])
            clock = "time_axis"
    if dt_s is not None and (dt_s <= 0 or not np.isfinite(dt_s)):
        raise ValueError("invalid sample interval")
    meta.update(
        unit=unit or "input units",
        dt_s=dt_s,
        sample_rate_hz=rate_hz(dt_s) if dt_s else None,
        timebase_source=clock,
        points=len(x),
        sha256=digest(path),
    )
    return np.asarray(x), meta


def measure(path, *, shaper=None, pre, sign=1, base="results", **source):
    from caen_autodaq.storage import asjson, unique
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from .waveform import Shaper, coefficients, leading_edge, process

    if shaper is None:
        shaper = {"kind": "crrc"}
    if isinstance(shaper, Shaper) and shaper.dt_s is not None:
        source["dt_s"] = recorded_period({"dt_s": shaper.dt_s}, source.get("dt_s"))
    x, m = read_trace(path, **source)
    s = shaper if isinstance(shaper, Shaper) else Shaper.parse(shaper, dt_s=m["dt_s"])
    p = process(x, s, pre=pre, sign=sign)
    values = {k: float(p[k]) for k in ("baseline", "rms", "height", "peak_index")}
    m.update(pre=pre, polarity=sign, shaper=s.spec(), shaper_us=s.spec_us(m["dt_s"]), **values)
    m["leading_edge_samples"] = leading_edge(p["corrected"], pre)
    if s.kind == "crrc":
        m["coefficients"] = coefficients(cr=s.cr, rc=s.rc, pz=s.pz)
    dt = m["dt_s"]
    if dt is not None:
        m["peak_time_s"] = m.get("time_origin_s", 0.0) + dt * m["peak_index"]
        if m["leading_edge_samples"]:
            m["rise_s"] = dt * m["leading_edge_samples"]["rise"]
    out = unique(base, "waveform")
    with h5py.File(out / "waveform.h5", "x") as f:
        f.attrs["metadata"] = asjson(m)
        f["input"] = x
        f["analysis/corrected"] = p["corrected"]
        f["analysis/shaped"] = p["shaped"]
    fig = Figure(figsize=(10, 5.4), layout="constrained")
    FigureCanvasAgg(fig)
    axes = fig.subplots(2, sharex=True)
    ix = np.arange(len(x))
    if dt is not None:
        ix = (m.get("time_origin_s", 0.0) + dt * ix) * 1e6
    for ax, v, color, title in zip(
        axes, [x, p["shaped"]], ["#126f73", "#ab4d2c"], [m["trace"], s.label], strict=True
    ):
        ax.plot(ix, v, color=color, lw=1.1)
        ax.set_title(title, loc="left")
        ax.axvspan(ix[0], ix[pre - 1], alpha=0.15, color="#7894a8")
        ax.grid(alpha=0.18)
        ax.set_ylabel(m["unit"])
    axes[-1].set_xlabel("Time (μs)" if dt else "Sample")
    axes[-1].plot(ix[int(m["peak_index"])], m["height"], "o", color="#ab4d2c")
    fig.savefig(out / "waveform.png", dpi=150)
    (out / "measurement.json").write_text(asjson(m))
    return dict(output=str(out), **m)


def waveform_window(path, row, trace, offset=0, count=1024):
    """Bounded read of one stored waveform, without filtering or time interpolation."""
    from caen_autodaq.storage import metadata, rows
    from caen_autodaq.storage.integrity import bounds

    if (
        any(type(x) is not int for x in (row, offset, count))
        or min(row, offset) < 0
        or not 1 <= count <= 8192
    ):
        raise ValueError("row and offset must be non-negative; count must be 1..8192")
    with h5py.File(path, "r") as f:
        if f.attrs.get("schema") != "caen-autodaq-1" or f.attrs.get("state") != "closed":
            raise ValueError("requires closed LabFlow archive")
        info = metadata(f)
        if any(src.get(k) for src in (f.attrs, info) for k in ("sim", "simulation")):
            raise ValueError("requires measured data")
        if row >= int(f.attrs["committed"]) or trace not in f["waveforms"].keys() or "/" in trace:
            raise ValueError("unknown row or trace")
        g = f["waveforms"][trace]
        lo, hi = bounds(g["event_id"], row, row + 1)
        if hi != lo + 1 or int(g["event_id"][lo]) != row:
            raise ValueError("row lacks unique trace")
        start = int(g["offset"][lo])
        size = int(g["length"][lo])
        if start < 0 or offset >= size or start + size > len(g["values"]):
            raise ValueError("invalid waveform range")
        end = min(size, offset + count)
        values = g["values"][start + offset : start + end]
        event = rows(f, row, row + 1, set(f["events"].keys()) - set(f["waveforms"].keys()))[0]
        dt = recorded_period(info)
        return dict(
            schema="labflow.waveform.v1",
            x_origin_s=info.get("x_origin_s"),
            sample_rate_hz=rate_hz(dt) if dt else None,
            model=info.get("model"),
            serial=info.get("serial"),
            path=str(Path(path).resolve()),
            row=row,
            event=event,
            trace=trace,
            offset=offset,
            next_offset=end if end < size else None,
            total_points=size,
            values=values.tolist(),
            dtype=str(values.dtype),
            unit=info.get("trace_units", {}).get(trace, info.get("unit")),
            dt_s=dt,
            timebase_source="metadata" if dt else "unknown",
            trace_identity=info.get("trace_identity"),
            source_state=info.get("source_state"),
        )
