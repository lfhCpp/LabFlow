import numpy as np
from scipy import ndimage, signal


def baseline(x, pre):
    a = np.asarray(x, dtype=float)
    if not 3 <= pre < a.shape[-1] or not np.isfinite(a).all():
        raise ValueError("invalid baseline interval or samples")
    b = a[..., :pre]
    return b.mean(-1), b.std(-1)


def correct(x, pre, sign=1):
    if sign not in (-1, 1):
        raise ValueError("polarity must be +1 or -1")
    mu, _ = baseline(x, pre)
    return (x - mu[..., None]) * sign


def pole_zero(x, tau):
    if tau < 0 or not np.isfinite(tau):
        raise ValueError("tau must be nonnegative")
    x = np.asarray(x, float)
    if tau == 0:
        return x
    return x - np.expm1(-1 / tau) * (np.cumsum(x, axis=-1) - x)


def delay(x, n):
    y = np.zeros_like(x)
    if n == 0:
        return x
    y[..., n:] = x[..., :-n]
    return y


def trapezoid(x, rise, flat, tau=0):
    if rise < 1 or flat < 0 or rise * 2 + flat >= np.shape(x)[-1]:
        raise ValueError("invalid shaping window")
    s = np.cumsum(pole_zero(x, tau), axis=-1)
    a = (s - delay(s, rise)) / rise
    return a - delay(a, rise + flat)


def filter_trace(x, method, width, template=None):
    if not 1 <= width < len(x):
        raise ValueError("invalid filter width")
    x = np.asarray(x, float)
    if method == "moving":
        return ndimage.uniform_filter1d(x, width)
    if method == "savgol":
        return signal.savgol_filter(x, width, 2)
    if method == "gaussian":
        return ndimage.gaussian_filter1d(x, width)
    if method == "crrc":
        from labflow import crpz_rc

        return crpz_rc(x, cr=width, rc=width, order=1)
    if method == "crrc_legacy_exp":
        a = np.exp(-1 / width)
        return signal.lfilter([1 - a], [1, -a], signal.lfilter([a, -a], [1, -a], x))
    if method == "matched":
        if template is None or np.linalg.norm(template) == 0:
            raise ValueError("measured reference required")
        return signal.correlate(x, template, mode="same") / np.dot(template, template)
    raise ValueError(method)


def features(x, pre=128, rise=32, flat=12, tau=0, sign=1, *, shaper=None, pileup_distance=None):
    from labflow.waveform import Shaper, process

    if shaper is None:
        shaper = Shaper(kind="trapezoid", rise=rise, flat=flat, pz=tau or None)
    result = process(x, shaper, pre=pre, sign=sign)
    b, r = result["baseline"], result["rms"]
    z, h = result["corrected"], result["shaped"]
    height, i = result["height"], result["peak_index"]
    if pileup_distance is None:
        pileup_distance = shaper.rise + shaper.flat if shaper.kind == "trapezoid" else 16
    if type(pileup_distance) is not int or pileup_distance < 1:
        raise ValueError("invalid pileup distance")
    count = [
        len(signal.find_peaks(a[pre:], prominence=max(7 * s, 0.1 * a.max()), distance=pileup_distance)[0])
        for a, s in zip(z, r, strict=True)
    ]
    tail = max(4, len(z[0]) // 20)
    return dict(
        baseline=b,
        noise=r,
        height=height,
        peak_sample=i,
        integral=z[:, pre:].sum(-1),
        amplitude=z[:, pre:].max(-1),
        pileup=np.array(count) > 1,
        tail_residual=h[:, -tail:].mean(-1),
        edge=i >= z.shape[1] - 1,
    ), h
