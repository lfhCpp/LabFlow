"""Trusted local Python drivers. Never execute a script during discovery or validation."""

import hashlib
import json
from pathlib import Path
from types import ModuleType

from labflow.operation_guard import _folder
from labflow.topology import LIBRARY, SEEDS
from labflow.workspace import root as selected_root

from ..storage import now
from .controlled import reviewed


def installed(key):
    """Standalone entry points resolve the same workspace files as saved devices."""
    folder = selected_root()
    if folder is None:
        return SEEDS.parent, LIBRARY[key]
    from labflow.topology import definition_path, load_definition

    try:
        return folder, load_definition(definition_path(folder / "Instruments", key))
    except FileNotFoundError as exc:
        raise ValueError("Missing instrument definition: " + key) from exc


def resolve(key):
    folder, m = installed(key)
    return load_reviewed(folder, m)[0]


def discovery(interface):
    from labflow.topology import scan

    root = selected_root()
    models = scan(root / "Instruments")[0] if root else LIBRARY
    candidates = [m for m in models.values() if m.role == interface]
    if not candidates or len({m.driver for m in candidates}) != 1:
        raise ValueError("Select a saved device to identify this interface")
    return load_reviewed(root or SEEDS.parent, candidates[0])[0]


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
    path, data, sha = source(root, model)
    record = receipt(sha)
    approved = not record.is_symlink() and record.is_file() and record.read_text() == json.dumps(sha)
    reference = SEEDS.parent / "Drivers" / path.name
    released = (
        (model == LIBRARY.get(model.id) or (model.role == "scpi" and model.driver == "scpi"))
        and reference.is_file()
        and reference.read_bytes() == data
    )
    return dict(path=str(path), sha256=sha, trusted=approved or released)


def check(root, model, sha):
    state = describe(root, model)
    if not state["trusted"] or state["sha256"] != sha:
        raise PermissionError("Driver changed or not trusted. Review in Connections before reconnecting")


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
    check(root, m, sha)
    mod = ModuleType("labflow_local_" + sha)
    mod.__file__ = str(path)
    mod.INTERFACE = m.role
    exec(compile(data, str(path), "exec", dont_inherit=True), mod.__dict__)
    hooks = ["identity"]
    if not (m.role == "plugin" and m.monitor and m.monitor.source == "unsupported" and not m.operations):
        hooks.append("settings")
    if m.monitor and m.monitor.source == "telemetry":
        hooks.append("telemetry")
    if m.operations:
        hooks.append("execute")
        for op in m.operations.values():
            policy = op.policy
            if not policy:
                continue
            if policy.lifecycle == "adjust":
                hooks.append("adjustment_plan")
                if m.emergency_stop == "ramp_off":
                    hooks.append("scan_settings")
            if policy.lifecycle == "maintained":
                hooks.append("sustain")
            if policy.readback == "verify":
                hooks.append("verify")
            if policy.recovery in ("restore", "off"):
                hooks.append("cleanup")
            if policy.recovery == "off":
                hooks.append("verify_off")
    if m.role == "dt5740":
        hooks.extend(["attach", "backend", "command", "enumerate_usb"])
    if m.role == "scpi":
        hooks.append("query")
    if m.role in ("scope", "generator", "visa_scope", "visa_awg", "caen_dig2") and not callable(
        getattr(mod, "run_reviewed", None)
    ):
        hooks.append("execute")
    for name in hooks:
        if not callable(getattr(mod, name, None)):
            raise ValueError("Missing driver hook " + name)
    return mod, sha


class Session:
    def __init__(self, stack, p, m, root, shared=None):
        from .transports import transport

        self.root, self.model = root, m
        mod, self.sha = load_reviewed(root, m)
        self.module = mod
        if m.role == "dt5740":
            self.dev = shared.acquire(root, m, mod, self.sha)
            mod.attach(stack, self.dev, p)
        elif hasattr(mod, "connect"):
            self.dev = mod.connect(stack, p)
        else:
            self.dev = transport(stack, p, m.role)

    def check(self):
        check(self.root, self.model, self.sha)

    def identity(self, p):
        self.check()
        info = self.module.identity(self.dev, p)
        role = self.model.role
        if role == "n1081b":
            if info["declared_serial"] != p.serial:
                raise PermissionError("Unexpected instrument label")
        else:
            serial = info["serial"]
            if role in ("dt5740", "n14xx"):
                matches = int(serial) == int(p.serial)
            else:
                matches = serial == p.serial
            if (
                not matches
                or (p.model and info["model"] != p.model)
                or (p.firmware and info["firmware"] != p.firmware)
            ):
                raise PermissionError("Plugin identity mismatch")
        match = self.model.idn
        if match and (match.manufacturer, match.model) != (info["manufacturer"], info["model"]):
            raise PermissionError("SCPI model mismatch")
        if role == "plugin":
            info = dict(info, family="plugin-" + p.instrument, driver_sha256=self.sha)
        return info

    def observe(self, p, info, link):
        data = self.settings(p, info)
        if self.model.role == "dt5740":
            return dict(at=now(), board=info, configuration=data)
        result = dict(at=now(), identity=info, settings=data)
        if "verification" in link:
            result["verification"] = link["verification"]
        return result

    def settings(self, p, info):
        return self.module.settings(self.dev, p, info)

    def run(self, p, info, action, spec, base, confirm, cancel):
        if action not in self.model.operations and callable(getattr(self.module, "run_reviewed", None)):
            return self.module.run_reviewed(
                self.dev, p, info, action, spec, base, confirm, cancel, self.root
            )

        if hasattr(spec, "model_dump"):
            spec = spec.model_dump()
        original = info
        family = {"dt5740": "CAEN", "scope": "Tektronix", "generator": "Tektronix"}.get(
            self.model.role, info.get("family", "plugin-" + p.instrument)
        )
        info = dict(info, serial=str(p.serial), family=family)

        def snapshot():
            if self.identity(p) != original:
                raise PermissionError("Identity changed")
            hook = getattr(self.module, "action_snapshot", None)
            data = hook(self.dev, p, info, action, dict(spec)) if hook else self.settings(p, info)
            if not isinstance(data, dict) or not data:
                raise ValueError("Expected nonempty settings")
            return json.loads(json.dumps(data, allow_nan=False))

        def cleanup():
            if hasattr(self.module, "cleanup"):
                self.module.cleanup(self.dev, p, action)

        op = self.model.operations.get(action)
        policy = op.policy if op else None
        with reviewed(
            base,
            info,
            action,
            spec,
            snapshot,
            confirm,
            cancel,
            cleanup,
            policy=policy,
            module=self.module,
        ) as folder:
            if policy and policy.lifecycle == "maintained":
                try:
                    result = self.module.sustain(self.dev, p, action, dict(spec), folder, cancel)
                    if not cancel.is_set() or cancel.triggered:
                        raise RuntimeError("Unconfirmed maintained output termination")
                except Exception as exc:
                    if cancel.end is not None:
                        cancel.trip(str(exc)[:160])
                    raise
            else:
                result = self.module.execute(self.dev, p, action, dict(spec), folder, cancel)
            if not isinstance(result, dict) or len(json.dumps(result, allow_nan=False)) > 32768:
                raise ValueError("Return a small JSON object, store data on disk")
            return dict(
                directory=str(folder),
                result=result,
                verification=policy.readback if policy else "snapshot",
            )


class Acquisition:
    """Keep the live backend reachable for stop/close even after an on-disk change."""

    def __init__(self):
        self.device = None

    def status(self):
        return self.device.status() if self.device else dict(connected=False, active=False)

    @property
    def state(self):
        return self.status()

    @property
    def preview(self):
        return self.device.preview if self.device else []

    def stop(self):
        return self.device.stop() if self.device else self.status()

    def close(self):
        if self.device:
            self.device.close()
            self.device = None

    def acquire(self, folder, m, mod, sha):
        if self.device and self.state["connected"]:
            if self.sha != sha:
                raise PermissionError("Disconnect the active board first")
        else:
            self.device = mod.backend()
            self.module, self.model, self.folder, self.sha = mod, m, folder, sha
        return self.device

    def checked(self):
        if self.device and self.state["connected"]:
            check(self.folder, self.model, self.sha)
            if installed(self.model.id) != (Path(self.folder), self.model):
                raise PermissionError("Board definition changed")
            return self.device
        folder, m = installed("dt5740")
        if m.role != "dt5740":
            raise ValueError("Expected acquisition interface")
        mod, sha = load_reviewed(folder, m)
        return self.acquire(folder, m, mod, sha)

    def refresh(self):
        return self.checked().refresh()
