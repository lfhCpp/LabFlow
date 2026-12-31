"""Local waveform plugins. Discover literal contracts without importing user code."""

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import Field

from .inputs import read_trace
from .topology import Key, Name, Operation, Record
from .workspace import now, root, save


class Source(Record):
    path: str = Field(min_length=1, max_length=4096)
    trace: str = Field(min_length=1, max_length=512)
    row: int = Field(default=0, ge=0)
    channel: int | None = Field(default=None, ge=0)
    time_column: str = "seconds"
    sample_rate_hz: float | None = Field(default=None, gt=0)
    dt_s: float | None = Field(default=None, gt=0)
    unit: Name | None = None


class Definition(Record):
    version: Literal[1]
    id: Key
    input: Literal["labflow.waveform.v1"]
    requires_clock: bool
    operation: Operation
    outputs: list[Name] = Field(min_length=1, max_length=64)


LIB = Path(__file__).with_name("AnalysisPlugins")


def seed(folder, known):
    target = folder / "AnalysisPlugins"
    if target.is_symlink():
        raise ValueError("Invalid analysis library")
    target.mkdir(exist_ok=True)
    seeded = set(known)
    for f in LIB.glob("*.py"):
        dst = target / f.name
        if f.name not in seeded and not dst.exists() and not dst.is_symlink():
            with dst.open("xb") as out:
                out.write(f.read_bytes())
        seeded.add(f.name)
    return sorted(seeded)


def library():
    folder = root()
    return folder / "AnalysisPlugins" if folder else LIB


def describe(name):
    from caen_autodaq.devices.plugins import receipt

    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        raise ValueError("Invalid analyzer id")
    path = library() / (name + ".py")
    if (
        path.is_symlink()
        or path.parent.is_symlink()
        or not path.is_file()
        or path.stat().st_size > 128000
    ):
        raise ValueError("Expected regular AnalysisPlugins/<id>.py")
    code = path.read_bytes()
    tree = ast.parse(code)
    (spec,) = [
        ast.literal_eval(s.value)
        for s in tree.body
        if isinstance(s, ast.Assign)
        and len(s.targets) == 1
        and isinstance(s.targets[0], ast.Name)
        and s.targets[0].id == "SPEC"
    ]
    model = Definition.model_validate(spec)
    if not any(isinstance(s, ast.FunctionDef) and s.name == "analyze" for s in tree.body):
        raise ValueError("Expected analyze(samples, metadata, parameters)")
    if model.id != name or model.operation.policy or len(set(model.outputs)) != len(model.outputs):
        raise ValueError("Invalid analysis contract")
    compile(tree, str(path), "exec")
    key = hashlib.sha256(b"analysis-v1\0" + str(path.resolve()).encode() + b"\0" + code).hexdigest()
    ref = LIB / path.name
    trusted = ref.is_file() and ref.read_bytes() == code
    if not trusted:
        file = receipt(key)
        trusted = file.is_file() and not file.is_symlink() and file.read_text() == json.dumps(key)
    return dict(path=str(path), sha256=key, trusted=trusted, spec=model.model_dump()), model, code


def inventory():
    plugins = {}
    for f in sorted(library().glob("*.py")):
        try:
            plugins[f.stem] = describe(f.stem)[0]
        except Exception as exc:
            plugins[f.stem] = dict(error=str(exc)[:180])
    return dict(plugins=plugins, source=Source.model_json_schema())


def authorize(name, expected, approve):
    from caen_autodaq.devices.plugins import receipt

    state = describe(name)[0]
    if expected != state["sha256"] or not approve(state):
        raise PermissionError("Local approval required")
    if not state["trusted"]:
        with receipt(expected).open("x") as f:
            json.dump(expected, f)
    return describe(name)[0]


def load(source):
    request = Source.model_validate(source)
    if not Path(request.path).is_absolute():
        raise ValueError("Use an absolute waveform path")
    path = Path(request.path)
    if not path.is_file():
        raise ValueError("Need a regular waveform file")
    before = path.stat()
    samples, meta = read_trace(**request.model_dump())
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ):
        raise ValueError("Waveform file changed during read")
    if samples.ndim != 1 or samples.dtype.kind not in "uif" or not np.isfinite(samples).all():
        raise ValueError("Invalid trace")
    samples.flags.writeable = False
    return samples, dict(meta, schema="labflow.waveform.v1")


def trace_window(source: dict, offset: int = 0, count: int = 1024):
    if type(offset) is not int or type(count) is not int or not 1 <= count <= 8192 or offset < 0:
        raise ValueError("Invalid window")
    x, meta = load(source)
    if offset >= len(x):
        raise ValueError("Window past end")
    end = min(offset + count, len(x))
    return dict(
        **meta,
        offset=offset,
        total_points=len(x),
        values=x[offset:end].tolist(),
        next_offset=end if end < len(x) else None,
    )


def run(name: str, source: dict, parameters: dict):
    import copy

    from caen_autodaq.storage import unique

    state, model, code = describe(name)
    if not state["trusted"]:
        raise PermissionError("Review and trust the analysis plugin locally")
    model.operation.check(parameters)
    x, meta = load(source)
    if model.requires_clock and not meta["dt_s"]:
        raise ValueError("Verified sample interval required")
    ns = {"__name__": "labflow_analysis_" + name, "__file__": state["path"]}
    exec(compile(code, state["path"], "exec", dont_inherit=True), ns)
    result = ns["analyze"](x, copy.deepcopy(meta), copy.deepcopy(parameters))
    if (
        not isinstance(result, dict)
        or set(result) != set(model.outputs)
        or len(json.dumps(result, allow_nan=False).encode()) > 65536
    ):
        raise ValueError("Expected declared finite JSON results up to 64 KiB")
    folder = unique("results", "analysis_" + name)
    record = dict(
        schema="labflow.analysis.v1",
        at=now(),
        plugin=name,
        sha256=state["sha256"],
        source=meta,
        parameters=parameters,
        result=result,
    )
    save(folder / "result.json", record)
    return dict(record, file=str(folder / "result.json"))
