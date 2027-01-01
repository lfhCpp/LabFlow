"""Explicit local administration only. No commands, destinations or URLs from plugin files."""

import argparse
import fcntl
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename

from .dependencies import HOME, LOCK, PROVIDERS, fingerprint, native_files, report, resolve
from .topology import read_json

PIP = [sys.executable, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check"]
CACHE = HOME / "dependency-cache"
LIMIT = 128 * 1024**2


def command(args, cwd):
    r = subprocess.run(
        args,
        cwd=cwd,
        env={**os.environ, "PIP_CONFIG_FILE": os.devnull},
        capture_output=True,
        text=True,
        timeout=300,
    )
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout)[-1500:])


def checked(path, sha):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError(f"Expected local regular file: {path.name}")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
            raise ValueError(f"SHA-256 mismatch: {path.name}")


def fetch(pkg, dest, source, online):
    spec = LOCK["wheels"][pkg]
    name = spec["file"]
    _, version, _, tags = parse_wheel_filename(name)
    if not tags.intersection(sys_tags()):
        raise ValueError("No approved wheel on this platform: " + name)
    out = dest / name
    if source and (source / name).exists():
        checked(source / name, spec["sha256"])
        shutil.copyfile(source / name, out)
    elif online and (CACHE / name).is_file():
        checked(CACHE / name, spec["sha256"])
        shutil.copyfile(CACHE / name, out)
    elif online:
        command(
            [
                *PIP,
                "download",
                "--only-binary=:all:",
                "--no-deps",
                "--index-url",
                "https://pypi.org/simple",
                f"{pkg}=={version}",
            ],
            dest,
        )
    else:
        raise ValueError("Required local wheel: " + name)
    checked(out, spec["sha256"])
    if online and spec["export"] and not (CACHE / name).exists():
        CACHE.mkdir(exist_ok=True, parents=True)
        with (CACHE / name).open("xb") as f:
            f.write(out.read_bytes())
    return out


def bundle(target, req):
    wheels = {k: LOCK["wheels"][k] for k in req.python if LOCK["wheels"].get(k, {}).get("export")}
    return dict(
        format="labflow.dependencies.v1",
        target=target,
        declaration=fingerprint(req),
        platform=[platform.system(), platform.machine(), sys.implementation.cache_tag],
        wheels=wheels,
        separate=sorted(set(req.python) - set(wheels)),
        sdk=req.sdk,
        commands=req.commands,
        libraries=req.libraries,
    )


def export(target, req, path, source):
    manifest = bundle(target, req)
    if path.exists() or path.is_symlink():
        raise FileExistsError("Choose a new folder")
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp)
        for pkg in manifest["wheels"]:
            fetch(pkg, stage, source, source is None)
        if {f.name for f in stage.iterdir()} != {w["file"] for w in manifest["wheels"].values()}:
            raise ValueError("Unexpected content in export")
        (stage / "labflow-deps.json").write_text(json.dumps(manifest, indent=2))
        stage.rename(path)
    return manifest


def stage_sdk(source, stage, sdk):
    # Only known filenames AND locally reviewed hashes. Never extract a tar path.
    files = native_files(sdk)
    by_hash = {sha: name for name, sha in files.items()}
    found = {}

    def accept(data):
        key = by_hash.get(hashlib.sha256(data).hexdigest())
        if key:
            dst = stage / Path(key).name
            dst.write_bytes(data)
            found[key] = dst

    archives = []
    for index, file in enumerate(source.rglob("*")):
        if index > 20000 or len(archives) > 32:
            raise ValueError("Choose a dedicated SDK folder")
        if file.is_symlink() or not file.is_file() or file.stat().st_size > LIMIT:
            continue
        if file.name.endswith((".tgz", ".tar.gz")):
            archives.append(file)
        elif file.name.endswith(".h") or ".so" in file.name:
            accept(file.read_bytes())
    for file in archives:
        if len(found) == len(files):
            break
        with tarfile.open(file, "r|gz") as tar:
            size = 0
            for index, m in enumerate(tar):
                size += m.size
                if index > 10000 or size > LIMIT or m.size < 0:
                    raise ValueError("SDK archive exceeds limits")
                if m.isfile() and (m.name.endswith(".h") or ".so" in m.name):
                    accept(tar.extractfile(m).read())
    missing = set(files) - set(found)
    if missing:
        raise ValueError("Missing or unrecognized SDK contents: " + ", ".join(sorted(missing)))
    for alias, key in PROVIDERS[sdk]["aliases"].items():
        found[alias] = found[key]
    return found


def publish(files):
    pending = {}
    for key, src in files.items():
        dst = HOME / key
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.parent.resolve().is_relative_to(HOME):
            raise ValueError("Unsafe SDK destination")
        if dst.is_symlink() or dst.exists():
            if not dst.is_file() or dst.read_bytes() != src.read_bytes():
                raise FileExistsError("Existing SDK differs: " + str(dst))
        else:
            pending[dst] = src
    for dst, src in pending.items():
        with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as tmp:
            tmp.write(src.read_bytes())
        try:
            os.link(tmp.name, dst)
        finally:
            Path(tmp.name).unlink()


def idle():
    from caen_autodaq.devices.client import status

    state = status()
    if (
        state.get("links")
        or state.get("unconfirmed")
        or state.get("guard_error")
        or any(state["caen"].get(k) for k in ("active", "connected", "needs_reconnect"))
    ):
        raise RuntimeError("Resolve outstanding operations and disconnect devices first")


def run(op, target, *, source=None, path=None, apply=False):
    if op == "check":
        return report(target)
    if not apply:
        raise PermissionError("Explicit confirmation required (--apply)")
    _, req = resolve(target)
    if source is not None:
        source = Path(source).resolve(strict=True)
        if not source.is_dir():
            raise ValueError("Select a folder")
    HOME.mkdir(exist_ok=True, parents=True)
    with (HOME / "dependency.lock").open("a") as lock, tempfile.TemporaryDirectory() as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if op == "export":
            if not path:
                raise ValueError("Specify a new destination with --output")
            return export(target, req, Path(path).absolute(), source)
        if op not in ("install", "import", "restore") or (op != "install" and not source):
            raise ValueError("Specify local folder with --source")
        if op == "restore":
            manifest = bundle(target, req)
            if read_json(source / "labflow-deps.json") != manifest:
                raise ValueError("Wrong target, platform, declaration or lock file")
            for spec in manifest["wheels"].values():
                checked(source / spec["file"], spec["sha256"])
        idle()
        initial = report(target)
        if initial["declaration"] != fingerprint(req):
            raise ValueError("Declaration changed")
        files = {}
        if op == "import" and req.sdk and any(r["action"] == "import" for r in initial["checks"]):
            files = stage_sdk(source, Path(tmp), req.sdk)
        wheels = []
        for r in initial["checks"]:
            if r["action"] != "install":
                continue
            pkg = r["name"]
            if op == "restore" and not LOCK["wheels"][pkg]["export"]:
                continue
            if op == "import" and not (source / LOCK["wheels"][pkg]["file"]).exists():
                continue
            wheels.append(fetch(pkg, Path(tmp), source, op == "install"))
        idle()
        if wheels:
            if Path(sys.prefix).resolve() != (HOME / "venv").resolve() or sys.prefix == sys.base_prefix:
                raise PermissionError("Install only inside LabFlow venv")
            command([*PIP, "install", "--no-index", "--no-deps", *map(str, wheels)], tmp)
        if files:
            publish(files)
        state = report(target)
        missing = [r["action"] for r in state["checks"] if not r["ok"]]
        if missing == ["build"] and PROVIDERS[req.sdk]["build"]:
            project = Path(__file__).resolve().parents[2]
            idle()
            command(["bash", str(project / "scripts/build.sh")], project)
            state = report(target)
        return dict(state, installed_wheels=[p.name for p in wheels], imported=list(files))


def main(argv):
    p = argparse.ArgumentParser(prog="LabFlow deps")
    p.add_argument("operation", choices=["check", "install", "import", "export", "restore"])
    p.add_argument("target", help="instrument ID, driver:ID or analysis:ID")
    p.add_argument("--source", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--apply", action="store_true")
    a = p.parse_args(argv)
    try:
        result = run(a.operation, a.target, source=a.source, path=a.output, apply=a.apply)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ready", True) else 2
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
