import argparse
import json
import sys
from pathlib import Path

from labflow.devices import DeviceProfile, store
from labflow.instruments import REQUESTS
from labflow.topology import read_json
from labflow.workspace import Workspace

from ..storage import asjson
from . import api
from .client import ensure, rpc, status


def main(argv):
    parser = argparse.ArgumentParser(prog="labflow " + argv[0])
    sub = parser.add_subparsers(dest="verb", required=True)
    if argv[0] == "service":
        for name in ("start", "status", "stop", "run"):
            sub.add_parser(name)
    elif argv[0] == "devices":
        for name in ("list", "status", "discover", "models", "emergency-stop"):
            sub.add_parser(name)
        search = sub.add_parser("search")
        search.add_argument("query", nargs="?", default="")
        search.add_argument("--offset", type=int, default=0)
        search.add_argument("--limit", type=int, default=12)
        sub.add_parser("drivers")
        sub.add_parser("summary")
        release = sub.add_parser("release-output")
        release.add_argument("device")
        release.add_argument("output_id")
        for name in ("changes", "history", "wait"):
            query = sub.add_parser(name)
            query.add_argument("--cursor", default="")
            query.add_argument("--device", default="")
            query.add_argument("--limit", type=int, default=20)
            query.add_argument("--run-id", default="")
            if name == "wait":
                query.add_argument("--seconds", type=int, default=20)
                query.add_argument("--condition", type=json.loads)
        ta = sub.add_parser("trust-analysis")
        ta.add_argument("instrument")
        ta.add_argument("--sha256", required=True)
        trust = sub.add_parser("trust")
        trust.add_argument("instrument")
        trust.add_argument("--sha256", required=True)
        preview = sub.add_parser("preview-upload")
        preview.add_argument("instrument")
        preview.add_argument("--params", type=json.loads, required=True)
        plan = sub.add_parser("plan")
        plan.add_argument("address")
        plan.add_argument("--protocol", default="auto")
        sub.add_parser("root").add_argument("folder", type=Path)
        for name in ("validate", "import"):
            sub.add_parser(name).add_argument("file", type=Path)
    else:
        for name in ("connect", "disconnect", "describe", "commands", "state", "get", "set", "call"):
            p = sub.add_parser(name)
            p.add_argument("id")
            if name in ("get", "set", "call"):
                p.add_argument("operation")
            if name == "set":
                p.add_argument("value", type=int)
                p.add_argument("--group", type=int, required=True)
            if name == "call":
                p.add_argument("--params", type=json.loads, default={})
    a = parser.parse_args([x for x in argv[1:] if x != "--json"])
    try:
        v = a.verb
        if v == "emergency-stop":
            result = api.emergency_stop()
        elif v == "summary":
            from labflow.telemetry import summary

            result = summary()
        elif v == "release-output":
            result = api.release_output(a.device, a.output_id)
        elif v == "wait" and not a.run_id:
            from labflow.telemetry import wait

            result = wait(a.cursor, a.seconds, a.device, False, a.condition)
        elif v in ("changes", "history", "wait"):
            if getattr(a, "condition", None):
                raise ValueError("Live conditions cannot use archived run IDs")
            from labflow.telemetry import history

            result = history(a.cursor, a.device, a.limit, v == "wait", a.run_id, getattr(a, "seconds", 0))
        elif v == "start":
            result = ensure()
        elif v == "run":
            from .server import serve

            serve()
            return 0
        elif v == "stop":
            result = rpc("shutdown") if status()["running"] else {"running": False}
        elif v == "status":
            result = status()
        elif v in ("drivers", "trust", "trust-analysis"):
            from labflow.devices import catalog

            from . import plugins

            root, models, _profiles, _errors = catalog()
            if v in ("trust", "trust-analysis"):

                def approve(state):
                    return (
                        sys.stdin.isatty()
                        and input(
                            f"{state}\nUnsandboxed Python with device access. Type TRUST after review: "
                        )
                        == "TRUST"
                    )

                if v == "trust-analysis":
                    from labflow.analyzers import authorize

                    result = authorize(a.instrument, a.sha256, approve)
                else:
                    result = plugins.authorize(root, models[a.instrument], a.sha256, approve)
            else:
                result = {}
                for k, m in models.items():
                    if m.driver:
                        try:
                            result[k] = plugins.describe(root, m)
                        except Exception as exc:
                            result[k] = dict(error=str(exc))
        elif v == "preview-upload":
            result = api.preview_upload(a.instrument, a.params)
        elif v == "search":
            from labflow.topology import search_models
            from labflow.workspace import root

            if not root():
                raise ValueError("Select workspace")
            result = search_models(root() / "Instruments", a.query, a.offset, a.limit)
        elif v == "models":
            result = api.models()
        elif v == "list":
            result = api.inventory()
        elif v == "discover":
            from labflow.assisted import candidates

            result = candidates()
        elif v == "plan":
            from labflow.assisted import endpoint

            result = endpoint(a.address, a.protocol).model_dump()
        elif v == "root":
            from ..mcp.bridge import request

            try:
                request("monitor", ipc_timeout=1)
            except RuntimeError as exc:
                if not isinstance(exc.__cause__, (FileNotFoundError, ConnectionRefusedError)):
                    raise
            else:
                raise RuntimeError("桌面运行中，请在画布选择根目录")
            s = status()
            if s["links"] or s["caen"]["connected"] or s.get("busy"):
                raise RuntimeError("请先断开设备")
            w = Workspace()
            w.select(a.folder.expanduser())
            result = w.info()
        elif v in ("validate", "import"):
            p = DeviceProfile.model_validate(read_json(a.file))
            from labflow.devices import catalog

            p.validate_driver(catalog()[1][p.instrument].role)
            result = {"valid": True, "id": p.id}
            if v == "import":
                result["path"] = store(p)
        elif v in ("connect", "disconnect"):
            result = api.link(a.id, v == "connect")
        elif v == "describe":
            result = api.describe(a.id)
        elif v == "commands":
            result = api.describe(a.id)["actions"]
        elif v == "state":
            result = dict(id=a.id, link=api.describe(a.id)["link"])
        elif v == "set":
            if a.operation != "threshold":
                raise ValueError("仅支持 threshold；其他受控动作请用 call")
            result = api.call(a.id, "configure", dict(group=a.group, threshold=a.value))
        else:
            if v == "get" and a.operation in api.describe(a.id)["operations"]:
                raise ValueError("Use call for plugin operations")
            if v == "get" and a.operation in (
                *REQUESTS,
                "start",
                "stop",
                "burst",
                "configure",
                "capture",
            ):
                raise ValueError("get 仅允许读取")
            result = api.call(a.id, a.operation, getattr(a, "params", {}))
        print(asjson(result))
        return 0
    except Exception as exc:
        print(asjson(dict(error=str(exc))), file=sys.stderr)
        return 1
