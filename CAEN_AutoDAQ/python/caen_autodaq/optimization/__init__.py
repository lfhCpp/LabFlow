"""Offline only. A fixed ROI is required to reduce peak switching."""

import time
from itertools import product

import numpy as np
from scipy import optimize

from ..analysis import provenance, selections
from ..signal_processing import correct, trapezoid
from ..spectroscopy import fit
from ..storage import asjson, unique


def scan(
    path,
    roi,
    channel=0,
    trace="raw_adc",
    pre=128,
    sign=1,
    limits=((12, 48), (4, 16), (0, 0)),
    method="grid",
    steps=3,
    budget=15,
    limit=2048,
    bins=32,
    base="results",
    flags_zero=False,
):
    params = locals().copy()
    params.pop("path")
    params.pop("base")
    if (
        len(roi) != 2
        or roi[0] >= roi[1]
        or not 100 <= limit <= 50000
        or len(limits) != 3
        or not 2 <= steps <= 20
        or not 3 <= budget <= 500
    ):
        raise ValueError("invalid search domain")
    if any(lo < 0 or hi < lo for lo, hi in limits) or limits[0][0] < 1:
        raise ValueError("invalid shaping bounds")
    meta = provenance(path, params)
    trials = {}

    def evaluate(p, validation=False):
        key = tuple(int(round(np.clip(x, *lr))) for x, lr in zip(p, limits, strict=True))
        if not validation and key in trials:
            return trials[key]
        t = time.monotonic()
        heights = []
        rms = []
        drift = []
        peak_index = []
        for group, x in selections(path, channel, trace, limit=limit, flags_zero=flags_zero):
            take = np.array([r["event_id"] % 5 == 0 for r in group]) == validation
            if not take.any():
                continue
            z = correct(x[take], pre, sign)
            y = trapezoid(z, *key)
            if 2 * key[0] + key[1] >= pre:
                raise ValueError("increase baseline window for shaped-noise measurement")
            rms.extend(y[:, 2 * key[0] + key[1] - 1 : pre].std(1))
            drift.extend(x[take, :pre].mean(1))
            heights.extend(y[:, pre:].max(1))
            peak_index.extend(y[:, pre:].argmax(1))
        if not heights:
            raise ValueError("empty split")
        d = dict(
            parameters=key,
            n=len(heights),
            noise=float(np.median(rms)),
            baseline_sd=float(np.std(drift)),
            median_peak_index=pre + float(np.median(peak_index)),
            seconds=time.monotonic() - t,
        )
        try:
            s, _ = fit(heights, bins, roi)
            if not s["accepted"]:
                raise ValueError(", ".join(s["reasons"]))
            peak = s["peaks"][0]
            if (
                not roi[0] < peak["centroid"] < roi[1]
                or peak["fwhm"] > roi[1] - roi[0]
                or peak["resolution_se_pct"] >= peak["resolution_pct"]
            ):
                raise ValueError("unconstrained fit")
            d.update(peak, entries=s["entries"], reduced_chi2=s["reduced_chi2"])
        except (ValueError, RuntimeError) as exc:
            d["error"] = str(exc)
        if not validation:
            trials[key] = d
        return d

    def score(p):
        return evaluate(p).get("resolution_pct", 1e9)

    active = [i for i, (a, b) in enumerate(limits) if a != b]

    def expand(xs):
        p = [a for a, b in limits]
        for i, x in zip(active, xs, strict=True):
            p[i] = x
        return p

    bounds = [limits[i] for i in active]
    if method not in ("grid", "pareto", "bayes", "de", "nelder"):
        raise ValueError("unknown optimizer")
    if method in ("grid", "pareto") or not active:
        for p in product(*[np.unique(np.rint(np.linspace(a, b, steps))) for a, b in limits]):
            score(p)
    elif method == "bayes":
        from skopt import gp_minimize

        gp_minimize(
            lambda p: score(expand(p)),
            [tuple(map(int, b)) for b in bounds],
            n_calls=budget,
            n_initial_points=min(5, budget),
            random_state=0,
        )
    elif method == "de":
        optimize.differential_evolution(
            lambda p: score(expand(p)),
            bounds,
            maxiter=max(1, budget // max(5, len(active) * 4) - 1),
            popsize=4,
            seed=0,
            polish=False,
        )
    else:
        mid = np.mean(bounds, axis=1)
        simplex = np.vstack([mid, mid + np.diag(np.maximum(1, np.ptp(bounds, axis=1) / 4))])
        optimize.minimize(
            lambda p: score(expand(p)),
            mid,
            bounds=bounds,
            method="Nelder-Mead",
            options={"maxfev": budget, "initial_simplex": simplex},
        )
    good = sorted((d for d in trials.values() if "error" not in d), key=lambda d: d["resolution_pct"])
    front = []
    best = float("inf")
    for d in good:
        if d["noise"] < best:
            front.append(d)
            best = d["noise"]
    winner = good[0] if good else None
    validation = evaluate(winner["parameters"], True) if winner else None
    output = unique(base, "optimization") / "scan.json"
    output.write_text(
        asjson(
            dict(
                **meta,
                trials=list(trials.values()),
                pareto=front,
                winner=winner,
                validation=validation,
                split="source event_id modulo 5 equals 0 reserved",
            )
        )
    )
    return dict(
        path=str(output),
        candidates=len(trials),
        valid=len(good),
        winner=winner,
        validation=validation,
        pareto_size=len(front),
    )
