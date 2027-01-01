"""Read-only, scoped dependency inventory. Never import a plugin to inspect its sidecar."""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import sysconfig
from importlib import metadata
from pathlib import Path
from typing import Literal

from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .topology import definition_path, load_definition, read_json
from .workspace import root

BASE = Path(__file__).resolve().parent
LOCK = read_json(BASE / "dependency-lock.json")
HOME = Path(os.getenv("AUTODAQ_HOME", Path.home() / ".local/share/caen-autodaq")).resolve()
PROVIDERS = LOCK["providers"]


class Requirements(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[1]
    python: dict[str, str] = Field(default_factory=dict, max_length=32)
    libraries: list[str] = Field(default_factory=list, max_length=24)
    commands: list[str] = Field(default_factory=list, max_length=16)
    sdk: str | None = None

    @model_validator(mode="after")
    def validate_names(self):
        for name in [*self.python, *self.commands, *self.libraries]:
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9+_.-]{0,79}", name):
                raise ValueError("Expected a package, command or shared library name")
        for name, v in self.python.items():
            if canonicalize_name(name) != name or not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,6}){0,3}", v):
                raise ValueError("Use canonical Python package names and numeric minimum versions")
        return self


def resolve(target):
    category, separator, name = target.partition(":")
    if not separator:
        category, name = "instrument", target
    if category not in ("analysis", "driver", "instrument") or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,64}", name
    ):
        raise ValueError("Expected MODEL, driver:ID or analysis:ID")
    workspace = root() or BASE
    if category == "instrument":
        path = definition_path(workspace / "Instruments", name)
        if not path.exists():
            path = definition_path(BASE / "Instruments", name)
        name = load_definition(path).driver
        if not name or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
            raise ValueError("No driver declared")
    folder = "AnalysisPlugins" if category == "analysis" else "Drivers"
    sidecar = workspace / folder / (name + ".deps.json")
    if not sidecar.exists():
        sidecar = BASE / folder / sidecar.name
    if not sidecar.is_file() or sidecar.is_symlink() or sidecar.stat().st_size > 16384:
        raise ValueError(f"No valid declaration: {folder}/{name}.deps.json")
    req = Requirements.model_validate(read_json(sidecar))
    if req.sdk is not None:
        provider = PROVIDERS.get(req.sdk)
        if not provider or folder != "Drivers" or name != provider["driver"]:
            raise ValueError("Reserved native build profile")
    if folder == "Drivers" and any(name == profile["driver"] for profile in PROVIDERS.values()):
        if req != Requirements.model_validate(read_json(BASE / folder / sidecar.name)):
            raise ValueError("Native dependency profile differs from the reviewed declaration")
    return name, req


def native_files(sdk):
    return PROVIDERS[sdk]["files"] if sdk else {}


def fingerprint(req):
    return hashlib.sha256(req.model_dump_json().encode()).hexdigest()


def library_names():
    files = set()
    for directory in [
        HOME / "lib",
        *(Path(s) for s in os.environ.get("LD_LIBRARY_PATH", "").split(":") if s),
    ]:
        if directory.is_dir():
            files.update(f.name for f in directory.glob("*.so*") if f.is_file())
    if Path("/sbin/ldconfig").exists():
        out = subprocess.run(["/sbin/ldconfig", "-p"], capture_output=True, text=True, timeout=4)
        files.update(line.split()[0] for line in out.stdout.splitlines() if "=>" in line)
    return files


def report(target):
    name, req = resolve(target)
    rows = []

    def add(kind, item, ok, detail="", method="manual"):
        rows.append(
            dict(kind=kind, name=item, ok=bool(ok), detail=detail, action="ready" if ok else method)
        )

    for pkg, minimum in req.python.items():
        try:
            version = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            version = None
        wheel = LOCK["wheels"].get(pkg)
        auto = False
        upper = wheel.get("before") if wheel else None
        if wheel:
            _, pinned, _, tags = parse_wheel_filename(wheel["file"])
            auto = pinned >= Version(minimum) and bool(tags.intersection(sys_tags()))
        valid = version and Version(version) >= Version(minimum)
        if upper and version and Version(version) >= Version(upper):
            valid = auto = False
        add(
            "python",
            pkg,
            valid,
            f"{version or '-'} / >={minimum}" + (f", <{upper}" if upper else ""),
            "install" if auto else "manual",
        )
    for cmd in req.commands:
        add("command", cmd, shutil.which(cmd))
    libs = library_names() if req.libraries or req.sdk else set()
    for lib in req.libraries:
        add("system", lib, lib in libs)
    for relative in native_files(req.sdk):
        fn = Path(relative).name
        if fn.endswith(".h"):
            exists = any(
                (d / fn).is_file()
                for d in [
                    Path("/usr/include"),
                    Path("/usr/local/include"),
                    *(HOME / "sdk").glob("*/include"),
                ]
            )
        else:
            exists = fn in libs
        add("sdk", fn, exists, method="import")
    provider = PROVIDERS.get(req.sdk, {})
    if provider.get("build"):
        add("system", "Python.h", (Path(sysconfig.get_path("include")) / "Python.h").is_file())
    if req.sdk:
        code = {
            "dt5740": "import _caen_hw;print(_caen_hw.versions())",
            "dig2": "import ctypes;from caen_felib import lib;ctypes.CDLL('libCAEN_Dig2.so');print(lib.version)",
        }[req.sdk]
        # Isolate the loader and exclude cwd, user site and arbitrary PYTHONPATH.
        paths = [str(HOME / k) for k in ("build-labflow", "build")]
        p = subprocess.run(
            [sys.executable, "-I", "-c", f"import sys;sys.path[:0]={paths!r};" + code],
            capture_output=True,
            text=True,
            timeout=10,
        )
        add(
            "runtime",
            req.sdk,
            p.returncode == 0,
            (p.stdout if not p.returncode else p.stderr).strip()[-250:],
            "build" if provider["build"] else "manual",
        )
    return dict(
        target=target,
        plugin=name,
        ready=all(r["ok"] for r in rows),
        checks=rows,
        official=provider.get("official", []),
        declaration=fingerprint(req),
    )
