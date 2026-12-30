"""Check lock and permission boundaries without constructing an SDK device."""

import pytest
from caen_autodaq.experiments import Session, _usb_lock


def test_lock_exclusivity(tmp_path):
    with _usb_lock(0, tmp_path):
        with pytest.raises(RuntimeError, match="already in use"):
            _usb_lock(0, tmp_path)
    with _usb_lock(0, tmp_path):
        pass


def test_disconnected_controls(tmp_path):
    s = Session(root=tmp_path)
    snap = s.status()
    snap.clear()
    assert s.status()["connected"] is False
    with pytest.raises(RuntimeError, match="未连接"):
        s.start(1, None)
    with pytest.raises(RuntimeError, match="未连接"):
        with s.replay_lease():
            pytest.fail("acquired lease on disconnected session")
    with pytest.raises(ValueError):
        s.threshold(-1, 0, None)
    assert not list(tmp_path.iterdir())


def test_invalid_stop_options():
    s = Session()
    for kwargs in ({"target_events": 0}, {"idle_timeout_s": 3}, {"target_events": True}):
        with pytest.raises(ValueError):
            s.start(2, None, **kwargs)
