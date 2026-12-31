"""CAEN N14xx USB VCP, four-channel MON requests only."""

import re

BOARD = ("BDNAME", "BDNCH", "BDSNUM", "BDFREL", "BDILK", "BDALARM")
CHANNEL = ("VMON", "IMON", "POL", "STAT")


def caen_command(address, field):
    if type(address) is not int or not 0 <= address <= 31 or field not in BOARD + CHANNEL:
        raise ValueError("Invalid CAEN monitor request")
    group = "CH:4," if field in CHANNEL else ""
    return f"$BD:{address:02},CMD:MON,{group}PAR:{field}"


def caen_value(dev, p, field):
    addr = p.board_address
    reply = dev.query(caen_command(addr, field))
    prefix = f"#BD:{addr:02},CMD:OK,VAL:"
    if len(reply) > 512 or not reply.startswith(prefix) or not reply.isprintable():
        raise OSError("Invalid CAEN response: " + field)
    parts = [v.strip() for v in reply[len(prefix) :].split(";")]
    if len(parts) != (4 if field in CHANNEL else 1) or not all(parts):
        raise OSError("Incomplete CAEN response: " + field)
    return parts if field in CHANNEL else parts[0]


def identity(dev, p):
    model = caen_value(dev, p, "BDNAME")
    if model != p.model or caen_value(dev, p, "BDNCH") != "4":
        raise OSError("CAEN model or channel count mismatch")
    serial = caen_value(dev, p, "BDSNUM")
    fw = caen_value(dev, p, "BDFREL")
    if (
        not re.fullmatch("[0-9]+", serial)
        or int(serial) != int(p.serial)
        or (p.firmware and fw != p.firmware)
    ):
        raise OSError("CAEN serial or firmware mismatch")
    return dict(model=model, serial=serial, firmware=fw, channels=4)


def settings(dev, p, info):
    settings = dict(interlock=caen_value(dev, p, "BDILK"), alarm=caen_value(dev, p, "BDALARM"))
    if settings["interlock"] not in ("YES", "NO") or not settings["alarm"].isdecimal():
        raise OSError("Unexpected N14xx interlock or alarm response")
    values = {k: caen_value(dev, p, k) for k in CHANNEL}
    if (
        not all(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", v) for k in ("VMON", "IMON") for v in values[k])
        or not all(v in ("+", "-") for v in values["POL"])
        or not all(v.isdecimal() for v in values["STAT"])
    ):
        raise OSError("Unexpected CAEN channel data")
    settings["channels"] = [
        dict(
            channel=i,
            VMON_V=values["VMON"][i],
            IMON_uA=values["IMON"][i],
            polarity=values["POL"][i],
            status=values["STAT"][i],
        )
        for i in range(4)
    ]

    return settings
