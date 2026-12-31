"""Read-only NIM protocols. Commands are fixed here, never supplied by a model file."""

import re
import time
from pathlib import Path


def usb_identity(p):
    from serial.tools.list_ports import comports

    path = Path(p.connection.address).resolve(strict=True)
    if not any(Path(d.device) == path and d.serial_number == p.serial for d in comports()):
        raise PermissionError("MHV-4 USB serial mismatch")
    return dict(model=p.model, serial=p.serial, verification="USB serial only / 仅核对 USB 序列号")


def mhv_reader(port, term, timeout):
    def read(cmd, ch):
        if cmd not in ("RU", "RI", "RP") or type(ch) is not int or not 0 <= ch < 4:
            raise ValueError("Invalid MHV-4 query")
        request = f"{cmd} {ch}".encode("ascii")
        wire = request + term.encode("ascii")
        if port.write(wire) != len(wire):
            raise OSError("Short MHV-4 write")
        deadline = time.monotonic() + timeout
        line = bytearray()
        echoed = False
        for _ in range(1024):
            port.timeout = max(0, deadline - time.monotonic())
            byte = port.read(1)
            if not byte:
                raise TimeoutError("MHV-4: check echo and line ending")
            if byte not in (b"\r", b"\n"):
                line.extend(byte)
                continue
            value = bytes(line).strip()
            line.clear()
            if not value:
                continue
            if not echoed:
                if not value.endswith(request):
                    raise OSError("Unexpected MHV-4 echo")
                echoed = True
                continue
            reply = value.decode("ascii")
            if not reply.isprintable() or re.search(r"err|invalid|unknown|\?", reply, re.I):
                raise OSError("Invalid MHV-4 response")
            return reply
        raise OSError("Oversize MHV-4 reply")

    return read


def connect(stack, p):
    from caen_autodaq.devices.transports import transport

    usb_identity(p)
    return transport(stack, p, "mhv4", serial_reader=mhv_reader)


def identity(dev, p):
    return usb_identity(p)


def settings(dev, p, info):
    return dict(
        channels=[
            dict(channel=i, voltage_raw=dev("RU", i), current_raw=dev("RI", i), polarity_raw=dev("RP", i))
            for i in range(4)
        ]
    )
