import numpy as np
from scipy import signal

from ..signal_processing import baseline


def noise(x, pre, fs=None, electrons_per_code=None):
    if fs is not None and (not np.isfinite(fs) or fs <= 0):
        raise ValueError("invalid sampling frequency")
    b, r = baseline(x, pre)
    a = x[:, :pre] - b[:, None]
    f, p = signal.welch(a, fs=fs or 1, nperseg=min(1024, pre), axis=-1)
    p = p.mean(0)
    fft = np.abs(np.fft.rfft(a, axis=-1)).mean(0) / pre
    out = dict(
        unit="Hz" if fs else "cycles/sample",
        mean=b.mean(),
        rms_median=np.median(r),
        drift_std=b.std(),
        drift_end_minus_start=b[-1] - b[0],
        dominant=f[1 + np.argmax(p[1:])],
        low_power=p[f <= f[-1] * 0.1].sum() * f[1],
        high_power=p[f > f[-1] * 0.1].sum() * f[1],
    )
    if electrons_per_code is not None:
        if not np.isfinite(electrons_per_code) or electrons_per_code <= 0:
            raise ValueError("measured input-referred calibration required")
        out["enc_e_rms"] = np.median(r) * electrons_per_code
        out["electrons_per_code"] = electrons_per_code
    return out, dict(
        psd_frequency=f, psd=p, fft_frequency=np.fft.rfftfreq(pre, 1 / (fs or 1)), fft_amplitude=fft
    )
