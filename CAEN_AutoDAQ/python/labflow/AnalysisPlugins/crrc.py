SPEC = {
    "id": "crrc",
    "version": 1,
    "input": "labflow.waveform.v1",
    "requires_clock": True,
    "operation": {
        "label": "crrc",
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
                "key": "shaping_us",
                "type": "number",
                "label": "CR and RC (default 0.5 µs)",
                "unit": "µs",
                "minimum": 1e-06,
            },
            {"key": "order", "type": "integer", "label": "RC stages", "minimum": 1, "maximum": 16},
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
