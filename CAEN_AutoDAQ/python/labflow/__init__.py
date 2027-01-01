"""Instrument-neutral waveform DSP. Importing this package does not load GUI, VISA or CAEN."""

from .waveform import (
    DEFAULT_SHAPING_US,
    Shaper,
    crpz_rc,
    leading_edge,
    process,
    sample_period,
    shape,
    timing,
)

__all__ = [
    "DEFAULT_SHAPING_US",
    "Shaper",
    "crpz_rc",
    "leading_edge",
    "process",
    "sample_period",
    "shape",
    "timing",
]
__version__ = "1.0.0rc1"
