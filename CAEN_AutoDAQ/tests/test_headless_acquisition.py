"""No hardware, simulated sessions or generated traces."""

import os
import subprocess
import sys

import pytest


def test_headless_import_and_guard(tmp_path):
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from caen_autodaq.devices.acquisition import execute
from caen_autodaq.devices.client import RemoteSession
from caen_autodaq.mcp.core import route
from labflow.analyzers import inventory
assert {"baseline","crrc","trapezoid"} <= inventory()["plugins"].keys()
for action in ("start","stop","disconnect","configure"):
    try:
        execute(RemoteSession(), {"action":action})
    except PermissionError:
        continue
    raise AssertionError(action)
assert not any(m.startswith(("PySide", "pyqtgraph", "caen_autodaq.gui")) for m in sys.modules)
""",
        ],
        check=True,
        cwd=tmp_path,
        env=dict(os.environ, LABFLOW_SETTINGS=str(tmp_path / "Settings.json")),
    )


def test_headless_shapers(tmp_path, monkeypatch):
    path = os.getenv("AUTODAQ_REAL_H5")
    if not path:
        pytest.skip("requires a recorded CoMPASS archive")
    from caen_autodaq.mcp.core import route

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    source = dict(path=path, trace="samples", row=13)
    # Explicit regression timebase, not a claim about the instrument clock.
    for name, params in [("crrc", dict(shaping_us=0.5)), ("trapezoid", dict(rise=32, flat=16))]:
        result = route(
            "analyze",
            "plugin",
            dict(
                name=name,
                source=dict(source, sample_rate_hz=500e6) if name == "crrc" else source,
                parameters=dict(pre=128, sign=1, **params),
            ),
        )
        assert result["plugin"] == name and "height" in result["result"]
        if name == "crrc":
            assert result["result"]["shaper"]["rc"] == 250
