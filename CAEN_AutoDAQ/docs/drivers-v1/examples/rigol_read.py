"""RIGOL DS1054Z, VISA only. No writes. Physical verification pending."""

QUERIES = {"source": ":WAV:SOUR?", "mode": ":WAV:MODE?", "format": ":WAV:FORM?"}


def identity(dev, p):
    if not p.connection.type.startswith("visa_"):
        raise ValueError("Use USBTMC or VXI-11")
    vendor, model, serial, firmware = (s.strip() for s in dev.query("*IDN?").split(",", 3))
    if vendor.upper() != "RIGOL TECHNOLOGIES" or model != "DS1054Z" or not firmware:
        raise ValueError("Expected RIGOL DS1054Z and known firmware")
    return dict(model=model, serial=serial, firmware=firmware)


def settings(dev, p, info):
    return {key: dev.query(cmd).strip() for key, cmd in QUERIES.items()}


def execute(dev, p, action, params, folder, cancel):
    if action != "read_transfer" or cancel.is_set():
        raise ValueError("Unknown operation or cancelled")
    key = params["field"]
    return {key: dev.query(QUERIES[key]).strip()}
