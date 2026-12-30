"""Review channel and clock assumptions before studying the validation amplitudes."""

from collections import Counter

import h5py
from caen_autodaq.storage import inspect, rows
from caen_autodaq.storage.integrity import bounds

from .inputs import digest
from .protocol import Protocol
from .sampling import sample_archive
from .study import _preflight, _split
from .waveform import recorded_period


def describe(path):
    data = inspect(path)
    if data["state"] != "closed":
        raise ValueError("请选择已关闭归档")
    meta = data["metadata"]
    dt = recorded_period(meta)
    counts = Counter()
    with h5py.File(path, "r") as f:
        for i in range(0, data["rows"], 8192):
            for row in rows(f, i, i + 8192, {"channel_id", "board", "probe", "analog_probe"}):
                counts[
                    row.get("board"), row["channel_id"], row.get("probe", row.get("analog_probe"))
                ] += 1
        traces = {
            k: dict(
                records=len(g["event_id"]),
                sampling=sample_archive(g),
                dtype=str(g["values"].dtype),
                unit=meta.get("trace_units", {}).get(k, meta.get("unit")),
            )
            for k, g in f["waveforms"].items()
        }
    return dict(
        path=data["path"],
        rows=data["rows"],
        fields=data["fields"],
        traces=traces,
        channels=[dict(board=b, channel=c, probe=p, rows=n) for (b, c, p), n in counts.most_common(128)],
        truncated=len(counts) > 128,
        dt_s=dt,
        trace_identity=meta.get("trace_identity"),
        partial=bool(data.get("run_summary", {}).get("partial"))
        or meta.get("source_state", "closed") != "closed",
        note="目录统计未核验全部数据。时基未知时，按微秒成形需另行核实采样率。",
    )


def _coverage(info, p, start, stop, *, sample=False):
    selected = []
    counts = Counter()
    identities = Counter()
    with h5py.File(info["path"], "r") as f:
        g = f["waveforms"][p.trace]
        for i in range(start, stop, 8192):
            end = min(stop, i + 8192)
            lo, hi = bounds(g["event_id"], i, end)
            positions = (
                {int(row): lo + k for k, row in enumerate(g["event_id"][lo:hi])}
                if sample and len(selected) < 12
                else {}
            )
            lengths = dict(zip(g["event_id"][lo:hi].tolist(), g["length"][lo:hi].tolist(), strict=True))
            for j, r in enumerate(
                rows(f, i, end, {"channel_id", "board", "probe", "analog_probe", "flags"}), i
            ):
                b = r.get("board")
                probe = r.get("probe", r.get("analog_probe"))
                if (
                    r["channel_id"] != p.channel
                    or p.board not in (None, b)
                    or p.probe not in (None, probe)
                ):
                    counts["unselected"] += 1
                elif j not in lengths:
                    counts["missing_trace"] += 1
                else:
                    identities[b, probe, lengths[j], str(g["values"].dtype)] += 1
                    if p.flags_zero and "flags" not in r:
                        counts["missing_flags"] += 1
                    elif p.flags_zero and r["flags"] != 0:
                        counts["flagged"] += 1
                    else:
                        counts["eligible"] += 1
                        if sample and len(selected) < 12:
                            selected.append(positions[j])
        sampling = sample_archive(g, selected) if sample else None
    if sum(counts.values()) != stop - start:
        raise ValueError("预检行数不一致")
    return dict(
        start=start,
        stop_exclusive=stop,
        rows=stop - start,
        upper_bound=counts["eligible"],
        accounting=dict(counts),
        sampling=sampling,
        identity=next(iter(identities)) if len(identities) == 1 else None,
        identities=len(identities),
        sha256=info["sha256"],
    )


def preflight_study(path, protocol, validation_path=None):
    p = Protocol.model_validate(protocol)
    source = _preflight(path, p)
    meta = source["metadata"]
    p = p.resolve(meta)
    validation = source if validation_path is None else _preflight(validation_path, p)
    start, split = _split(source, validation, p)
    train = _coverage(source, p, 0, p.train_rows, sample=True)
    test = _coverage(validation, p, start, min(validation["rows"], start + p.validation_rows))
    blockers = []
    warnings = []
    if train["sampling"]["warning"]:
        warnings.append(train["sampling"]["warning"])
    if train["upper_bound"] < p.min_roi_entries:
        blockers.append("训练段匹配条数低于峰区最低计数")
    if test["upper_bound"] < p.target:
        blockers.append("验证段即使无额外剔除也达不到目标")
    if not train["identity"] or train["identity"] != test["identity"]:
        blockers.append("请核对板号、探针、波形长度与类型，两段需匹配且各自唯一")
    if train["accounting"].get("missing_flags") or test["accounting"].get("missing_flags"):
        blockers.append("筛选要求标志位，但部分记录缺失")
    for part in [train, test]:
        if part["identity"]:
            n = part["identity"][2]
            if n <= p.pre + 2 or any(
                s.kind == "trapezoid" and 2 * s.rise + s.flat >= n for s in p.filters
            ):
                blockers.append("波形长度不足以容纳基线或梯形窗口")
                break
    dt = recorded_period(meta, p.dt_s)
    clock = "archive" if recorded_period(meta) is not None else "protocol" if dt else "unknown"
    if clock == "protocol":
        warnings.append("时间间隔来自协议，请记录采样率依据")
    if split != "separate_files":
        warnings.append("训练与验证同源，需用独立采集验证泛化")
    for info in [source] if source is validation else [source, validation]:
        if digest(info["path"]) != info["sha256"]:
            raise ValueError("预检期间输入文件发生变化")
    return dict(
        blockers=blockers,
        warnings=warnings,
        split=split,
        training=train,
        validation=test,
        target=p.target,
        dt_s=dt,
        clock_source=clock,
        filters_samples=[s.spec() for s in p.filters],
        note="上限只计通道、探针、波形存在性和标志筛选。未筛选噪声、堆积、饱和或拟合，不能当作有效事件数。",
    )
