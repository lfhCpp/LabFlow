"""Summarize acquired data and read actual state without opening a second session."""

import re

import numpy as np
from labflow.instruments import REQUESTS


def contract(m, action):
    if action in m.operations:
        policy = m.operations[action].policy
        if policy:
            return policy.model_dump()
        effect, readback, recovery = "unknown", "snapshot", "driver_defined"
    else:
        effect, readback, recovery = (
            {
                "configure": ("configure", "verify", "retain"),
                "burst": ("output", "verify", "off"),
                "upload_waveform": ("configure", "driver_defined", "off"),
                "start": ("capture", "status", "stop"),
                "stop": ("stop", "status", "driver_defined"),
                "capture": ("capture", "snapshot", "stop"),
                "capture_frame": ("capture", "snapshot", "driver_defined"),
                "capture_events": ("capture", "snapshot", "restore"),
            }.get(action, ("read", "response", "unchanged"))
            if action not in m.queries
            else ("read", "response", "unchanged")
        )
    return dict(effect=effect, readback=readback, recovery=recovery, settling_s=None, retry="never")


def capability_report(m):
    """Declared surface only. Never grant access or imply hardware acceptance."""
    groups = {}
    for action in m.actions:
        groups.setdefault(contract(m, action)["effect"], []).append(action)
    missing = [item[8:].strip() for item in m.unknowns if item.startswith("missing:")]
    if m.role in ("n14xx", "mhv4") and set(groups) <= {"read"}:
        missing.append("Voltage setting and output switching / 设压与输出开关")
    return dict(
        scope="definition_only",
        access=(
            "none"
            if not groups
            else "read_only"
            if set(groups) == {"read"}
            else "unclassified"
            if "unknown" in groups
            else "active"
        ),
        by_effect=groups,
        missing=missing,
        hardware_test="not_assessed",
        emergency_stop=m.emergency_stop or "undeclared",
    )


def capabilities(m):
    from labflow.campaign import Burst, Scope

    bounds = {
        **{k: s.model_json_schema() for k, s in REQUESTS.items()},
        "configure": {
            "group": [0, 3],
            "threshold_adc": [0, 4095],
            "parameter": "threshold",
            "unit": "ADC code",
            "firmware": "non-DPP",
            "step": 1,
        },
        "start": {
            "seconds": [1, 86400],
            "target_events": "positive integer, raw trigger or QDC hit",
            "idle_timeout_s": "0 < t <= seconds",
        },
        "capture": Scope.model_json_schema(),
        "burst": Burst.model_json_schema(),
    }
    return dict(
        capability_report=capability_report(m),
        emergency_stop=m.emergency_stop or "undeclared",
        monitoring=m.monitor.model_dump() if m.monitor else dict(source="undeclared"),
        adapter=m.adapter,
        interface=m.role,
        driver_script=m.driver,
        verification=m.verification,
        specifications=m.n14xx.model_dump(exclude={"verification"}) if m.n14xx else None,
        sources=m.sources,
        unknowns=m.unknowns,
        parameters=[v.model_dump() for v in m.parameters],
        queries=m.queries,
        actions={
            a: dict(
                contract=contract(m, a),
                approval="operator"
                if a in m.operations or a in (*REQUESTS, "capture", "burst", "configure", "start", "stop")
                else "read",
                limits=m.operations[a].model_dump() if a in m.operations else bounds.get(a, {}),
            )
            for a in m.actions
        },
        readback={
            "plugin": "Driver settings via identity and settings hooks",
            "caen_dig2": "CUP, firmware type, ADC rate, Scope trigger configuration, enabled channels",
            "visa_scope": "scope transfer settings and acquisition state",
            "visa_awg": "outputs, shape, voltage, offset",
            "scope": "identity, CH scales, acquisition status, trigger mode",
            "generator": "identity, output state, frequency, voltage, offset",
            "dt5740": "board, configuration when idle",
            "scpi": "identity, explicit named queries",
            "n14xx": "VMON (V), IMON (µA), POL, STAT, BDILK, BDALARM",
            "mhv4": "USB serial only, raw RU, RI, RP per channel",
            "n1081b": "operator-declared serial, live version, functions and configuration A–D",
        }.get(m.role),
        screen=m.role == "scope",
        settling_s=None,
    )


def summarize(rows, ch, pre, sign, bins, trace, points):
    if not (
        type(ch) is int
        and 0 <= ch < 64
        and 3 <= pre <= 65536
        and sign in (-1, 1)
        and 4 <= bins <= 1024
        and 16 <= points <= 8192
        and trace in ("raw_adc", "trace1", "trace2", "samples")
    ):
        raise ValueError("无效通道、极性、采样范围或直方图参数")
    selected = [r for r in rows if r.get("channel_id") == ch]
    if not selected:
        return dict(available=False, reason="最近预览块无该通道")
    values = []
    last = None
    for row in selected:
        if trace not in row:
            continue
        a = np.asarray(row[trace], dtype=float)
        if a.ndim != 1 or len(a) <= pre or not np.isfinite(a).all():
            continue
        mean = float(a[:pre].mean())
        values.append(float((sign * (a[pre:] - mean)).max()))
        last = dict(
            samples=a[:points].tolist(),
            total_samples=len(a),
            baseline=mean,
            rms=float(a[:pre].std()),
            trace=trace,
        )
    kind = trace + " peak above baseline (codes)"
    if not values:
        values = [float(r["charge"]) for r in selected if "charge" in r]
        kind = "QDC charge (codes)"
    if not values:
        return dict(available=False, reason="无指定波形或有效积分值，请检查预触发点数与固件")
    counts, edges = np.histogram(values, bins=bins)
    return dict(
        available=True,
        channel=ch,
        pre=pre,
        sign=sign,
        waveform=last,
        spectrum=dict(
            kind=kind, counts=counts.tolist(), edges=edges.tolist(), entries=len(values), calibrated=False
        ),
        sampled=True,
    )


def observe(hub, msg):
    key = msg["key"]
    p, m, folder, dev, _ = hub.handles[key]
    if (
        not folder
        or hub.profile(key) != (p, m, folder)
        or hub.links[key]["lease"] != msg["lease"]
        or hub.links[key]["state"] != "ready"
    ):
        raise PermissionError("需重新核对连接")
    info = dev.identity(p)
    if info != hub.links[key]["identity"]:
        raise OSError("Identity changed, reconnect")
    return dev.observe(p, info, hub.links[key])


def screenshot(hub, msg, confirm):
    key = msg["key"]
    if hub.links[key]["driver"] != "scope":
        raise ValueError("仅支持已核对的 Tek MDO 示波器")
    before = observe(hub, msg)
    if not re.search(r"FV:\s*v?\d", hub.handles[key][0].firmware or "", re.I):
        raise ValueError("请先核实并固定固件")
    dev = hub.handles[key][3]
    return dev.module.screenshot(
        dev.dev, key, msg, before, hub.links[key]["root"], confirm, lambda: observe(hub, msg)
    )
