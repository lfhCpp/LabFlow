"""Summarize acquired data and read actual state without opening a second session."""

import re
from pathlib import Path
from uuid import uuid4

import numpy as np
from labflow import tek
from labflow.instruments import REQUESTS
from labflow.topology import MONITORS
from labflow.workspace import save

from ..storage import now
from . import plugins
from .monitors import readback
from .transports import identity


def capabilities(m):
    from labflow.campaign import Burst, Scope

    bounds = {
        **{k: s.model_json_schema() for k, s in REQUESTS.items()},
        "configure": {"group": [0, 3], "threshold_adc": [0, 4095], "firmware": "non-DPP", "step": 1},
        "start": {
            "seconds": [1, 86400],
            "target_events": "positive integer, raw trigger or QDC hit",
            "idle_timeout_s": "0 < t <= seconds",
        },
        "capture": Scope.model_json_schema(),
        "burst": Burst.model_json_schema(),
    }
    return dict(
        adapter=m.adapter,
        driver_script=m.driver,
        verification=m.verification,
        specifications=m.n14xx.model_dump(exclude={"verification"}) if m.n14xx else None,
        sources=m.sources,
        unknowns=m.unknowns,
        parameters=[v.model_dump() for v in m.parameters],
        queries=m.queries,
        actions={
            a: dict(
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
        }.get(m.adapter),
        screen=m.adapter == "scope",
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
    if m.adapter == "dt5740":
        if hub.board.state["active"]:
            raise RuntimeError("采集中请使用缓存，禁止并发访问 SDK")
        return dict(
            at=now(), board=hub.board.require().info(), configuration=hub.board.refresh()["configuration"]
        )
    info = identity(dev, p, m.adapter, m.idn)
    if isinstance(dev, plugins.Session):
        return dict(at=now(), identity=info, settings=dev.settings(p, info))
    if m.adapter == "n14xx":
        if info != hub.links[key]["identity"]:
            raise OSError("N14xx identity changed, reconnect")
        return dict(readback(dev, p, m.adapter, info), verification=hub.links[key]["verification"])
    if m.adapter in MONITORS:
        return readback(dev, p, m.adapter, info)
    if m.adapter == "scope":
        keys = ["ACQ:STATE", "ACQ:MODE", "TRIG:A:MODE", "HOR:RECO", "CH1:SCA", "CH1:COUP"]
    elif m.adapter == "generator":
        keys = [
            v
            for i in range(1, int(info["model"][-1]) + 1)
            for v in (f"OUTP{i}:STAT", f"SOUR{i}:FREQ", f"SOUR{i}:VOLT", f"SOUR{i}:VOLT:OFFS")
        ]
    else:
        keys = []
    return dict(at=now(), identity=info, settings=tek._read(dev, keys))


def screenshot(hub, msg, confirm):
    key = msg["key"]
    if hub.links[key]["driver"] != "scope":
        raise ValueError("仅支持已核对的 Tek MDO 示波器")
    before = observe(hub, msg)
    if not re.search(r"FV:\s*v?\d", hub.handles[key][0].firmware or "", re.I):
        raise ValueError("请先核实并固定固件")
    dev = hub.handles[key][3]
    directory = dev.query("FILESYSTEM:CWD?").strip()
    fmt = dev.query("SAVE:IMAGE:FILEFORMAT?").strip().upper()
    if fmt != "PNG":
        raise ValueError("请在示波器面板将图像格式设为 PNG，关闭响应头")
    name = "LF" + uuid4().hex[:12] + ".png"
    folder = Path(msg["folder"]).resolve()
    if not folder.is_relative_to(Path(hub.links[key]["root"]) / "Experiments"):
        raise ValueError("无效归档目录")
    plan = dict(
        device=key,
        serial=hub.links[key]["serial"],
        instrument_directory=directory,
        file=name,
        before=before,
    )
    if not confirm or not confirm(plan):
        raise PermissionError("未批准截图")
    if dev.query("FILESYSTEM:CWD?").strip() != directory:
        raise ValueError("存储位置已变化")
    if (
        observe(hub, msg)["identity"] != before["identity"]
        or dev.query("SAVE:IMAGE:FILEFORMAT?").strip().upper() != fmt
    ):
        raise ValueError("设备身份或图像格式已变化")
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / name
    audit = path.with_suffix(".json")
    save(audit, plan)
    try:
        dev.write(f'SAVE:IMAGE "{name}"')
        if dev.query("*OPC?").strip() != "1":
            raise RuntimeError("截图未完成")
        dev.write(f'FILESYSTEM:READFILE "{name}"')
        raw = dev.read_raw()
        if len(raw) > 16000000 or not raw.startswith(b"\x89PNG\r\n\x1a\n") or b"IEND" not in raw[-16:]:
            raise ValueError("返回内容不是完整 PNG")
        with path.open("xb") as out:
            out.write(raw)
        return dict(file=str(path), serial=plan["serial"], at=now(), source="instrument")
    except Exception as exc:
        plan["error"] = str(exc)
        raise
    finally:
        try:
            plan["after"] = observe(hub, msg)
        except Exception as exc:
            plan["readback_error"] = str(exc)
            hub.links[key]["state"] = "unknown"
            raise
        finally:
            save(audit, plan)
