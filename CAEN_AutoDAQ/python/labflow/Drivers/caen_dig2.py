"""Independent CAEN FELib/Dig2 Scope endpoint. No legacy SDK, resets or firmware writes."""

import math
import time

from caen_autodaq.devices.controlled import reviewed
from caen_autodaq.storage import Archive
from caen_autodaq.storage import verify as verify_archive
from labflow.instruments import DIG2
from labflow.tek import _check_cancel
from labflow.wave_records import waveform_meta


def connect(stack, p):
    from caen_felib import device

    p.validate_driver("caen_dig2")
    return stack.enter_context(device.connect("dig2://" + p.connection.address))


def probe_address(cfg):
    from caen_felib import device

    with device.connect("dig2://" + cfg.address) as board:
        return probe(board)


def probe(dev):
    model = dev.get_value("/par/ModelName").strip().upper()
    serial = dev.get_value("/par/SerialNum").strip()
    firmware = dev.get_value("/par/CupVer").strip()
    if model.lower() not in DIG2 or not serial.isdecimal() or not firmware:
        raise PermissionError("Dig2 model, serial or CUP mismatch")
    channels = int(dev.get_value("/par/NumCh"))
    bits = int(dev.get_value("/par/ADC_Nbit"))
    msps = float(dev.get_value("/par/ADC_SamplRate"))
    capacity, expected_bits, expected_msps = DIG2[model.lower()]
    if channels not in ((16, 32) if capacity == 32 else (64,)) or (bits, msps) != (
        expected_bits,
        expected_msps,
    ):
        raise ValueError("Unexpected channel count, ADC bits or sampling rate")
    return dict(
        manufacturer="CAEN",
        family="CAEN Dig2",
        model=model,
        serial=serial,
        firmware=firmware,
        fw_type=dev.get_value("/par/FwType").strip().lower(),
        channels=channels,
        adc_bits=bits,
        adc_msps=msps,
    )


def identity(dev, p):
    info = probe(dev)
    if (
        info["model"] != p.model
        or info["serial"] != p.serial
        or (p.firmware and info["firmware"] != p.firmware)
    ):
        raise PermissionError("Dig2 model, serial or CUP mismatch")
    return info


def settings(dev, p, info):
    if info["fw_type"] != "scope":
        return dict(capture_supported=False)
    keys = ("RecordLengthS", "RecordLengthT", "PreTriggerS", "AcqTriggerSource")
    values = {k: dev.get_value("/par/" + k) for k in keys}
    values["endpoint"] = dev.get_value("/endpoint/par/ActiveEndpoint")
    values["enabled"] = [
        i for i in range(info["channels"]) if dev.get_value(f"/ch/{i}/par/ChEnable").lower() == "true"
    ]
    return values


def layout(info, values):
    if info["fw_type"] != "scope":
        raise PermissionError("Only Scope firmware is approved for raw ADC capture")
    n = int(values["RecordLengthS"])
    pre = int(values["PreTriggerS"])
    dt = 1e-6 / info["adc_msps"]
    if (
        not values["enabled"]
        or not 0 <= pre < n
        or n * info["channels"] > 64000000
        or not math.isclose(float(values["RecordLengthT"]), n * dt * 1e9, rel_tol=1e-8)
    ):
        raise ValueError("Check enabled channels, record length, timebase and memory limits")
    return n, pre, dt


def fields(count, n):
    from caen_felib.device import DataType as T

    return [
        dict(name="TIMESTAMP", type=T.U64),
        dict(name="TRIGGER_ID", type=T.U32),
        dict(name="WAVEFORM", type=T.U16, dim=2, shape=[count, n]),
        dict(name="WAVEFORM_SIZE", type=T.SIZE_T, dim=1, shape=[count]),
    ]


def capture(dev, p, info, request, base, confirm, cancel):
    from caen_felib import error

    def snapshot():
        if identity(dev, p) != info:
            raise PermissionError("Dig2 identity changed")
        return settings(dev, p, info)

    config = snapshot()
    n, pre, dt = layout(info, config)
    if request.software_trigger and "SWTRG" not in config["AcqTriggerSource"].upper().replace(
        " ", ""
    ).split("|"):
        raise ValueError("Enable SWTRG on the instrument first")
    endpoint = dev.get_node("/endpoint/scope")
    armed = changed = False
    stopped = False
    data = None

    def cleanup():
        if armed:
            dev.send_command("/cmd/DisarmAcquisition")
            if not stopped:
                limit = time.monotonic() + 10
                while True:
                    if time.monotonic() > limit:
                        raise TimeoutError("Missing FELib STOP, check board")
                    try:
                        endpoint.read_data(100, data)
                    except error.Error as e:
                        if e.code == error.ErrorCode.STOP:
                            break
                        if e.code != error.ErrorCode.TIMEOUT:
                            raise
        if changed:
            dev.set_value("/endpoint/par/ActiveEndpoint", config["endpoint"])
        if snapshot() != config:
            raise RuntimeError("Dig2 settings changed")

    plan = dict(
        request.model_dump(),
        sequence="Confirm idle, exclusive access, software start. Scope endpoint, arm, start, read, disarm and drain to STOP; discard trailing events.",
        points=n,
    )
    with reviewed(base, info, "capture_events", plan, snapshot, confirm, cancel, cleanup) as folder:
        if snapshot() != config:
            raise RuntimeError("Board configuration changed")
        path = folder / "events.h5"
        meta = waveform_meta(
            info,
            dt_s=dt,
            origin=-pre * dt,
            trace="raw_adc",
            units={"raw_adc": "code"},
            description="CAEN Dig2 Scope WAVEFORM U16",
            format="CAEN Dig2 Scope",
            settings=config,
            pretrigger_samples=pre,
            timestamp_unit="device ticks",
        )
        rows = events = 0
        with Archive(path, meta) as archive:
            data = endpoint.set_read_data_format(fields(info["channels"], n))
            if config["endpoint"].lower() != "scope":
                changed = True
                dev.set_value("/endpoint/par/ActiveEndpoint", "scope")
            if (
                dev.get_value("/endpoint/par/ActiveEndpoint").lower() != "scope"
                or int(dev.get_value("/par/RecordLengthS")) != n
            ):
                raise RuntimeError("Scope endpoint or record length changed")
            _check_cancel(cancel)
            armed = True
            dev.send_command("/cmd/ArmAcquisition")
            dev.send_command("/cmd/SwStartAcquisition")
            deadline = time.monotonic() + request.timeout_s
            sent = False
            while events < request.events:
                _check_cancel(cancel)
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Captured {events}/{request.events} events")
                if request.software_trigger and not sent:
                    dev.send_command("/cmd/SendSwTrigger")
                    sent = True
                try:
                    endpoint.read_data(100, data)
                except error.Error as e:
                    if e.code == error.ErrorCode.TIMEOUT:
                        continue
                    stopped = e.code == error.ErrorCode.STOP
                    raise
                sent = False
                stamp, trig, wave, sizes = (a.value for a in data)
                channels = [i for i, size in enumerate(sizes) if size]
                if channels != config["enabled"] or any(int(sizes[i]) != n for i in channels):
                    raise ValueError("Unexpected Dig2 channel mask or sample count")
                archive.append(
                    [
                        dict(
                            channel_id=i,
                            frame=events,
                            timestamp=int(stamp.item()),
                            trigger_id=int(trig.item()),
                            raw_adc=wave[i, :n].copy(),
                        )
                        for i in channels
                    ]
                )
                events += 1
                rows += len(channels)
    if verify_archive(path)["rows"] != rows:
        raise RuntimeError("Archive verification failed")
    return dict(
        path=str(path),
        events=events,
        rows=rows,
        channels=channels,
        trace="raw_adc",
        dt_s=dt,
        audit=str(folder / "audit.jsonl"),
    )


def run_reviewed(dev, p, info, action, spec, base, confirm, cancel, root):
    if action != "capture_events":
        raise ValueError(action)
    return capture(dev, p, info, spec, base, confirm, cancel)


def execute(dev, p, action, params, folder, cancel):
    info = identity(dev, p)
    if info["fw_type"] != "scope" or cancel.is_set():
        raise PermissionError("Idle Scope firmware required")
    state = settings(dev, p, info)
    value = params["value"]
    if action == "enable_channel":
        ch = params["channel"]
        if ch >= info["channels"] or (not value and set(state["enabled"]) == {ch}):
            raise ValueError("Invalid or last enabled channel")
        path = f"/ch/{ch}/par/ChEnable"
    elif action == "set_samples":
        if value <= int(state["PreTriggerS"]) or value * info["channels"] > 64000000:
            raise ValueError("Check pretrigger and memory")
        path = "/par/RecordLengthS"
    elif action == "set_pretrigger":
        if value >= int(state["RecordLengthS"]):
            raise ValueError("Pretrigger exceeds record length")
        path = "/par/PreTriggerS"
    elif action == "set_trigger_source" and value in ("SWTRG", "TRGIN"):
        path = "/par/AcqTriggerSource"
    else:
        raise ValueError("Unknown setting")
    dev.set_value(path, str(value))
    return dict(path=path, requested=value)


def verify(action, params, before, observed):
    v = params["value"]
    expected = dict(before)
    if action == "enable_channel":
        enabled = set(before["enabled"])
        (enabled.add if v else enabled.discard)(params["channel"])
        expected["enabled"] = sorted(enabled)
    elif action == "set_samples":
        if not math.isclose(
            float(observed["RecordLengthT"]),
            float(before["RecordLengthT"]) * v / int(before["RecordLengthS"]),
            rel_tol=1e-8,
        ):
            return False
        expected.update(RecordLengthS=str(v), RecordLengthT=observed["RecordLengthT"])
    elif action == "set_pretrigger":
        expected["PreTriggerS"] = str(v)
    elif action == "set_trigger_source":
        expected["AcqTriggerSource"] = v
    else:
        return False
    return expected == observed
