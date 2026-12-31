import argparse
import json
import sys
from pathlib import Path

from labflow.devices import DeviceProfile, store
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
        for name in ("list", "status", "discover", "models"):
            sub.add_parser(name)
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
        if v == "start":
            result = ensure()
        elif v == "run":
            from .server import serve

            serve()
            return 0
        elif v == "stop":
            result = rpc("shutdown") if status()["running"] else {"running": False}
        elif v == "status":
            result = status()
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

            p.validate_driver(catalog()[1][p.instrument].adapter)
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
            if v == "get" and a.operation in ("start", "stop", "burst", "configure", "capture"):
                raise ValueError("get 仅允许读取")
            result = api.call(a.id, a.operation, getattr(a, "params", {}))
        print(asjson(result))
        return 0
    except Exception as exc:
        print(asjson(dict(error=str(exc))), file=sys.stderr)
        return 1
