import argparse
import json
import os
import sys
import time
from pathlib import Path

from ..storage import asjson, import_root, inspect, verify


def local_confirmation(action):
    """Only an interactive operator can approve this particular action."""
    if not sys.stdin.isatty():
        raise PermissionError("现场确认需要交互式终端")
    print(json.dumps(action, ensure_ascii=False, indent=2), file=sys.stderr)
    print(
        "检查序列号、负载、量程、触发和上述全部设置。输入 CONFIRM 才会执行，回车取消。", file=sys.stderr
    )
    return sys.stdin.readline().strip() == "CONFIRM"


def progress(item):
    print(asjson(item), file=sys.stderr, flush=True)


def main():
    if sys.argv[1:2] == ["deps"]:
        from labflow.dependency_setup import main as deps

        return deps(sys.argv[2:])
    if sys.argv[1:2] == ["agent"]:
        from ..mcp.manual import main as manual

        return manual(sys.argv[2:])
    if sys.argv[1:2] and sys.argv[1] in ("device", "devices", "service"):
        from ..devices.cli import main as device_cli

        return device_cli(sys.argv[1:])
    p = argparse.ArgumentParser(prog="labflow", description="Linux 实验编排、波形处理与可复现分析")
    sub = p.add_subparsers(dest="cmd", required=True)
    for command in ("service", "devices", "device"):
        sub.add_parser(command)
    sub.add_parser("deps", help="Plugin dependency check, installation and offline migration")
    sub.add_parser("versions")
    mcp_modes = sub.add_parser("mcp").add_mutually_exclusive_group()
    mcp_modes.add_argument(
        "--compact", action="store_true", help="Ten tools with on-demand capability discovery"
    )
    mcp_modes.add_argument("--full", action="store_true", help="Legacy complete tool list")
    mcp_modes.add_argument(
        "--portable",
        action="store_true",
        help="Expose desktop-managed jobs only for cross-client handoff",
    )
    sub.add_parser("gui").add_argument("path", nargs="?")
    sub.add_parser("connections")
    sub.add_parser("wavedaq")
    sub.add_parser("studio").add_argument("path", nargs="?")
    sub.add_parser("enumerate").add_argument("indices", nargs="+", type=int)
    r = sub.add_parser("import-root")
    r.add_argument("path")
    r.add_argument("--limit", type=int)
    r.add_argument("--start", type=int, default=0)
    r.add_argument("--base", default="data")
    matrix = sub.add_parser("import-series", help="将仪器的二维 HDF5 波形转为实验归档")
    matrix.add_argument("path")
    matrix.add_argument("--dataset", required=True)
    matrix.add_argument("--channel", required=True, type=int)
    matrix.add_argument("--unit", required=True)
    matrix.add_argument("--dt-s", type=float)
    matrix.add_argument("--sample-rate-hz", type=float, help="实际波形采样率，单位 Hz")
    matrix.add_argument("--start", type=int, default=0)
    matrix.add_argument("--limit", type=int)
    matrix.add_argument("--base", default="data")
    sub.add_parser("inspect").add_argument("path")
    v = sub.add_parser("verify")
    v.add_argument("path")
    v.add_argument("--recover-to")
    v.add_argument("--check-source", action="store_true")
    wf = sub.add_parser("waveform", help="通用波形分析，支持 CSV、HDF5 和采集归档")
    wf.add_argument("path")
    wf.add_argument("--params", type=json.loads, help="完整 JSON 参数，单独使用")
    wf.add_argument("--trace", help="通道列名或数据集名")
    wf.add_argument("--pre", type=int, help="基线点数")
    wf.add_argument("--row", type=int)
    wf.add_argument("--sample-rate-msps", type=float, help="实际波形采样率 MS/s，默认从文件读取")
    wf.add_argument("--shaping-us", type=float, help="各级 RC 时间常数，默认 0.5 μs")
    wf.add_argument("--cr-us", type=float, help="CR 时间常数，默认跟随成形时间")
    wf.add_argument("--pz-us", type=float, help="极零补偿时间常数，默认关闭")
    wf.add_argument("--order", type=int, help="RC 级数，默认 4")
    study = sub.add_parser("study", help="以冻结协议比较两段真实归档")
    study.add_argument("path")
    study.add_argument("--protocol", required=True)
    study.add_argument("--validation")
    study.add_argument("--base", default="results")
    audit = sub.add_parser("audit", help="核对报告、事件账本与源数据")
    audit.add_argument("folder")
    audit.add_argument("--recompute", action="store_true")
    audit.add_argument("--artifacts-only", action="store_true")
    audit.add_argument("--parent", help="同时复核原实验和复验的关联")
    review = sub.add_parser("pulses", help="冻结实验后复核前沿、对齐波形与幅度关联")
    review.add_argument("study")
    review.add_argument("--base", default="results")
    repeat = sub.add_parser("replicate", help="锁定原参数，用后续记录或另一归档复验")
    repeat.add_argument("parent")
    repeat.add_argument("--base", default="results")
    source = repeat.add_mutually_exclusive_group(required=True)
    source.add_argument("--later", action="store_true")
    source.add_argument("--validation")
    campaign = sub.add_parser("campaign", help="按 JSON 实验计划编排采集和离线分析")
    campaign.add_argument("recipe")
    campaign.add_argument("--base", default="results")
    campaign.add_argument("--execute", action="store_true", help="默认只审查协议，实机还需逐次现场确认")
    sub.add_parser("instruments", help="仅显示本地配置，不扫描设备")
    probe = sub.add_parser("identify")
    probe.add_argument("kind", choices=("scope", "generator"))
    for name in ("scope", "burst"):
        hw = sub.add_parser(name)
        hw.add_argument("--params", type=json.loads, required=True)
        hw.add_argument("--base", default="data")
    for cmd in ["probe", "acquire", "threshold", "redecode"]:
        a = sub.add_parser(cmd)
        a.add_argument("--usb", type=int, default=0)
        if cmd == "acquire":
            a.add_argument("--seconds", required=True, type=int)
            a.add_argument("--target-events", type=int)
            a.add_argument("--idle-timeout-s", type=float)
        if cmd == "threshold":
            a.add_argument("--group", required=True, type=int)
            a.add_argument("--value", required=True, type=int)
        if cmd == "redecode":
            a.add_argument("path")
    for cmd in ("analyze", "batch", "scan", "crosstalk"):
        a = sub.add_parser(cmd)
        a.add_argument("paths", nargs="+" if cmd == "batch" else 1)
        a.add_argument("--params", type=json.loads, default={})
    args = p.parse_args()
    cmd = args.cmd
    try:
        if cmd == "versions":
            from _caen_hw import versions

            out = versions()
        elif cmd == "study":
            from labflow.study import Protocol, run_study

            out = run_study(
                args.path,
                Protocol.model_validate_json(Path(args.protocol).read_text()),
                validation_path=args.validation,
                base=args.base,
                notify=progress,
            )
        elif cmd == "pulses":
            from labflow.pulses import review

            out = review(args.study, base=args.base, notify=progress)
        elif cmd == "replicate":
            from labflow.replication import replicate

            out = replicate(
                args.parent,
                later=args.later,
                validation_path=args.validation,
                base=args.base,
                notify=progress,
            )
        elif cmd == "audit":
            from labflow.audit import audit
            from labflow.replication import verify_link

            options = dict(check_inputs=not args.artifacts_only, recompute=args.recompute)
            out = (
                verify_link(args.folder, args.parent, **options)
                if args.parent
                else audit(args.folder, **options)
            )
        elif cmd == "campaign":
            from labflow.campaign import Campaign, execute, preflight

            plan = Campaign.model_validate_json(Path(args.recipe).read_text())
            if args.execute and preflight(plan)["live"] and not sys.stdin.isatty():
                raise PermissionError("live acquisition requires an interactive terminal")
            out = (
                execute(plan, base=args.base, confirm=local_confirmation, notify=progress)
                if args.execute
                else preflight(plan)
            )
        elif cmd in ("instruments", "identify", "scope", "burst"):
            from labflow import tek

            from ..devices.client import tek_action

            if cmd == "instruments":
                out = tek.describe()
            elif cmd == "identify":
                out = tek_action(args.kind, "identify", "data", {}, None)
            else:
                if not sys.stdin.isatty():
                    raise PermissionError("现场确认需要交互式终端")
                if os.getenv("AUTODAQ_PERMISSION") != "supervised":
                    raise PermissionError("需要监督模式")
                out = tek_action(
                    "scope" if cmd == "scope" else "generator",
                    "capture" if cmd == "scope" else "burst",
                    args.base,
                    args.params,
                    local_confirmation,
                )
        elif cmd in ("gui", "wavedaq", "studio", "connections"):
            from ..gui import launch

            return launch(getattr(args, "path", None), cmd)
        elif cmd == "mcp":
            os.environ["LABFLOW_DESKTOP_OUTPUT"] = "mcp"
            from ..mcp import server

            if args.compact:
                from ..mcp.core import server
            elif args.portable:
                for name in (
                    "start_study",
                    "study_status",
                    "cancel_study",
                    "replicate_study",
                    "start_offline_campaign",
                ):
                    server.remove_tool(name)
            server.run(transport="stdio")
            return 0
        elif cmd == "waveform":
            from labflow.inputs import measure

            params = {
                k: v
                for k, v in vars(args).items()
                if k not in ("path", "cmd", "params") and v is not None
            }
            if args.params is not None:
                if params or not isinstance(args.params, dict):
                    raise ValueError("--params 需要单独传入 JSON 对象")
                params = args.params
            else:
                if not args.trace or args.pre is None:
                    raise ValueError("请指定 --trace 和 --pre，或传入完整 --params")
                if "sample_rate_msps" in params:
                    params["sample_rate_hz"] = params.pop("sample_rate_msps") * 1e6
                params["shaper"] = dict(
                    kind="crrc",
                    **{
                        k: params.pop(k) for k in ("shaping_us", "cr_us", "pz_us", "order") if k in params
                    },
                )
            out = measure(args.path, **params)
        elif cmd == "inspect":
            out = inspect(args.path)
        elif cmd == "verify":
            out = verify(args.path, args.recover_to, check_source=args.check_source)
        elif cmd == "import-root":
            out = import_root(args.path, args.base, args.limit, start=args.start)
        elif cmd == "import-series":
            from labflow.series import import_series

            out = import_series(**{k: v for k, v in vars(args).items() if k != "cmd"})
        elif cmd == "enumerate":
            from ..devices.client import ensure, rpc

            ensure()
            out = rpc("enumerate", indices=args.indices, timeout=60)
        elif cmd in ("probe", "acquire", "threshold", "redecode"):
            from ..devices.client import RemoteSession as Session

            s = Session()
            try:
                out = s.connect(args.usb)
                if cmd == "redecode":
                    out = s.send(
                        "redecode", path=str(Path(args.path).resolve()), root=str(s.root), timeout=None
                    )
                elif cmd != "probe":
                    serial = out["board"]["serial"]
                    print(asjson(out))
                    prompt = f"{cmd} {serial} " + (
                        str(args.seconds) if cmd == "acquire" else f"{args.group} {args.value}"
                    )
                    if (
                        not sys.stdin.isatty()
                        or input(f"核对设备空闲及配置，输入 {prompt} 确认 > ") != prompt
                    ):
                        raise PermissionError("cancelled")
                    s.supervised = True
                    if cmd == "threshold":
                        out = s.threshold(args.group, args.value, serial)
                    else:
                        s.start(
                            args.seconds,
                            serial,
                            target_events=args.target_events,
                            idle_timeout_s=args.idle_timeout_s,
                        )
                        try:
                            while s.worker.is_alive():
                                time.sleep(0.2)
                        except KeyboardInterrupt:
                            s.stop()
                        s.worker.join()
                        out = s.status()
                        if out["error"]:
                            raise RuntimeError(asjson(out))
            finally:
                s.supervised = False
        else:
            from ..analysis import analyze, batch, crosstalk
            from ..optimization import scan

            if not isinstance(args.params, dict):
                raise ValueError("expected JSON object")
            out = {"analyze": analyze, "batch": batch, "scan": scan, "crosstalk": crosstalk}[cmd](
                args.paths if cmd == "batch" else args.paths[0], **args.params
            )
        print(asjson(out))
        if cmd in ("study", "campaign", "replicate") and out.get("status", "completed") != "completed":
            return 2
        if cmd == "batch" and any("error" in r for r in out["results"]):
            return 1
        if cmd == "scan" and not out["valid"]:
            return 1
        return 0
    except Exception as exc:
        print(f"AutoDAQ: {exc}", file=sys.stderr)
        return 1
