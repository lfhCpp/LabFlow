"""Offline only. No VISA resources or stand-in instrument sessions."""

from threading import Event

import pytest
from labflow import tek


def test_no_destinations(monkeypatch):
    for kind in ("scope", "generator"):
        for key in ("SERIAL", "VISA", "FIRMWARE"):
            monkeypatch.delenv(f"AUTODAQ_{kind.upper()}_{key}", raising=False)
        assert not any(tek.describe()[kind].values())
        with pytest.raises(PermissionError, match="SERIAL"):
            tek.probe(kind)
    with pytest.raises(ValueError):
        tek.probe("other")


def test_approval_required(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTODAQ_MAX_PEAK_V", "0.05")
    for task in (tek.capture_scope, tek.generator_step):
        monkeypatch.delenv("AUTODAQ_PERMISSION", raising=False)
        with pytest.raises(PermissionError, match="supervised"):
            task(tmp_path, confirm=pytest.fail)
        monkeypatch.setenv("AUTODAQ_PERMISSION", "supervised")
        with pytest.raises(PermissionError, match="approval"):
            task(tmp_path, confirm=True)
        cancelled = Event()
        cancelled.set()
        with pytest.raises(InterruptedError):
            task(tmp_path, confirm=pytest.fail, cancel=cancelled)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "params",
    [
        dict(seconds=0.01),
        dict(seconds=11),
        dict(hz=1.5),
        dict(channel=True),
        dict(channel=3),
        dict(hz=1_000_000, seconds=2),
        dict(shape="DC"),
        dict(hz=float("nan")),
        dict(offset_v=0.01),
        dict(vpp=0.001),
    ],
)
def test_reject_output(params):
    with pytest.raises(ValueError):
        tek.generator_step(**params)


def test_peak_guard(monkeypatch):
    for limit in ("0", "0.0499", "0.51", "nan"):
        monkeypatch.setenv("AUTODAQ_MAX_PEAK_V", limit)
        with pytest.raises(PermissionError, match="PEAK"):
            tek.generator_step()
    monkeypatch.setenv("AUTODAQ_MAX_PEAK_V", "0.05")
    assert tek._burst_plan(1, "SIN", 1000, 0.1, 0, 1)["cycles"] == 1000


@pytest.mark.parametrize(
    "params",
    [dict(channel=0), dict(points=1), dict(shots=0), dict(shots=False), dict(timeout_s=float("inf"))],
)
def test_reject_capture(params):
    with pytest.raises(ValueError):
        tek.capture_scope(**params)
