SPEC = {
    "id": "trapezoid",
    "version": 1,
    "input": "labflow.waveform.v1",
    "requires_clock": False,
    "operation": {
        "label": "trapezoid",
        "parameters": [
            {
                "key": "pre",
                "type": "integer",
                "unit": "samples",
                "label": "Baseline samples",
                "minimum": 3,
                "maximum": 10000000,
                "required": True,
            },
            {
                "key": "sign",
                "type": "integer",
                "label": "Polarity (+1/-1)",
                "minimum": -1,
                "maximum": 1,
                "required": True,
            },
            {
                "key": "rise",
                "type": "integer",
                "label": "rise",
                "unit": "samples",
                "minimum": 1,
                "required": True,
            },
            {
                "key": "flat",
                "type": "integer",
                "label": "flat",
                "unit": "samples",
                "minimum": 0,
                "required": True,
            },
        ],
    },
    "outputs": ["baseline", "rms", "height", "peak_index", "shaper"],
}


def analyze(samples, metadata, parameters):
    from labflow.waveform import Shaper, process

    pre = parameters.pop("pre")
    sign = parameters.pop("sign")
    shaper = Shaper.parse(dict(kind=SPEC["id"], **parameters), dt_s=metadata["dt_s"])
    result = process(samples, shaper, pre=pre, sign=sign)
    return dict(
        baseline=float(result["baseline"]),
        rms=float(result["rms"]),
        height=float(result["height"]),
        peak_index=int(result["peak_index"]),
        shaper=shaper.spec(),
    )
