import numpy as np

from ..signal_processing import correct, trapezoid
from . import synchronous


def pair(
    a, b, pre=128, rise=32, flat=12, tau=0, sign=1, threshold=25.0, window=6.0, offset=0.0, shaper=None
):
    if threshold <= 0 or window < 0:
        raise ValueError("invalid software gate")
    hits = []
    for x in (a, b):
        z = correct(np.asarray(x, float), pre, sign)
        above = z[:, pre:] >= threshold
        j = np.argmax(above, 1) + pre
        p = np.arange(len(j))
        left = z[p, j - 1]
        right = z[p, j]
        t = j - 1 + (threshold - left) / np.where(right > left, right - left, 1.0)
        if shaper is None:
            y = trapezoid(z, rise, flat, tau)
        else:
            from labflow import shape

            y = shape(z, shaper)
        e = np.where(np.arange(z.shape[1]) >= j[:, None], y, -np.inf).max(1)
        hits.append((above.any(1) & (left < threshold) & (e > 0), t, e))
    (va, ta, ea), (vb, tb, eb) = hits
    both = va & vb
    dt = tb - ta
    ok = both & (np.abs(dt - offset) <= window)
    return dict(dt=dt[both], a=ea[ok], b=eb[ok], paired=int(both.sum()), coincident=int(ok.sum()))


def correlation(path, a, b, limit=256, **params):
    group = synchronous(path, [a, b], limit)
    return pair(group[a], group[b], **params)
