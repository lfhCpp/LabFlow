"""Create the WSL source release from a checked tree. No archives or SDK binaries."""

import ast
import hashlib
import re
import tomllib
import zipfile
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
LAUNCHERS = (
    "LabFlow-CLI",
    "LabFlow-Codex",
    "LabFlow-Connections",
    "LabFlow-WSL",
    "WaveDAQ-WSL",
    "Analysis-Studio-WSL",
)
INCLUDE = {
    "configs": {".json", ".toml", ".lock"},
    "cpp": {".cpp", ".hpp"},
    "docs": {".md", ".png", ".json", ".example"},
    "python": {".py", ".json"},
    "scripts": {"", ".sh", ".ps1", ".py"},
    "tests": {".py"},
}


def files():
    for file in ("AGENTS.md", "CMakeLists.txt", "README.md", "pyproject.toml", "logs/check.log"):
        yield ROOT / file
    for folder, extensions in INCLUDE.items():
        for f in sorted((ROOT / folder).rglob("*")):
            if not f.is_file() or f.suffix not in extensions:
                continue
            if any(x.startswith(".") or x.endswith(".egg-info") for x in f.relative_to(ROOT).parts):
                continue
            if folder == "python" and f.suffix == ".json" and not f.name.endswith(".instrument.json"):
                raise ValueError("Unreviewed JSON file: " + str(f))
            yield f


def main():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    for pkg in ("labflow", "caen_autodaq"):
        tree = ast.parse((ROOT / "python" / pkg / "__init__.py").read_text())
        if not any(
            isinstance(n, ast.Assign)
            and getattr(n.targets[0], "id", None) == "__version__"
            and ast.literal_eval(n.value) == version
            for n in tree.body
        ):
            raise ValueError("Package version mismatch")
    log = ROOT / "logs/check.log"
    if not re.search(r"\b\d+ passed in [0-9.]+s", log.read_text()):
        raise ValueError("Full regression log required")
    paths = list(files())
    if any(f.is_symlink() or not f.resolve().is_relative_to(ROOT) for f in paths):
        raise ValueError("Unverified source paths")
    if any(
        f.stat().st_mtime_ns > log.stat().st_mtime_ns
        for f in paths
        if f.suffix in {".py", ".cpp", ".hpp"} and f != Path(__file__).resolve()
    ):
        raise ValueError("Source changed since check")
    out = ROOT.parent / "outputs"
    out.mkdir(exist_ok=True)
    target = out / f"LabFlow-{version}-WSL.zip"
    temp = out / (uuid4().hex + ".tmp")
    try:
        with zipfile.ZipFile(temp, "x", zipfile.ZIP_DEFLATED) as z:
            for name in LAUNCHERS:
                f = ROOT.parent / (name + ".cmd")
                z.write(f, f.name)
            for f in paths:
                z.write(f, f.relative_to(ROOT.parent))
        with zipfile.ZipFile(temp) as z:
            if z.testzip() or len(z.namelist()) != len(set(z.namelist())):
                raise ValueError("Invalid ZIP contents")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    with target.open("rb") as stream:
        print(target, hashlib.file_digest(stream, "sha256").hexdigest())


if __name__ == "__main__":
    main()
