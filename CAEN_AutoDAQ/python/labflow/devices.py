"""Portable device profiles. Loading or validating a profile never opens a device."""

import re
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .instruments import ADAPTERS, DIG2, VISA
from .topology import MONITORS, N14_MODELS, Key, Name, Record, read_json, scan
from .workspace import root, save


class Connection(Record):
    type: Literal["dig2", "caen_usb", "visa_usb", "visa_tcpip", "tcp_socket", "serial"]
    address: str = Field(min_length=1, max_length=240)
    timeout_ms: int = Field(default=3000, ge=100, le=15000)
    termination: Literal["LF", "CRLF", "CR"] = "LF"
    baudrate: int = Field(default=9600, ge=300, le=4000000)
    databits: Literal[7, 8] = 8
    parity: Literal["N", "E", "O"] = "N"
    stopbits: Literal[1, 2] = 1

    @model_validator(mode="after")
    def endpoint(self):
        a = self.address
        if self.type == "dig2":
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", a) or ".." in a:
                raise ValueError("Use a Dig2 hostname or IPv4 address, without URI parameters")
            if re.fullmatch(r"[0-9.]+", a):
                from ipaddress import IPv4Address

                IPv4Address(a)
        elif self.type == "caen_usb":
            if not re.fullmatch(r"0|[1-9][0-9]{0,2}", a) or int(a) > 255:
                raise ValueError("CAEN USB 索引为 0–255")
        elif self.type == "serial":
            if not re.fullmatch(r"/dev/(?:tty(?:USB|ACM|S|AMA)\d+|serial/by-(?:id|path)/[\w.:+-]+)", a):
                raise ValueError("请指定 /dev/ttyUSB0 或 /dev/serial/by-id/... 等串口")
        elif self.type == "tcp_socket":
            if (
                not re.fullmatch(r"[a-zA-Z0-9.-]+:[0-9]{1,5}", a)
                or not 1 <= int(a.split(":")[1]) <= 65535
            ):
                raise ValueError("请使用 host:port")
        elif self.type == "visa_tcpip":
            if not re.fullmatch(r"TCPIP0?::[A-Za-z0-9.-]+(?:::inst0)?::INSTR", a):
                raise ValueError("需要 VXI-11 VISA 地址")
        elif not re.fullmatch(
            r"USB0?::(?:0[xX][0-9A-Fa-f]+|[0-9]+)::(?:0[xX][0-9A-Fa-f]+|[0-9]+)::[A-Za-z0-9_-]+(?:::[0-9]+)?::INSTR",
            a,
        ):
            raise ValueError("需要 USBTMC VISA 地址")
        return self


class BiasLimit(Record):
    voltage_v: float = Field(gt=0, le=8000)
    current_ua: float = Field(gt=0, le=3000)
    ramp_v_s: int = Field(ge=1, le=500)
    polarity: Literal["+", "-"]


class DeviceProfile(Record):
    bias_limits: dict[Literal["0", "1", "2", "3"], BiasLimit] = Field(
        default_factory=dict, exclude_if=lambda v: not v
    )
    auto_monitor: bool = Field(default=True, exclude_if=lambda v: v is True)
    version: Literal[1] = 1
    id: Key
    name: Name
    instrument: Key
    serial: Name
    model: str = Field(default="", max_length=100)
    firmware: str = Field(default="", max_length=200)
    connection: Connection
    board_address: int | None = Field(default=None, ge=0, le=31, exclude_if=lambda v: v is None)

    def validate_driver(self, driver):
        if driver != "n14xx" and self.board_address is not None:
            raise ValueError("Board address only applies to CAEN NIM HV")
        if driver == "plugin":
            if self.connection.type in ("caen_usb", "dig2") or not self.model.strip():
                raise ValueError("Specify exact model and VISA, TCP socket or serial transport")
            return
        if driver in MONITORS:
            c = self.connection
            model_id = self.instrument if driver == "n14xx" else driver
            if driver == "n14xx" and model_id not in N14_MODELS:
                raise ValueError("Unsupported N14xx model")
            expected = "MHV-4" if driver == "mhv4" else model_id.upper()
            if self.instrument != model_id or self.model != expected:
                raise ValueError("Expected instrument / model: " + model_id + " / " + expected)
            if driver == "n1081b":
                from ipaddress import IPv4Address, IPv4Network

                host, _, port = c.address.partition(":")
                if (
                    c.type != "tcp_socket"
                    or port != "8080"
                    or not any(
                        IPv4Address(host) in IPv4Network(network)
                        for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")
                    )
                    or (self.firmware and not re.fullmatch("[0-9a-f]{64}", self.firmware))
                ):
                    raise ValueError("N1081B: private IPv4:8080, pin version digest for actions")
                return
            if c.type != "serial" or (c.databits, c.parity, c.stopbits) != (8, "N", 1):
                raise ValueError("USB VCP 8N1 required")
            if driver == "mhv4":
                if c.baudrate != 9600 or self.firmware:
                    raise ValueError("MHV-4: 9600 8N1, USB serial, leave firmware blank")
            elif (
                self.board_address is None
                or c.termination != "CRLF"
                or c.baudrate not in (9600, 19200, 38400, 57600, 115200)
                or not self.serial.isascii()
                or not self.serial.isdecimal()
            ):
                raise ValueError("CAEN: board address 0–31, CRLF, numeric serial, check baud rate")
            return
        if driver in ("visa_scope", "visa_awg") and self.instrument not in ADAPTERS:
            if not self.model or not self.connection.type.startswith("visa_"):
                raise ValueError("VISA interface requires exact model and VISA endpoint")
            return
        if driver in ADAPTERS.values() or self.connection.type == "dig2":
            if ADAPTERS.get(self.instrument) != driver or not driver:
                raise ValueError("Wrong family adapter")
            if driver == "caen_dig2":
                if (
                    self.connection.type != "dig2"
                    or self.instrument not in DIG2
                    or self.model != self.instrument.upper()
                    or not re.fullmatch("[0-9]+", self.serial)
                ):
                    raise ValueError("Dig2 requires exact model, numeric serial and dig2 endpoint")
            elif not self.connection.type.startswith("visa_") or not re.fullmatch(
                VISA[self.instrument][1], self.model
            ):
                raise ValueError("Expected supported model on USBTMC or VXI-11")
            return
        if driver is None:
            return
        kind = self.connection.type
        if driver == "dt5740" and kind == "caen_usb" and self.serial.isdecimal():
            return
        if (
            driver in ("scope", "generator")
            and kind.startswith("visa_")
            and re.fullmatch(r"[A-Za-z0-9_-]+", self.serial)
        ):
            return
        if driver == "scpi" and kind != "caen_usb" and self.model:
            return
        raise ValueError("型号与通信协议不兼容，SCPI 必须填写实际型号，CAEN 须使用数字序列号")


def catalog(keys=None, *, bindings=None):
    path = root()
    if not path or not path.is_dir():
        raise ValueError("请先在 LabFlow 选择实验根目录，或使用 labflow devices root PATH")
    from .topology import definition_path, load_definition

    scoped = keys is not None
    models, errors = ({}, []) if scoped else scan(path / "Instruments")
    folder = path / "Devices"
    profiles = {}
    if scoped and not bindings:
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) for key in keys):
            raise ValueError("Invalid device ID")
        files = (folder / (key + ".device.json") for key in sorted(keys))
    else:
        files = sorted(folder.glob("*.device.json"))
    for f in files:
        try:
            if f.is_symlink() or not f.is_file() or f.stat().st_size > 16384:
                raise ValueError("无效文件")
            p = DeviceProfile.model_validate(read_json(f))
            if f.name != p.id + ".device.json":
                raise ValueError("文件名必须匹配 id")
            if scoped and p.id not in keys and (p.instrument, p.serial) not in (bindings or ()):
                continue
            if scoped and p.instrument not in models:
                models[p.instrument] = load_definition(
                    definition_path(path / "Instruments", p.instrument)
                )
            if p.instrument not in models:
                raise ValueError("未安装型号 " + p.instrument)
            p.validate_driver(models[p.instrument].role)
            profiles[p.id] = p
        except Exception as e:
            if not scoped or f.name.removesuffix(".device.json") in keys:
                errors.append(f.name + " · " + str(e)[:240])
    return path, models, profiles, errors


def store(profile, replace=False):
    path, models, _, _ = catalog()
    profile.validate_driver(models[profile.instrument].role)
    f = path / "Devices" / (profile.id + ".device.json")
    f.parent.mkdir(exist_ok=True)
    if f.exists() and not replace:
        raise ValueError("已有同名设备")
    save(f, profile.model_dump())
    return str(f)


def discover():
    from serial.tools.list_ports import comports

    ports = [dict(path=p.device, serial=p.serial_number, description=p.description) for p in comports()]
    usb = []
    for d in Path("/sys/bus/usb/devices").glob("*"):
        try:
            if (
                (d / "idVendor").exists()
                and not d.name.startswith("usb")
                and (d / "bDeviceClass").read_text().strip() != "09"
            ):
                usb.append(
                    {
                        k: (d / k).read_text().strip()
                        for k in ("idVendor", "idProduct", "serial", "product")
                        if (d / k).exists()
                    }
                )
        except OSError:
            continue
    return dict(serial=ports, usb=usb)
