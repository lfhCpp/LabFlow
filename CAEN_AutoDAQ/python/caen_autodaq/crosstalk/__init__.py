"""Only aligned waveform recording events may be used as synchronous traces."""

import numpy as np
from scipy import signal

from ..signal_processing import correct


def models(x, y, lag):
    if lag < 0 or lag > 64 or len(x) <= 2 * lag + 5:
        raise ValueError("invalid delay bound")
    idx = np.arange(lag + 1, len(x) - lag - 1)
    target = y[idx]
    deriv = np.gradient(x)
    if not target.std() or not x.std():
        raise ValueError("constant trace")
    out = {}
    for mode in ("proportional", "derivative", "combined"):
        best = None
        for a in range(-lag, lag + 1) if mode != "derivative" else [0]:
            for b in range(-lag, lag + 1) if mode != "proportional" else [0]:
                cols = [x[idx - a], deriv[idx - b], np.ones(len(idx))]
                m = np.column_stack(cols if mode == "combined" else [cols[int(mode == "derivative")]])
                beta, _, rank, _ = np.linalg.lstsq(m, target, rcond=None)
                if rank < len(beta):
                    continue
                residual = target - m @ beta
                rss = residual @ residual
                if best is not None and best["rss"] <= rss:
                    continue
                n = len(idx)
                k = rank + (2 if mode == "combined" else 1)
                ll = n * np.log(max(rss / n, np.finfo(float).tiny))
                best = dict(
                    rss=rss,
                    r2=1 - rss / (n * target.var()),
                    aic=ll + 2 * k,
                    bic=ll + k * np.log(n),
                    coefficients=beta.tolist(),
                    se=np.sqrt(
                        np.maximum(0, np.diag(np.linalg.pinv(m.T @ m)) * rss / (n - rank))
                    ).tolist(),
                    delays=[a, b] if mode == "combined" else [a if mode == "proportional" else b],
                )
        if best:
            out[mode] = best
    return out


def analyze(group, pre=128, lag=5):
    if len(group) < 2:
        raise ValueError("requires at least two synchronous physical channels")
    ids = sorted(group)
    a = np.stack([correct(np.asarray(group[c], float), pre) for c in ids])
    if a.ndim != 3:
        raise ValueError("expected channel × event × sample")
    dominant = np.abs(a[:, :, pre:]).max(-1).argmax(0)
    matrix = np.full((len(ids), len(ids)), np.nan)
    pairs = []
    means = {}
    for i, c in enumerate(ids):
        use = dominant == i
        if use.sum() < 2:
            continue
        src = a[i, use]
        x = src.mean(0)
        pk = x[np.abs(x).argmax()]
        if pk == 0:
            continue
        means[f"source_{c}"] = x
        for j, d in enumerate(ids):
            if i == j:
                continue
            v = a[j, use]
            y = v.mean(0)
            if not y.std():
                continue
            means[f"victim_{c}_{d}"] = y
            ratio = y[np.abs(y).argmax()] / pk
            matrix[i, j] = ratio
            cc = signal.correlate(y, x, mode="full")
            t = int(abs(cc).argmax()) - len(x) + 1
            trials = models(x, y, lag)
            halves = [
                models(u.mean(0), w.mean(0), lag)
                for u, w in zip(np.array_split(src, 2), np.array_split(v, 2), strict=True)
                if u.mean(0).std() and w.mean(0).std()
            ]
            pairs.append(
                dict(
                    source=c,
                    victim=d,
                    count=int(use.sum()),
                    peak_ratio=ratio,
                    polarity=int(np.sign(ratio)),
                    integral_ratio=y[pre:].sum() / x[pre:].sum() if x[pre:].sum() else None,
                    correlation=np.corrcoef(x, y)[0, 1],
                    lag_samples=t,
                    models=trials,
                    split_half_models=halves,
                )
            )
    if not pairs:
        raise ValueError("insufficient synchronous events for pairing")
    return dict(channels=ids, pairs=pairs, interpretation="Candidate response models only"), dict(
        matrix=matrix, noise_correlation=np.corrcoef(a[:, :, :pre].reshape(len(ids), -1)), **means
    )
