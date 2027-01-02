"""Offline planning and local consent for known LAN endpoints."""

import hashlib
import json
import re
from ipaddress import IPv4Address
from pathlib import Path

from .devices import Connection, DeviceProfile, catalog, discover
from .topology import Instrument, read_json
from .workspace import root, save, settings


def endpoint(address, protocol="auto", options=None):
    address = address.strip()
    if protocol == "auto":
        protocol = (
            "serial"
            if address.startswith("/dev/")
            else "visa_usb"
            if address.startswith("USB")
            else "tcp_socket"
            if ":" in address and "::" not in address
            else "visa_tcpip"
        )
    if protocol == "visa_tcpip" and "::" not in address:
        if re.fullmatch("[0-9.]+", address):
            IPv4Address(address)
        address = f"TCPIP0::{address}::inst0::INSTR"
    return Connection(type=protocol, address=address, **(options or {}))


def candidates():
    data = discover()
    data["neighbors"] = []
    try:
        for line in Path("/proc/net/arp").read_text().splitlines()[1:]:
            ip, _, flags, _, _, interface = line.split()
            if int(flags, 16) & 2:
                data["neighbors"].append(dict(ip=str(IPv4Address(ip)), interface=interface))
    except (OSError, ValueError):
        pass
    # On WSL, Linux ARP often contains only the virtual gateway.
    import subprocess

    arp = Path("/mnt/c/Windows/System32/arp.exe")
    if arp.exists() and "microsoft" in Path("/proc/version").read_text().lower():
        try:
            cache = subprocess.check_output([str(arp), "-a"], stderr=subprocess.DEVNULL, timeout=2)
            interface = "Windows"
            for line in cache.decode("ascii", "ignore").splitlines():
                header = re.search(r"(\d+\.\d+\.\d+\.\d+)\s+---", line)
                if header:
                    interface = "Windows " + header[1]
                row = re.match(r"\s*([0-9.]+)\s+((?:[\da-f]{2}-){5}[\da-f]{2})\s+", line, re.I)
                if row and not int(row[2][:2], 16) & 1:
                    data["neighbors"].append(dict(ip=str(IPv4Address(row[1])), interface=interface))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    for u in data["usb"]:
        if all(u.get(k) for k in ("idVendor", "idProduct", "serial")):
            u["candidate"] = "USB0::0x{idVendor}::0x{idProduct}::{serial}::INSTR".format(**u)
    data["warning"] = "仅本机缓存，未验证仪器或协议。WSL 可能只显示虚拟网关。"
    return data


def guidance():
    _, models, _, errors = catalog()
    return dict(
        resources=candidates(),
        instruments={
            k: dict(
                name=m.name,
                adapter=m.adapter,
                interface=m.role,
                driver=m.driver,
                actions=m.actions,
                verification=m.verification,
                emergency_stop=m.emergency_stop or "undeclared",
            )
            for k, m in models.items()
        },
        errors=errors,
        protocols=Connection.model_json_schema(),
        instrument_schema=Instrument.model_json_schema(),
        device_schema=DeviceProfile.model_json_schema(),
    )


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def proposal(cfg, info, selected=None):
    from .instruments import match_visa
    from .tek import _MODELS

    _, models, profiles, _ = catalog()
    model, serial = info["model"], str(info["serial"])
    if (
        not model
        or not serial
        or serial.upper() in {"N/A", "NONE", "UNKNOWN", "0", "-"}
        and cfg.type != "caen_usb"
    ):
        raise ValueError("缺少可靠型号或序列号，请人工核对")
    vendor = info.get("manufacturer", "CAEN" if cfg.type == "caen_usb" else "")
    key = selected
    if cfg.type == "dig2":
        if vendor != "CAEN" or (key and key != model.lower()):
            raise ValueError("Dig2 model mismatch")
        key = model.lower()
    if not key:
        matches = [
            k
            for k, m in models.items()
            if m.idn and m.idn.manufacturer == vendor and m.idn.model == model
        ]
        matches = [k for k in matches if models[k].queries] or matches
        if cfg.type == "caen_usb":
            key = "dt5740"
        elif len(matches) > 1:
            raise ValueError("有多个匹配定义，请手动选择 " + " / ".join(matches))
        elif matches:
            key = matches[0]
        elif cfg.type.startswith("visa_") and match_visa(vendor, model):
            key = match_visa(vendor, model)
        elif cfg.type.startswith("visa_") and vendor.upper().lstrip(":") == "TEKTRONIX":
            key = next(
                (
                    k
                    for k, pattern in _MODELS.items()
                    if re.fullmatch(pattern, model) and k in models and models[k].role == k
                ),
                None,
            )
    if key and key not in models:
        raise ValueError("未安装仪器定义 " + key)
    if (
        key
        and models[key].idn
        and (models[key].idn.manufacturer, models[key].idn.model) != (vendor, model)
    ):
        raise ValueError("厂商或型号与定义不匹配")
    new = None
    if not key or not models[key].actions:
        if cfg.type in ("caen_usb", "dig2"):
            raise ValueError("请选择 DT5740 定义")
        base = models.get(key)
        key = "scpi_" + digest([vendor, model, key])[:16]
        new = Instrument(
            id=key,
            name=(vendor + " " + model).strip()[:64],
            adapter="scpi",
            emergency_stop="none",
            idn=dict(manufacturer=vendor, model=model),
            sources=["*IDN?", *(base.sources[:31] if base else [])],
            ports=base.ports if base else [],
            unknowns=["仅核对身份，端口与控制指令需按手册确认"],
        )
        if key in models:
            if models[key] != new:
                raise ValueError("已有同名定义，请明确选择该定义")
            new = None
    p = DeviceProfile(
        id="dev_" + digest([vendor, model, serial])[:14],
        name=(model + " · " + serial)[:64],
        instrument=key,
        serial=serial,
        model=model,
        firmware=str(info.get("firmware") or ""),
        connection=cfg,
    )
    p.validate_driver((new or models[key]).role)
    for prev in profiles.values():
        if prev.connection.address == cfg.address or (prev.serial == serial and prev.model == model):
            raise ValueError("已有记录 " + prev.id + "，请从左侧核对地址并连接")
    return p, new


def consent_file():
    return settings().with_name("TrustedConnections.json")


def trusted():
    path = consent_file()
    if not path.exists():
        return {}
    return read_json(path).get(str(root()), {})


def remember(key, plan=None):
    path = consent_file()
    data = read_json(path) if path.exists() else {}
    entries = data.setdefault(str(root()), {})
    if plan is None:
        entries.pop(key, None)
    else:
        if plan.get("model", {}).get("adapter") == "plugin" and not plan["model"].get("interface"):
            raise ValueError("Connect Python drivers manually after local review")
        if plan["profile"].get("instrument") == "n1081b":
            raise ValueError("Verify N1081B endpoint manually before login")
        if plan["profile"]["connection"]["type"] not in ("visa_tcpip", "tcp_socket"):
            raise ValueError("仅允许自动连接已核对的网口设备")
        entries[key] = digest(plan)
    save(path, data)
