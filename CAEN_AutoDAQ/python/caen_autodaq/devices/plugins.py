"""Trusted local Python drivers. Never execute a script during discovery or validation."""

import hashlib
import json
from importlib import import_module
from pathlib import Path
from types import ModuleType

from labflow.operation_guard import _folder

from .controlled import reviewed


def bundled(adapter):
    return import_module(
        "labflow.Drivers."
        + {
            "scope": "visa_bench",
            "generator": "visa_bench",
            "visa_scope": "visa_bench",
            "visa_awg": "visa_bench",
            "caen_dig2": "caen_dig2",
        }[adapter]
    )


def source(root, model):
    if model.adapter != "plugin" or not model.driver:
        raise ValueError("Expected a plugin definition")
    path = Path(root).resolve() / "Drivers" / (model.driver + ".py")
    if (
        path.parent.is_symlink()
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > 256000
    ):
        raise ValueError(f"Expected regular Python driver <=256 KB at {path}")
    data = path.read_bytes()
    compile(data, str(path), "exec", dont_inherit=True)
    prefix = json.dumps([str(path), model.model_dump()], sort_keys=True).encode()
    sha = hashlib.sha256(prefix + b"\0" + data).hexdigest()
    return path, data, sha


def receipt(sha):
    return _folder() / ("Trusted-" + sha + ".json")


def describe(root, model):
    path, _, sha = source(root, model)
    record = receipt(sha)
    return dict(
        path=str(path),
        sha256=sha,
        trusted=not record.is_symlink() and record.is_file() and record.read_text() == json.dumps(sha),
    )


def authorize(root, model, expected, approve):
    state = describe(root, model)
    sha = state["sha256"]
    if expected != sha or not approve(state):
        raise PermissionError("Review the current driver and definition first")
    if not state["trusted"]:
        with receipt(sha).open("x") as f:
            json.dump(sha, f)
    return describe(root, model)


def load_reviewed(root, m):
    path, data, sha = source(root, m)
    if describe(root, m) != dict(path=str(path), sha256=sha, trusted=True):
        raise PermissionError("Review driver locally with ./LabFlow devices drivers")
    mod = ModuleType("labflow_local_" + sha)
    mod.__file__ = str(path)
    exec(compile(data, str(path), "exec", dont_inherit=True), mod.__dict__)
    for name in ["identity", "settings"] + (["execute"] if m.operations else []):
        if not callable(getattr(mod, name, None)):
            raise ValueError("Missing driver hook " + name)
    return mod, sha


class Session:
    def __init__(self, stack, p, m, root):
        from .transports import transport

        self.root, self.model = root, m
        if m.adapter == "plugin":
            mod, self.sha = load_reviewed(root, m)
        else:
            mod = bundled(m.adapter)
        self.module = mod
        self.dev = mod.connect(stack, p) if hasattr(mod, "connect") else transport(stack, p, m.adapter)

    def identity(self, p):
        custom = self.model.adapter == "plugin"
        if custom:
            state = describe(self.root, self.model)
            if state["sha256"] != self.sha or not state["trusted"]:
                raise PermissionError("Driver changed, disconnect and review")
        info = self.module.identity(self.dev, p)
        if custom:
            if (info["model"], info["serial"]) != (p.model, p.serial) or (
                p.firmware and info["firmware"] != p.firmware
            ):
                raise PermissionError("Plugin identity mismatch")
            info = dict(info, family="plugin-" + p.instrument, driver_sha256=self.sha)
        return info

    def settings(self, p, info):
        return self.module.settings(self.dev, p, info)

    def run(self, p, info, action, spec, base, confirm, cancel):
        if self.model.adapter != "plugin":
            return self.module.run_reviewed(
                self.dev, p, info, action, spec, base, confirm, cancel, self.root
            )

        def snapshot():
            if self.identity(p) != info:
                raise PermissionError("Identity changed")
            data = self.settings(p, info)
            if not isinstance(data, dict) or not data:
                raise ValueError("Expected nonempty settings")
            return json.loads(json.dumps(data, allow_nan=False))

        def cleanup():
            if hasattr(self.module, "cleanup"):
                self.module.cleanup(self.dev, p, action)

        with reviewed(base, info, action, spec, snapshot, confirm, cancel, cleanup) as folder:
            result = self.module.execute(self.dev, p, action, dict(spec), folder, cancel)
            if not isinstance(result, dict) or len(json.dumps(result, allow_nan=False)) > 32768:
                raise ValueError("Return a small JSON object, store data on disk")
            return dict(directory=str(folder), result=result)
