"""Single, predeclared text queries."""


def identity(dev, p):
    reply = dev.query("*IDN?").strip()
    manufacturer, model, serial, fw = (v.strip() for v in reply.split(",", 3))
    return dict(idn=reply, manufacturer=manufacturer, model=model, serial=serial, firmware=fw)


def settings(dev, p, info):
    return {}


def query(dev, command):
    reply = dev.query(command).strip()
    if not reply or len(reply) > 8192:
        raise ValueError("Invalid SCPI response")
    return reply
