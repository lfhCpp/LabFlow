"""Finite sampled display buffers, not acquisition counters or offline event selections."""

import time

import numpy as np

from .waveform import process


def histogram(values, bins):
    counts, edges = np.histogram(values, bins=bins)
    return dict(entries=int(counts.sum()), counts=counts.tolist(), edges=edges.tolist())


def matrix_summary(pair):
    if not pair or "dt" not in pair:
        return None
    counts, x, y = np.histogram2d(pair["a"], pair["b"], bins=128)
    i, j = np.nonzero(counts)
    return dict(
        channels=list(pair["cfg"][:2]),
        threshold=pair["cfg"][2],
        window_samples=pair["cfg"][3],
        paired=len(pair["dt"]),
        coincident=len(pair["a"]),
        dt_samples=histogram(pair["dt"], 100),
        x_edges=x.tolist(),
        y_edges=y.tolist(),
        nonzero_bins=np.column_stack((i, j, counts[i, j])).astype(int).tolist(),
        encoding="zero-based [x_bin, y_bin, count]",
        retention="latest 10000 paired times and latest 10000 coincident energies, independently",
    )


class Preview:
    def __init__(self):
        self.reset()

    def reset(self):
        self.source = None
        self.seq = None
        self.updated = None
        self.settings = None
        self.heights = []
        self.rms = []
        self.baselines = []
        self.latest = None

    def add(self, source, seq, rows, channel, trace, pre, sign, method):
        records = [r for r in rows if r.get("channel_id") == channel]
        signals = [r[trace] for r in records if trace in r]
        charges = [r["charge"] for r in records if "charge" in r]
        if source != self.source:
            self.reset()
        if not signals and not charges:
            return False
        if signals and method is None:
            raise ValueError("缺少成形参数")
        if not signals:
            trace, method = "charge", None
        settings = (channel, trace, pre, sign, method, method.dt_s if method else None)
        if self.settings != settings:
            self.reset()
        if self.seq is not None and seq is not None and seq <= self.seq:
            return False
        heights = []
        baselines = []
        rms = []
        last = None
        if signals:
            for x in signals:
                v = process(x, method, pre=pre, sign=sign)
                heights.append(float(v["height"]))
                baselines.append(float(v["baseline"]))
                rms.append(float(v["rms"]))
                last = (x, v["shaped"], int(v["peak_index"]))
        else:
            heights = charges
        if not np.isfinite(heights).all():
            raise ValueError("无效的成形幅度")
        self.settings = settings
        self.source = source
        self.seq = seq
        self.updated = time.monotonic()
        self.heights = (self.heights + heights)[-10000:]
        self.rms = (self.rms + rms)[-10000:]
        self.baselines = (self.baselines + baselines)[-10000:]
        self.latest = last
        return True

    def snapshot(self, source, points=0):
        if type(points) is not int or not 0 <= points <= 8192:
            raise ValueError("请选择 0–8192 个显示点")
        if not self.heights or source != self.source:
            return dict(available=False, reason="尚无本次采集及当前设置的抽样记录")
        ch, trace, pre, sign, method, dt = self.settings
        spectrum = histogram(self.heights, 160)
        result = dict(
            available=True,
            source=str(source),
            sequence=self.seq,
            age_s=time.monotonic() - self.updated,
            channel=ch,
            trace=trace,
            sampled=True,
            calibrated=False,
            spectrum=spectrum,
            retention="last 10000 displayed rows at most; not a valid-event count",
        )
        if method:
            raw, shaped, index = self.latest
            result.update(
                pre=pre,
                sign=sign,
                shaper_samples=method.spec(),
                shaper_us=method.spec_us(),
                dt_s=dt,
                baseline_median=float(np.median(self.baselines)),
                noise_rms_median=float(np.median(self.rms)),
                baseline_change=float(self.baselines[-1] - self.baselines[0]),
                peak_index=index,
                peak_height=self.heights[-1],
                samples=len(raw),
            )
            if points:
                start = max(0, min(index - points // 2, len(raw) - points))
                result["waveform"] = dict(
                    start=start,
                    raw=raw[start : start + points].tolist(),
                    shaped=shaped[start : start + points].tolist(),
                )
        return result
