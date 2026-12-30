"""Descriptive checks only. Equal stored pairs cannot establish an acquisition clock."""

import numpy as np


def paired_samples(traces):
    tested = repeated = 0
    for x in traces:
        v = np.asarray(x)[:2048]
        if v.ndim != 1 or len(v) < 64 or not np.isfinite(v).all() or v.min() == v.max():
            continue
        tested += 1
        if np.array_equal(v[: len(v) // 2 * 2 : 2], v[1::2]):
            repeated += 1
    warning = None
    if repeated:
        warning = f"抽查 {tested} 条非恒定波形，{repeated} 条从第 0 点起相邻两点成对相等。请核实探针、存储步长与实际更新周期，未自动换算时基或去重。"
    return dict(tested=tested, repeated=repeated, max_points=2048, warning=warning)


def sample_archive(group, indices=None):
    rows = range(min(len(group["event_id"]), 12)) if indices is None else indices

    def traces():
        for index in rows:
            offset = int(group["offset"][index])
            length = int(group["length"][index])
            yield group["values"][offset : offset + min(length, 2048)]

    return paired_samples(traces())
