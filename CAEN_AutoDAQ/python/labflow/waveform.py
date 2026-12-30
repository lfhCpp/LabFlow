"""Digital CR(PZ)–RC^m after Lu et al. (2026), JINST 21 P01018, §3.7 (3.4)–(3.5).

No hardware dependency. Arrays may have arbitrary leading axes. Unless a sample period
is specified, the time unit is one sample. Independent records start with zero state.
"""

from dataclasses import asdict, dataclass, field
from numbers import Real

import numpy as np
from scipy.signal import lfilter

DEFAULT_SHAPING_US = 0.5


def _positive(x, name):
    if isinstance(x, (bool, np.bool_)) or not isinstance(x, Real) or not np.isfinite(x) or x <= 0:
        raise ValueError(f"{name} must be positive and finite")
    return float(x)


def sample_period(*, dt_s=None, sample_rate_hz=None):
    """Interval of stored samples in seconds. No board or probe assumptions."""
    dt = _positive(dt_s, "dt_s") if dt_s is not None else None
    if sample_rate_hz is not None:
        period = _positive(1.0 / _positive(sample_rate_hz, "sample_rate_hz"), "sample interval")
        if dt is not None and not np.isclose(dt, period, rtol=1e-8, atol=0):
            raise ValueError("sample rate conflicts with dt_s / 采样率与采样间隔不一致")
        dt = period if dt is None else dt
    return dt


def rate_hz(dt_s):
    """Express a period in Hz without round-trip noise at integer instrument rates."""
    rate = 1.0 / _positive(dt_s, "dt_s")
    if not np.isfinite(rate):
        raise ValueError("non-finite sample rate")
    return float(round(rate)) if abs(round(rate) - rate) <= np.spacing(rate) else rate


def recorded_period(metadata, dt_s=None):
    """Reconcile caller and recorded timebase, preserving the measured interval."""
    recorded = sample_period(dt_s=metadata.get("dt_s"), sample_rate_hz=metadata.get("sample_rate_hz"))
    if dt_s is not None and recorded is not None and not np.isclose(recorded, dt_s, rtol=1e-8, atol=0):
        raise ValueError("sample interval mismatch / 输入采样率与记录的时基不一致")
    return recorded if recorded is not None else dt_s


def microseconds(spec):
    """Canonical physical CR-RC request, or None for an explicit sample-domain shaper."""
    if not isinstance(spec, dict) or spec.get("kind") != "crrc" or {"cr", "rc", "pz"} & spec.keys():
        return None
    if set(spec) - {"kind", "cr_us", "shaping_us", "pz_us", "order"}:
        raise ValueError("invalid CR-RC fields")
    order = spec.get("order", 4)
    if type(order) is not int or not 1 <= order <= 16:
        raise ValueError("order must be 1..16")
    rc = _positive(spec.get("shaping_us", DEFAULT_SHAPING_US), "shaping_us")
    cr = _positive(spec.get("cr_us", rc), "cr_us")
    pz = spec.get("pz_us")
    return dict(
        kind="crrc",
        cr_us=cr,
        shaping_us=rc,
        pz_us=_positive(pz, "pz_us") if pz is not None else None,
        order=order,
    )


def physical_label(spec):
    pz = f" PZ {spec['pz_us']:g} μs" if spec["pz_us"] is not None else ""
    return f"CR {spec['cr_us']:g} μs · RC {spec['shaping_us']:g} μs × {spec['order']}" + pz


def _array(x):
    a = np.asarray(x)
    if (
        a.dtype.kind not in "uif"
        or a.ndim < 1
        or a.shape[-1] < 2
        or not a.size
        or not np.isfinite(a).all()
    ):
        raise ValueError("expected finite real records on the sample axis")
    return np.asarray(a, dtype=np.float64)


def timing(t):
    t = _array(t)
    if t.ndim != 1:
        raise ValueError("time must be 1D")
    d = np.diff(t)
    dt = np.median(d)
    if dt <= 0 or not np.allclose(d, dt, rtol=1e-5, atol=0):
        raise ValueError("only uniform increasing timestamps are supported")
    return float(dt)


def coefficients(*, cr, rc, pz=None, dt=1.0):
    """cr = R1*C1, rc = R2*C2, pz = Rpz*C1. Use one common unit, including dt."""
    dt = _positive(dt, "dt")
    k1 = 0.0 if pz is None else dt / _positive(pz, "pz")
    k2 = dt / _positive(cr, "cr")
    k3 = 1 / (1 + dt / _positive(rc, "rc"))
    if not (np.isfinite(k1 + k2) and 0 < k3 < 1 and k2 > 0):
        raise ValueError("ill-conditioned CR/RC parameters")
    return dict(k1=k1, k2=k2, k3=k3)


def crpz_rc(
    x,
    *,
    cr=None,
    rc=None,
    pz=None,
    dt=None,
    order=4,
    stages=False,
    shaping_us=None,
    cr_us=None,
    pz_us=None,
    dt_s=None,
    sample_rate_hz=None,
):
    """Filter corrected samples. Use sample_rate_hz or dt_s for physical times (default 0.5 μs).

    The original cr/rc/pz/dt interface uses one shared unit, defaulting to sample counts.
    stages=True returns (CR, RC1, ..., RCm).
    """
    if type(order) is not int or not 1 <= order <= 16:
        raise ValueError("order must be 1..16")
    if any(v is not None for v in (shaping_us, cr_us, pz_us, dt_s, sample_rate_hz)):
        if any(v is not None for v in (cr, rc, pz, dt)):
            raise ValueError("do not mix sample parameters with μs settings")
        shaper = Shaper.from_us(
            shaping_us=DEFAULT_SHAPING_US if shaping_us is None else shaping_us,
            cr_us=cr_us,
            pz_us=pz_us,
            order=order,
            dt_s=dt_s,
            sample_rate_hz=sample_rate_hz,
        )
        cr, rc, pz = shaper.cr, shaper.rc, shaper.pz
    k = coefficients(cr=cr, rc=rc, pz=pz, dt=1.0 if dt is None else dt)
    u = _array(x).copy()
    u[..., 0] = 0.0  # Eq 3.4 specifies x[n]=y[n]=0 for n<=0
    v = lfilter([1 + k["k1"], -1.0], [1 + k["k1"] + k["k2"], -1.0], u, axis=-1)
    history = [v] if stages else None
    for _ in range(order):
        v = lfilter([1 - k["k3"]], [1.0, -k["k3"]], v, axis=-1)
        if stages:
            history.append(v)
    if not np.isfinite(v).all():
        raise FloatingPointError("nonfinite filter output")
    return tuple(history) if stages else v


@dataclass(frozen=True)
class Shaper:
    """Resolved sample constants. Use from_us for physical CR-RC settings."""

    kind: str = "crrc"
    cr: float = 32
    rc: float = 16
    pz: float | None = None
    order: int = 4
    rise: int = 32
    flat: int = 12
    dt_s: float | None = field(default=None, compare=False, repr=False)

    def __post_init__(self):
        sample_period(dt_s=self.dt_s)
        if self.kind not in ("crrc", "trapezoid"):
            raise ValueError("unknown shaping method")
        if self.pz is not None:
            _positive(self.pz, "pz")
        if self.kind == "crrc":
            coefficients(cr=self.cr, rc=self.rc, pz=self.pz)
            if type(self.order) is not int or not 1 <= self.order <= 16:
                raise ValueError("order must be 1..16")
        elif type(self.rise) is not int or type(self.flat) is not int or self.rise < 1 or self.flat < 0:
            raise ValueError("invalid trapezoid")

    @classmethod
    def parse(cls, spec, *, dt_s=None, sample_rate_hz=None):
        dt = sample_period(dt_s=dt_s, sample_rate_hz=sample_rate_hz)
        physical = microseconds(spec)
        if physical is not None:
            return cls.from_us(dt_s=dt, **{k: v for k, v in physical.items() if k != "kind"})
        allowed = {
            "crrc": {"kind", "cr", "rc", "pz", "order"},
            "trapezoid": {"kind", "rise", "flat", "pz"},
        }
        if (
            not isinstance(spec, dict)
            or not isinstance(spec.get("kind"), str)
            or spec.get("kind") not in allowed
            or set(spec) - allowed[spec["kind"]]
        ):
            raise ValueError("invalid shaping fields")
        return cls(**spec)

    @classmethod
    def from_us(
        cls,
        *,
        shaping_us=DEFAULT_SHAPING_US,
        cr_us=None,
        pz_us=None,
        order=4,
        dt_s=None,
        sample_rate_hz=None,
    ):
        """shaping_us is each RC stage's time constant. Keep fractional sample constants."""
        dt = sample_period(dt_s=dt_s, sample_rate_hz=sample_rate_hz)
        if dt is None:
            raise ValueError(
                "μs 成形需要实际采样率 (sample_rate_hz) 或采样间隔 (dt_s)，也可选择采样点模式"
            )
        per_us = 1.0 / (dt * 1e6)
        rc = _positive(shaping_us, "shaping_us") * per_us
        return cls(
            cr=rc if cr_us is None else _positive(cr_us, "cr_us") * per_us,
            rc=rc,
            pz=_positive(pz_us, "pz_us") * per_us if pz_us is not None else None,
            order=order,
            dt_s=dt,
        )

    def spec_us(self, dt_s=None):
        dt = recorded_period({"dt_s": self.dt_s}, sample_period(dt_s=dt_s))
        if dt is None or self.kind != "crrc":
            return None
        per_us = 1.0 / (dt * 1e6)
        return dict(
            kind="crrc",
            shaping_us=self.rc / per_us,
            cr_us=self.cr / per_us,
            pz_us=self.pz / per_us if self.pz is not None else None,
            order=self.order,
        )

    @classmethod
    def from_seconds(cls, *, dt_s, cr_s, rc_s, pz_s=None, order=4):
        dt = _positive(dt_s, "dt_s")
        return cls(
            cr=cr_s / dt, rc=rc_s / dt, pz=pz_s / dt if pz_s is not None else None, order=order, dt_s=dt
        )

    def spec(self):
        keys = ["kind", "pz"] + (["cr", "rc", "order"] if self.kind == "crrc" else ["rise", "flat"])
        d = asdict(self)
        return {k: d[k] for k in keys}

    @property
    def label(self):
        if self.kind == "crrc" and self.dt_s is not None:
            return physical_label(self.spec_us())
        pz = f" PZ {self.pz:g}" if self.pz is not None else ""
        if self.kind == "trapezoid":
            return f"Trap {self.rise}/{self.flat}" + pz
        return f"CR {self.cr:g} · RC {self.rc:g} × {self.order}" + pz


def trapezoid(x, rise, flat, tau=0):
    """PZ-corrected difference of moving averages. tau=0 disables correction."""
    a = _array(x)
    if (
        type(rise) is not int
        or type(flat) is not int
        or rise < 1
        or flat < 0
        or 2 * rise + flat >= a.shape[-1]
    ):
        raise ValueError("invalid trapezoid window")
    if tau:
        tau = _positive(tau, "tau")
        a = a - np.expm1(-1 / tau) * (a.cumsum(-1) - a)
    s = a.cumsum(-1)
    m = s.copy()
    m[..., rise:] -= s[..., :-rise]
    y = m.copy()
    y[..., rise + flat :] -= m[..., : -(rise + flat)]
    return y / rise


def shape(x, shaper):
    if shaper.kind == "trapezoid":
        return trapezoid(x, shaper.rise, shaper.flat, shaper.pz or 0.0)
    return crpz_rc(x, cr=shaper.cr, rc=shaper.rc, pz=shaper.pz, order=shaper.order)


def process(samples, shaper, *, pre, sign=1, stop=None):
    """Return baseline, RMS, corrected waveform, shaped waveform, peak height and index."""
    a = _array(samples)
    if stop is None:
        stop = a.shape[-1]
    if not 3 <= pre < stop <= a.shape[-1] or sign not in (-1, 1):
        raise ValueError("invalid polarity or analysis interval")
    b = a[..., :pre]
    mu = b.mean(-1)
    z = sign * (a - mu[..., None])
    y = shape(z, shaper)
    idx = y[..., pre:stop].argmax(-1) + pre
    return dict(
        baseline=mu,
        rms=b.std(-1),
        corrected=z,
        shaped=y,
        height=np.take_along_axis(y, idx[..., None], -1)[..., 0],
        peak_index=idx,
    )


def leading_edge(corrected, pre):
    """Last rising 10/50/90% crossings before the main peak, in interpolated sample indices."""
    x = np.asarray(corrected)
    if (
        x.ndim != 1
        or x.dtype.kind not in "uif"
        or type(pre) is not int
        or not 1 <= pre < len(x) - 1
        or not np.isfinite(x).all()
    ):
        raise ValueError("expected one finite corrected trace and valid pre")
    x = x.astype(float, copy=False)
    peak = pre + int(np.argmax(x[pre:]))
    if peak in (pre, len(x) - 1) or x[peak] <= 0:
        return None
    out = {}
    for percent in (10, 50, 90):
        level = x[peak] * percent / 100
        below = np.flatnonzero(x[pre - 1 : peak] < level)
        if not len(below):
            return None
        j = int(below[-1]) + pre - 1
        out["t" + str(percent)] = float(j + (level - x[j]) / (x[j + 1] - x[j]))
    if not out["t10"] < out["t50"] < out["t90"]:
        return None
    out["rise"] = out["t90"] - out["t10"]
    return out
