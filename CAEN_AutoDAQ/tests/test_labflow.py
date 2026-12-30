"""Check Lu 2026 equations on measured traces only."""

import os
from pathlib import Path

import numpy as np
import pytest
from labflow import Shaper, crpz_rc, leading_edge, process
from labflow.inputs import read_trace
from labflow.protocol import Protocol


def test_plan():
    p = Protocol.model_validate_json((Path(__file__).parents[1] / "configs/lu-study.json").read_text())
    assert p.target == 10000 and any(x.order == 4 and x.kind == "crrc" for x in p.filters)
    with pytest.raises(ValueError):
        Shaper.parse({"kind": "crrc", "order": 0})
    with pytest.raises(ValueError):
        Shaper.parse({"kind": "crrc", "rise": 1})


def test_recurrence(tmp_path):
    path = os.getenv("AUTODAQ_REAL_H5")
    if not path:
        pytest.skip("requires recorded CoMPASS file")
    x, m = read_trace(path, trace="samples", row=1)
    assert m["dt_s"] is None
    z = x - x[:512].mean()
    edge = leading_edge(z, 512)
    assert edge and edge["t10"] < edge["t50"] < edge["t90"]
    for level in [10, 50, 90]:
        t = edge["t" + str(level)]
        threshold = level * z[512:].max() / 100
        assert np.interp(t, np.arange(len(z)), z) == pytest.approx(threshold)
        assert z[int(t)] < threshold <= z[int(t) + 1]
    stages = crpz_rc(z, cr=32, rc=16, pz=128, stages=True)
    u = z.copy()
    u[0] = 0
    for j, stage in enumerate(stages):
        ref = np.empty_like(u)
        ref[0] = 0.0
        for i in range(1, len(u)):
            if not j:
                ref[i] = ((1 + 1 / 128) * u[i] - u[i - 1] + ref[i - 1]) / (1 + 1 / 128 + 1 / 32)
            else:
                ref[i] = (u[i] + 16 * ref[i - 1]) / 17
        np.testing.assert_allclose(stage, ref, atol=1e-9)
        u = ref
    p = process(np.stack([x, x]), Shaper(cr=32, rc=16, pz=128), pre=512)
    np.testing.assert_allclose(p["shaped"][1], u, atol=1e-9)
    assert p["peak_index"][0] == np.argmax(u[512:]) + 512
    csv = tmp_path / "export.csv"
    np.savetxt(
        csv, np.column_stack([np.arange(len(x)), x]), delimiter=",", header="sample,CH0", comments=""
    )
    a, info = read_trace(csv, trace="CH0", time_column="sample")
    np.testing.assert_array_equal(a, x)
