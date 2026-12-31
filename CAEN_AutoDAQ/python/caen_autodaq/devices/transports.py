"""Text query transports with bounded reads. No unsolicited discovery traffic."""

import fcntl
import socket
import time
from pathlib import Path

from labflow import tek
from labflow.topology import MONITORS

from . import monitors, plugins


def transport(stack, profile, driver):
    cfg = profile.connection
    if driver in MONITORS:
        profile.validate_driver(driver)
        if driver == "n1081b":
            return monitors.logic_reader(stack, cfg)
        if driver == "mhv4":
            monitors.usb_identity(profile)
    timeout = cfg.timeout_ms / 1000
    term = {"LF": "\n", "CR": "\r", "CRLF": "\r\n"}[cfg.termination]
    if cfg.type.startswith("visa_"):
        import pyvisa

        directory = Path.home() / ".local/share/caen-autodaq/locks"
        directory.mkdir(parents=True, exist_ok=True)
        if driver in ("scope", "generator"):
            lock = stack.enter_context((directory / ("tek-" + profile.serial)).open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        manager = pyvisa.ResourceManager("@py")
        dev = stack.enter_context(manager.open_resource(cfg.address, open_timeout=cfg.timeout_ms))
        dev.timeout = cfg.timeout_ms
        dev.write_termination = term
        dev.read_termination = None
        return dev
    if cfg.type == "serial":
        import serial

        port = serial.Serial(
            port=None,
            baudrate=cfg.baudrate,
            bytesize=cfg.databits,
            parity=cfg.parity,
            stopbits=cfg.stopbits,
            exclusive=True,
            timeout=timeout,
            write_timeout=timeout,
        )
        port.dtr = False
        port.rts = False
        port.port = cfg.address
        port.open()
        stack.callback(port.close)
        if driver == "mhv4":
            return monitors.mhv_reader(port, term, timeout)

        def transact(data):
            if port.write(data) != len(data):
                raise OSError("short serial write")
            return port.read_until(term.encode(), size=8192)
    elif cfg.type == "tcp_socket":
        host, number = cfg.address.rsplit(":", 1)
        sock = stack.enter_context(socket.create_connection((host, int(number)), timeout))

        def transact(data):
            sock.sendall(data)
            end = time.monotonic() + timeout
            result = bytearray()
            while len(result) < 8192 and not result.endswith(term.encode()):
                left = end - time.monotonic()
                if left <= 0:
                    raise TimeoutError("read timeout")
                sock.settimeout(left)
                byte = sock.recv(1)
                if not byte:
                    raise ConnectionError("peer closed")
                result.extend(byte)
            return bytes(result)
    else:
        raise ValueError("unsupported protocol")

    class Line:
        def query(self, cmd):
            data = transact((cmd + term).encode("ascii"))
            if not data.endswith(term.encode()):
                raise TimeoutError("missing terminator")
            return data.decode("ascii").strip()

    return Line()


def identity(dev, p, driver, match=None):
    if isinstance(dev, plugins.Session):
        return dev.identity(p)
    if driver in ("generator", "scope"):
        cfg = dict(visa=p.connection.address, serial=p.serial, firmware=p.firmware)
        info = tek.verified(dev, driver, cfg, bool(p.firmware))[1]
        if p.model and info["model"] != p.model:
            raise ValueError("unexpected Tek model")
        return info
    if driver in MONITORS:
        return monitors.identity(dev, p, driver)
    reply = dev.query("*IDN?").strip()
    manufacturer, model, serial, fw = (x.strip() for x in reply.split(",", 3))
    if match and (match.manufacturer, match.model) != (manufacturer, model):
        raise PermissionError("instrument definition mismatch")
    if (model, serial) != (p.model, p.serial) or (p.firmware and p.firmware != fw):
        raise PermissionError("identity mismatch")
    return dict(idn=reply, model=model, serial=serial, firmware=fw)
