"""Regression and cross-checks using recorded CoMPASS energies only."""

import json
import os

import h5py
import numpy as np
import pytest
from caen_autodaq.spectroscopy import fit, fit_roi
from scipy import special


@pytest.fixture(scope="module")
def energy():
    path = os.getenv("AUTODAQ_REAL_H5")
    if not path:
        pytest.skip("set AUTODAQ_REAL_H5 to the archived 4096-row CoMPASS import")
    with h5py.File(path, "r") as f:
        energy = f["events/energy"][:]
        flags = f["events/flags"][:]
    return energy[flags == 0]


def test_declared_edges_preserve_tails_and_partition(energy):
    roi = (3650, 4800)
    # Distinct, disjoint groups of recorded events must share all edges, including empty margins.
    selected = np.arange(len(energy)) % 5 == 0
    total, counts = fit_roi(energy, 56, roi)
    _, training = fit_roi(energy[~selected], 56, roi)
    _, validation = fit_roi(energy[selected], 56, roi)
    assert total["accepted"] and not total["reasons"]
    assert total["roi"] == list(roi)
    for result in (counts, training, validation):
        np.testing.assert_array_equal(result["edges"], np.linspace(*roi, 57))
    np.testing.assert_array_equal(training["counts"] + validation["counts"], counts["counts"])
    assert (
        total["fit_entries"]
        == total["entries"]
        == np.count_nonzero((energy >= roi[0]) & (energy <= roi[1]))
    )
    json.dumps(total, allow_nan=False)


def test_empty_bins_and_integrated_gaussian(energy):
    s, c = fit_roi(energy[:600], 64, [3650, 4800])
    y, mu = c["counts"], c["fit_y"]
    assert s["accepted"] and "sparse_bins" in s["warnings"]
    assert np.count_nonzero(y == 0) > 0
    np.testing.assert_allclose(c["deviance_residual"][y == 0], -np.sqrt(2 * mu[y == 0]))
    np.testing.assert_allclose(c["residual"], y - mu)
    # Re-evaluate Poisson deviance and the retained peak area by independent formulas.
    assert s["deviance"] == pytest.approx(2 * np.sum(special.xlogy(y, y / mu) + mu - y))
    assert s["reduced_deviance"] == pytest.approx(s["deviance"] / (64 - 5))
    np.testing.assert_allclose(c["peak_components"].sum(0) + c["fit_background"], mu)
    peak = s["peaks"][0]
    area = (
        peak["area"] * np.diff(special.ndtr((np.asarray(s["roi"]) - peak["centroid"]) / peak["sigma"]))[0]
    )
    assert c["peak_components"].sum() == pytest.approx(area)
    assert mu.sum() == pytest.approx(s["entries"], rel=1e-5)


def test_covariance_and_ratio_uncertainty(energy):
    s, c = fit_roi(energy, 56, (3650, 4800))
    assert s["parameter_order"][:3] == ["area_0", "centroid_0", "sigma_0"]
    cov = c["covariance"]
    np.testing.assert_allclose(cov, cov.T)
    assert np.all(np.linalg.eigvalsh(cov) > 0)
    p = s["peaks"][0]
    assert p["centroid_se"] ** 2 == pytest.approx(cov[1, 1])
    relative_var = (
        cov[1, 1] / p["centroid"] ** 2
        + cov[2, 2] / p["sigma"] ** 2
        - 2 * cov[1, 2] / (p["centroid"] * p["sigma"])
    )
    assert p["resolution_se_pct"] == pytest.approx(np.sqrt(relative_var) * p["resolution_pct"])
    assert p["fwhm"] == pytest.approx(2 * np.sqrt(2 * np.log(2)) * p["sigma"])


def test_automatic_local_fit_and_clipped_peak(energy):
    spontaneous, trace = fit(energy, 200)
    assert "automatic_roi" in spontaneous["warnings"]
    assert spontaneous["entries"] == len(energy)
    assert spontaneous["fit_entries"] < len(energy)
    assert spontaneous["fit_entries"] == trace["counts"][np.isin(trace["centers"], trace["fit_x"])].sum()
    truncated, data = fit(energy, 56, [3900, 4250], 1, False)
    assert not truncated["accepted"]
    assert "peak_near_edge" in truncated["reasons"]
    assert not data["fit_background"].any()
    assert data["covariance"].shape == (3, 3)


def test_decline_invalid_or_insufficient_input(energy):
    for roi in ((4800, 3650), None, (3650,), (3650, float("nan")), (3650, 3650)):
        with pytest.raises(ValueError):
            fit_roi(energy, 56, roi)
    for bins in (True, 15, 32.5, 8193):
        with pytest.raises(ValueError):
            fit_roi(energy, bins, (3650, 4800))
    with pytest.raises(ValueError):
        fit_roi(energy[:39], 56, (3650, 4800))
    with pytest.raises(ValueError):
        fit_roi(energy[None, :], 56, (3650, 4800))


def test_two_separated_structures_reject_inadequate_background():
    import uproot

    path = os.getenv("AUTODAQ_REAL_ROOT")
    if not path:
        pytest.skip("set AUTODAQ_REAL_ROOT to the original CoMPASS Data_R file")
    with uproot.open(path) as root:
        t = root["Data_R"]
        energies = t["Energy"].array(library="np")
        flags = t["Flags"].array(library="np")
    s, c = fit(energies[flags == 0], 120, (3500, 10000), 2)
    assert c["peak_components"].shape == (2, 120) and c["covariance"].shape == (8, 8)
    a, b = s["peaks"]
    assert 4000 < a["centroid"] < 4300 and 9000 < b["centroid"] < 9500
    np.testing.assert_allclose(c["fit_y"], c["fit_background"] + c["peak_components"].sum(0))
    # Two fitted structures do not make a linear continuum adequate over the full interval.
    assert not s["accepted"] and "poor_fit" in s["reasons"]
    assert s["reduced_deviance"] > s["gates"]["max_reduced_deviance"]
