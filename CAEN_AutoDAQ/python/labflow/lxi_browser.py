"""Standalone DNS-SD reader for native Linux and Windows network interfaces."""

import json
import queue
import sys
import threading
import time
from ipaddress import IPv4Address

from ifaddr import get_adapters
from zeroconf import IPVersion, ServiceBrowser, Zeroconf


def interfaces():
    return sorted(
        {
            ip.ip
            for a in get_adapters()
            for ip in a.ips
            if ip.is_IPv4 and not IPv4Address(ip.ip).is_loopback
        }
    )


def clean(value):
    return "".join(c for c in value if c.isprintable() and c not in "<>")[:90].strip()


def main():
    stop = threading.Event()

    def watchdog():
        sys.stdin.readline()
        stop.set()

    threading.Thread(target=watchdog, daemon=True).start()
    while not stop.is_set():
        addresses = interfaces()
        events = queue.Queue(maxsize=256)
        found = {}

        def change(zeroconf, service_type, name, state_change, events=events):
            try:
                events.put_nowait((service_type, name, state_change.name))
            except queue.Full:
                pass

        with Zeroconf(ip_version=IPVersion.V4Only) as zc:
            browser = ServiceBrowser(zc, ["_lxi._tcp.local.", "_vxi-11._tcp.local."], handlers=[change])
            check = time.monotonic()
            try:
                while not stop.is_set():
                    if time.monotonic() >= check:
                        if addresses != interfaces():
                            break
                        check = time.monotonic() + 3
                        print(json.dumps(list(found.values())), flush=True)
                    try:
                        kind, name, event = events.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if event == "Removed":
                        found.pop(name, None)
                    else:
                        info = zc.get_service_info(kind, name, timeout=1600)
                        if info is None:
                            continue
                        props = {
                            k.decode(errors="ignore").lower(): clean((v or b"").decode(errors="replace"))
                            for k, v in info.properties.items()
                        }
                        for ip in info.parsed_addresses(IPVersion.V4Only):
                            addr = IPv4Address(ip)
                            if (
                                addr.is_loopback
                                or addr.is_multicast
                                or addr.is_unspecified
                                or addr.is_reserved
                            ):
                                continue
                            if len(found) < 128 or name in found:
                                found[name] = dict(
                                    address=ip,
                                    manufacturer=props.get("manufacturer", ""),
                                    model=props.get("model", ""),
                                    service=kind.split(".")[0],
                                    name=clean(name.split("._")[0]),
                                )
                            break
                    print(json.dumps(list(found.values())), flush=True)
            finally:
                browser.cancel()


if __name__ == "__main__":
    main()
