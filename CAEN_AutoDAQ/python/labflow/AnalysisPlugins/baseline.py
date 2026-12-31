SPEC = {
    "id": "baseline",
    "version": 1,
    "input": "labflow.waveform.v1",
    "requires_clock": False,
    "operation": {
        "label": "baseline",
        "parameters": [
            {
                "key": "pre",
                "type": "integer",
                "unit": "samples",
                "label": "Baseline samples",
                "minimum": 3,
                "maximum": 10000000,
                "required": True,
            }
        ],
    },
    "outputs": ["baseline", "rms"],
}


def analyze(samples, metadata, parameters):
    pre = parameters["pre"]
    if pre >= len(samples):
        raise ValueError("Baseline exceeds trace")
    x = samples[:pre].astype(float)
    return dict(baseline=float(x.mean()), rms=float(x.std()))
