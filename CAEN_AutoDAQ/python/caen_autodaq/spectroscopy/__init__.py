"""Binned Poisson fits for measured spectra. All kernels integrate over bin edges."""

import numpy as np
from scipy import ndimage, optimize, signal, special

_FWHM = float(np.sqrt(8 * np.log(2)))
_SQRT_2PI = float(np.sqrt(2 * np.pi))
_MODEL = "poisson-integrated-gaussian-1"
# Operational gates, not calibrated significance tests. Report them with every fit.
_GATES = {
    "min_fwhm_bins": 2.0,
    "min_margin_sigma": 2.0,
    "min_area_over_se": 4.0,
    "max_relative_resolution_se": 0.4,
    "max_reduced_deviance": 2.5,
}


def _integer(value, lo, hi, label):
    if not isinstance(value, (int, np.integer)) or not lo <= value <= hi or isinstance(value, bool):
        raise ValueError(f"invalid {label}, expected integer in [{lo}, {hi}]")
    return int(value)


def _histogram(values, bins, roi):
    v = np.asarray(values, dtype=float)
    if v.ndim != 1 or len(v) < 40 or not np.isfinite(v).all():
        raise ValueError("spectrum requires at least 40 finite observations")
    limits = np.asarray(roi if roi is not None else [v.min(), v.max()], dtype=float)
    if limits.shape != (2,) or not np.isfinite(limits).all() or limits[0] >= limits[1]:
        raise ValueError("invalid ROI, expected two increasing finite limits")
    edges = np.linspace(*limits, bins + 1)
    if not np.isfinite(edges).all() or not np.all(np.diff(edges) > 0):
        raise ValueError("unrepresentable bin edges")
    counts = np.histogram(v, bins=edges)[0]
    if counts.sum() < 40 or np.count_nonzero(counts) < 4:
        raise ValueError("insufficient populated bins or counts in ROI")
    return counts, edges


def _seed(counts, n_peaks, localize):
    smooth = ndimage.gaussian_filter1d(counts.astype(float), max(1.25, len(counts) / 256))
    idx, prop = signal.find_peaks(smooth, prominence=0.25, distance=4)
    if len(idx) < n_peaks:
        raise ValueError("unresolved peaks")
    # Prominence relative to local counting noise helps avoid choosing a high continuum.
    scores = prop["prominences"] / np.sqrt(np.maximum(1.0, smooth[idx]))
    selected = np.sort(idx[np.argsort(-scores)[:n_peaks]])
    widths = signal.peak_widths(smooth, selected)[0]
    left, right = 0, len(counts)
    if localize:
        span = max(6, int(np.ceil(widths[0] * 2.2)))
        left = max(0, int(selected[0]) - span)
        right = min(len(counts), int(selected[0]) + span + 1)
    return selected, widths, left, right


def _profiles(edges, parameters, n_peaks, background):
    """Return mean counts, analytic Jacobian and additive model components."""
    n = len(edges) - 1
    jac = np.empty((n, len(parameters)))
    components = []
    for i in range(0, 3 * n_peaks, 3):
        area, center, sigma = parameters[i : i + 3]
        z = (edges - center) / sigma
        # Use the survival function in the right tail to avoid subtracting near 1.
        probability = np.where(z[:-1] >= 0, -np.diff(special.ndtr(-z)), np.diff(special.ndtr(z)))
        pdf = np.exp(-0.5 * z * z) / _SQRT_2PI
        jac[:, i] = probability
        jac[:, i + 1] = -area * np.diff(pdf) / sigma
        jac[:, i + 2] = -area * np.diff(z * pdf) / sigma
        components.append(area * probability)
    base = np.zeros(n)
    if background:
        t = (np.arange(n) + 0.5) / n
        jac[:, -2] = 1 - t
        jac[:, -1] = t
        base = jac[:, -2:] @ parameters[-2:]
    components = np.stack(components)
    return np.maximum(base + components.sum(axis=0), 1.0e-12), jac, components, base


def _deviance(y, mu):
    """Signed deviance with a stable small-residual limit, including empty bins."""
    r = np.sign(y - mu) * np.sqrt(2 * np.maximum(special.kl_div(y, mu), 0.0))
    small = np.abs(y - mu) < 1e-6 * mu
    r[small] = (y[small] - mu[small]) / np.sqrt(mu[small])
    return r


def _solve(x, y, centers, widths, background):
    n_peaks = len(centers)
    dx = (x[-1] - x[0]) / len(y)
    midpoints = 0.5 * (centers[:-1] + centers[1:])
    bounds = np.r_[x[0], midpoints, x[-1]]
    initial = []
    lower = []
    upper = []
    names = []
    wing = max(1, len(y) // 12)
    for j, (center, width) in enumerate(zip(centers, widths, strict=True)):
        sigma = dx * np.clip(width / _FWHM, 1.0, len(y) * 0.35)
        area = max(1.0, y[np.searchsorted(x, center) - 1] * sigma / dx * _SQRT_2PI)
        initial.extend([area, center, sigma])
        lower.extend([0.0, bounds[j], dx * 0.3])
        upper.extend([np.inf, bounds[j + 1], (x[-1] - x[0]) * 0.5])
        names.extend([f"area_{j}", f"centroid_{j}", f"sigma_{j}"])
    if background:
        initial.extend([max(0.1, y[:wing].mean()), max(0.1, y[-wing:].mean())])
        lower.extend([0.0, 0.0])
        upper.extend([np.inf, np.inf])
        names.extend(["background_left_counts_per_bin", "background_right_counts_per_bin"])

    def residual(p):
        mu = _profiles(x, p, n_peaks, background)[0]
        return _deviance(y, mu)

    def derivative(p):
        mu, jac, _, _ = _profiles(x, p, n_peaks, background)
        r = _deviance(y, mu)
        scale = -1 / np.sqrt(mu)
        np.divide(1 - y / mu, r, out=scale, where=np.abs(r) > 1.0e-8)
        return scale[:, None] * jac

    if len(y) <= len(initial) or y.sum() < 40:
        raise ValueError("insufficient fit bins or counts")
    opt = optimize.least_squares(
        residual, initial, jac=derivative, bounds=(lower, upper), x_scale="jac", max_nfev=600
    )
    if not opt.success or not np.all(np.isfinite(opt.x)):
        raise ValueError("Poisson fit did not converge")
    expected, jac, profiles, bg = _profiles(x, opt.x, n_peaks, background)
    # Expected Poisson information. Normalize units before testing identifiability.
    weighted = jac / np.sqrt(expected[:, None])
    norm = np.linalg.norm(weighted, axis=0)
    if not np.all(np.isfinite(norm)) or np.any(norm == 0):
        raise ValueError("singular fit")
    try:
        _, s, vt = np.linalg.svd(weighted / norm, full_matrices=False)
    except np.linalg.LinAlgError as exc:
        raise ValueError("singular fit") from exc
    if s[-1] <= s[0] * 1.0e-8:
        raise ValueError("unidentifiable peak or background")
    transform = vt.T / s / norm[:, None]
    covariance = transform @ transform.T
    if not np.all(np.isfinite(covariance)):
        raise ValueError("invalid peak covariance")
    return opt, expected, covariance, names, profiles, bg, float(s[0] / s[-1])


def _diagnostics(opt, cov, n_peaks, edges):
    dx = (edges[-1] - edges[0]) / (len(edges) - 1)
    errors = np.sqrt(np.diag(cov))
    peaks = []
    reasons = []
    warnings = []
    for i in range(0, 3 * n_peaks, 3):
        area, center, sigma = opt.x[i : i + 3]
        if center <= 0 or area <= 0:
            raise ValueError("nonpositive centroid or area")
        fwhm = _FWHM * sigma
        resolution = 100 * fwhm / center
        gradient = np.array([-resolution / center, _FWHM * 100 / center])
        var = gradient @ cov[i + 1 : i + 3, i + 1 : i + 3] @ gradient
        se = np.sqrt(max(0.0, var))
        strength = area / errors[i]
        margin = min(center - edges[0], edges[-1] - center) / sigma
        if not np.isfinite([resolution, se, strength, margin]).all():
            raise ValueError("invalid peak parameters")
        rejected = []
        if np.any(opt.active_mask[i : i + 3]):
            rejected.append("parameter_at_bound")
        if fwhm / dx < _GATES["min_fwhm_bins"]:
            rejected.append("underresolved_peak")
        if margin < _GATES["min_margin_sigma"]:
            rejected.append("peak_near_edge")
        if strength < _GATES["min_area_over_se"]:
            rejected.append("weak_peak")
        if se / resolution > _GATES["max_relative_resolution_se"]:
            rejected.append("uncertain_width")
        if margin < 3:
            warnings.append("limited_sideband")
        reasons.extend(rejected)
        peaks.append(
            dict(
                centroid=float(center),
                centroid_se=float(errors[i + 1]),
                sigma=float(sigma),
                sigma_se=float(errors[i + 2]),
                fwhm=float(fwhm),
                fwhm_se=float(_FWHM * errors[i + 2]),
                resolution_pct=float(resolution),
                resolution_se_pct=float(se),
                area=float(area),
                area_se=float(errors[i]),
                significance=float(strength),
                margin_sigma=float(margin),
                fwhm_bins=float(fwhm / dx),
                reasons=rejected,
            )
        )
    return peaks, reasons, warnings


def fit(values, bins=256, roi=None, peaks=1, background=True):
    """Fit measured values in the declared ROI. Inspect 'accepted' before ranking fits."""
    bins = _integer(bins, 16, 8192, "bins")
    peaks = _integer(peaks, 1, 8, "peaks")
    if not isinstance(background, (bool, np.bool_)):
        raise ValueError("background must be boolean")
    background = bool(background)
    counts, edges = _histogram(values, bins, roi)
    centers = (edges[:-1] + edges[1:]) / 2
    loc, widths, first, last = _seed(counts, peaks, peaks == 1 and roi is None)
    x = edges[first : last + 1]
    y = counts[first:last]
    opt, expected, cov, names, profiles, bg, condition = _solve(x, y, centers[loc], widths, background)
    fitted, reasons, warnings = _diagnostics(opt, cov, peaks, x)
    r = _deviance(y, expected)
    dev = float(r @ r)
    dof = len(y) - len(opt.x)
    if dev / dof > _GATES["max_reduced_deviance"]:
        reasons.append("poor_fit")
    if condition > 1e5:
        reasons.append("ill_conditioned_fit")
    if np.any(expected < 5):
        warnings.append("sparse_bins")
    if background and np.any(opt.active_mask[-2:]):
        warnings.append("background_at_bound")
    if roi is None:
        warnings.append("automatic_roi")
    if np.max(np.abs(r)) > 4.0:
        warnings.append("large_local_residual")
    if peaks > 1 and any(
        b["centroid"] - a["centroid"] < 0.5 * (a["fwhm"] + b["fwhm"])
        for a, b in zip(fitted[:-1], fitted[1:], strict=True)
    ):
        warnings.append("overlapping_peaks")
    summary = dict(
        peaks=fitted,
        roi=[float(x[0]), float(x[-1])],
        entries=int(counts.sum()),
        fit_entries=int(y.sum()),
        background=background,
        model=_MODEL,
        bins=bins,
        fit_bins=len(y),
        seed_centroids=centers[loc].tolist(),
        parameters=dict(zip(names, opt.x.tolist(), strict=True)),
        parameter_order=names,
        condition=condition,
        accepted=not reasons,
        reasons=sorted(set(reasons)),
        warnings=sorted(set(warnings)),
        gates=_GATES.copy(),
        deviance=dev,
        dof=dof,
        reduced_deviance=dev / dof,
        reduced_chi2=float(np.sum((y - expected) ** 2 / expected) / dof),
        max_abs_deviance_residual=float(np.max(np.abs(r))),
        sparse_bins=int(np.sum(expected < 5)),
        optimizer_evaluations=int(opt.nfev),
    )
    curves = dict(
        edges=edges,
        centers=centers,
        counts=counts,
        fit_edges=x,
        fit_x=centers[first:last],
        fit_y=expected,
        residual=y - expected,
        deviance_residual=r,
        covariance=cov,
        fit_background=bg,
        peak_components=profiles,
    )
    return summary, curves


def fit_roi(values, bins, roi):
    """Fit one Gaussian with a linear background. Use identical edges across candidate trials."""
    if roi is None:
        raise ValueError("fixed ROI is required for comparisons")
    return fit(values, bins, roi, peaks=1, background=True)
