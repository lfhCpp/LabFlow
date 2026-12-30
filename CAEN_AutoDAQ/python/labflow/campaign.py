"""Explicitly supervised acquisition and paired offline studies on Linux.

Recipes are data only. They cannot supply commands, approval callbacks or arbitrary
destinations. A session never drives a new instrument until the operator opts in.
"""

import json
import math
import os
import threading
import time
from concurrent.futures import CancelledError
from pathlib import Path
from typing import Annotated, Literal

from caen_autodaq.storage import asjson, import_root, inspect, now, unique
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .inputs import digest
from .protocol import Protocol
from .study import run_study, write_json
from .waveform import recorded_period


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class File(Step):
    kind: Literal["archive", "root"]
    path: str = Field(min_length=1)
    start: int = Field(default=0, ge=0)
    limit: int | None = Field(default=None, gt=0)


class Series(File):
    kind: Literal["series"]
    dataset: str = Field(min_length=1)
    channel: int = Field(ge=0)
    unit: str = Field(min_length=1, max_length=32)
    dt_s: float | None = Field(default=None, gt=0)
    sample_rate_hz: float | None = Field(default=None, gt=0)


class Scope(Step):
    kind: Literal["scope"]
    channel: int = Field(default=1, ge=1, le=4)
    points: int = Field(ge=32, le=1000000)
    shots: int = Field(ge=1, le=100000)
    timeout_s: float = Field(gt=0, le=300, default=10.0)


class Burst(Step):
    channel: int = Field(default=1, ge=1, le=2)
    shape: Literal["SIN", "SQU", "RAMP"]
    hz: float = Field(ge=1, le=1e6)
    vpp: float = Field(ge=0.02, le=1.0)
    seconds: float = Field(ge=0.05, le=10)

    @model_validator(mode="after")
    def cycles(self):
        n = self.hz * self.seconds
        if not (1 <= round(n) <= 1_000_000 and math.isclose(n, round(n), abs_tol=1e-8, rel_tol=0)):
            raise ValueError("burst must span 1..1000000 integer cycles")
        return self


class Digitizer(Step):
    kind: Literal["digitizer"]
    usb: int = Field(default=0, ge=0, le=255)
    serial: int = Field(ge=0)
    seconds: int = Field(ge=1, le=86400)
    idle_timeout_s: float | None = Field(default=None, gt=0)
    raw_target: int | None = Field(default=None, gt=0)
    stimulus: Burst | None = None


Source = Annotated[File | Series | Scope | Digitizer, Field(discriminator="kind")]


class Campaign(Step):
    protocol: Protocol
    training: Source
    validation: Source | None = None

    @model_validator(mode="after")
    def check(self):
        p = self.protocol
        for step, minimum in [(self.training, p.train_rows), (self.validation, p.target)]:
            if step is None:
                continue
            if isinstance(step, File):
                if isinstance(step, Series):
                    recorded_period(step.model_dump(), p.dt_s)
                    if (
                        p.trace != "waveform"
                        or step.channel != p.channel
                        or p.unit not in ("input units", step.unit)
                        or p.flags_zero
                        or p.board is not None
                        or p.probe is not None
                    ):
                        raise ValueError("matrix settings conflict with protocol")
                if step.kind == "archive" and (step.start or step.limit is not None):
                    raise ValueError("start/limit require ROOT or matrix import")
                if step.kind == "root" and p.trace != "samples":
                    raise ValueError("ROOT traces are samples")
                if self.validation is None:
                    minimum += p.gap_rows + p.target
                if step.limit is not None and step.limit < minimum:
                    raise ValueError("requested input shorter than protocol")
            else:
                if self.validation is None or type(self.training) is not type(self.validation):
                    raise ValueError("live studies require both phases on the same instrument")
                if p.flags_zero or p.board is not None:
                    raise ValueError("no CoMPASS flags/board filter on live sources")
                if isinstance(step, Scope):
                    if (
                        step.channel != p.channel
                        or step.shots < minimum
                        or p.probe is not None
                        or p.unit not in ("input units", "code" if p.trace == "scope_codes" else "V")
                        or p.trace not in ("volts", "scope_codes")
                        or p.pre >= step.points - 2
                    ):
                        raise ValueError("scope record settings conflict with protocol")
                else:
                    if p.uses_microseconds and p.dt_s is None:
                        raise ValueError("CAEN μs 成形请在协议中明确实际采样率 sample_rate_hz 或 dt_s")
                    if p.trace not in ("raw_adc", "trace1", "trace2") or p.channel > 31:
                        raise ValueError("select an available physical channel and trace")
                    if step.idle_timeout_s is not None and step.idle_timeout_s > step.seconds:
                        raise ValueError("timeout exceeds duration")
                    if step.stimulus and step.stimulus.seconds >= (step.idle_timeout_s or step.seconds):
                        raise ValueError("burst must fit within acquisition")
        if isinstance(self.training, (Scope, Digitizer)):
            if p.gap_rows:
                raise ValueError("gap_rows is for same-origin historical validation only")
            a, b = [
                x.model_dump(exclude={"shots", "seconds", "timeout_s", "idle_timeout_s", "raw_target"})
                for x in (self.training, self.validation)
            ]
            if a != b:
                raise ValueError("instrument and stimulus must be unchanged between phases")
        return self


def preflight(plan):
    return dict(
        live=not isinstance(plan.training, File),
        requires_confirmation=not isinstance(plan.training, File),
        training=plan.training.kind,
        validation=plan.validation.kind if plan.validation else "later rows",
        target=plan.protocol.target,
        training_rows=plan.protocol.train_rows,
        methods=plan.protocol.method_labels,
        stimulus=bool(getattr(plan.training, "stimulus", None)),
    )


def execute(plan, *, base="results", confirm=None, cancel=None, notify=None):
    """Run one immutable protocol. The operator chooses each live run separately."""
    plan = Campaign.model_validate(plan)
    summary = preflight(plan)
    if summary["live"] and (not callable(confirm) or os.getenv("AUTODAQ_PERMISSION") != "supervised"):
        raise PermissionError("local supervised terminal and explicit approval required")
    if summary["stimulus"]:
        from .tek import _burst_plan, _config

        _config("generator", True)
        _burst_plan(**plan.training.stimulus.model_dump(), offset_v=0.0)
    cancel = cancel or threading.Event()
    folder = unique(base, "campaign")
    recipe = folder / "campaign.json"
    write_json(recipe, plan.model_dump())
    recipe_hash = digest(recipe)
    inputs = {}

    def log(stage, **kw):
        entry = dict(stage=stage, utc=now(), **kw)
        with (folder / "journal.jsonl").open("a") as f:
            f.write(asjson(entry) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if notify:
            notify(dict(stage=stage, message=kw.get("message", stage), done=0, total=0))

    def check():
        if cancel.is_set():
            raise CancelledError("cancelled")
        if digest(recipe) != recipe_hash:
            raise ValueError("campaign file changed")

    def approve(intent):
        check()
        result = confirm(intent) is True
        log("operator", approved=result, intent=intent)
        check()
        return result

    def digitizer(spec, phase):
        from caen_autodaq.devices.client import RemoteSession as Session
        from caen_autodaq.devices.client import tek_action

        session = Session(root=folder, supervised=True)
        burst = None
        try:
            state = session.connect(spec.usb)
            if state["board"]["serial"] != spec.serial:
                raise ValueError("wrong board serial")
            p = plan.protocol
            fw = state["board"]["firmware"]
            cfg = state["configuration"]
            if fw == "non-DPP" and (p.trace != "raw_adc" or p.probe is not None):
                raise ValueError("standard waveforms require raw_adc without probe filter")
            if fw == "DPP-QDC" and (p.trace == "raw_adc" or cfg.get("dpp_mode") != 2):
                raise ValueError("waveform studies require Mixed QDC and a trace field")
            if fw == "non-DPP" and (
                not cfg.get("group_mask", 0) & (1 << (p.channel // 8))
                or cfg.get("record_length", 0) <= p.pre + 2
            ):
                raise ValueError("confirm enabled group and record length")
            if phase == "validation":
                old = inspect(inputs["training"]["path"])["metadata"]
                if old["board_info"] != state["board"] or old["acquisition_config"] != cfg:
                    raise ValueError("board or acquisition configuration changed before validation")
            if not approve(
                dict(
                    action="start_acquisition",
                    phase=phase,
                    readback=state,
                    requested=spec.model_dump(),
                    note="不会清空板上缓存。核对触发和采集配置，只有原始计数用于停机。",
                )
            ):
                raise PermissionError("declined")
            check()
            session.start(
                spec.seconds,
                spec.serial,
                target_events=spec.raw_target,
                idle_timeout_s=spec.idle_timeout_s,
            )
            announced = False
            while session.worker.is_alive():
                if cancel.is_set():
                    session.stop()
                    raise CancelledError()
                status = session.status()
                if status["stage"] == "running" and not announced:
                    announced = True
                    log("acquiring", phase=phase, message="开始采集", path=status["path"])
                    if spec.stimulus:
                        started = time.monotonic()

                        def armed(started=started):
                            d = session.status()
                            upper = max(time.monotonic() - started, d.get("seconds", 0))
                            timeout = (
                                spec.seconds
                                if spec.idle_timeout_s is None
                                else min(spec.seconds, spec.idle_timeout_s)
                            )
                            return (
                                cancel.is_set()
                                or not d["active"]
                                or d["stage"] != "running"
                                or upper + spec.stimulus.seconds >= timeout
                            )

                        def approve_burst(proposal):
                            if armed():
                                return False
                            return (
                                approve(dict(phase=phase, daq_status=session.status(), stimulus=proposal))
                                and not armed()
                            )

                        burst = tek_action(
                            "generator", "burst", folder, spec.stimulus.model_dump(), approve_burst, armed
                        )
                        log("generator_off", phase=phase, **burst)
                session.worker.join(0.1)
            state = session.status()
            log("stop", phase=phase, message="采集结束", readback=state)
            if state.get("error") or state.get("partial") or not state.get("rows"):
                raise RuntimeError("run not usable; see campaign journal")
            if spec.stimulus and burst is None:
                raise RuntimeError("no armed interval for requested stimulus")
            return state["path"]
        finally:
            if session.worker and session.worker.is_alive():
                session.stop()
                session.worker.join()
            session.supervised = False

    def acquire(spec, phase):
        check()
        log("input", phase=phase, message=f"{phase} · {spec.kind}")
        if isinstance(spec, Series):
            from .series import import_series

            path = import_series(
                Path(spec.path).expanduser().resolve(),
                folder,
                **spec.model_dump(exclude={"kind", "path"}),
            )
        elif isinstance(spec, File):
            resolved = str(Path(spec.path).expanduser().resolve())
            path = (
                resolved
                if spec.kind == "archive"
                else import_root(resolved, folder, spec.limit, start=spec.start)
            )
        elif isinstance(spec, Scope):
            from caen_autodaq.devices.client import tek_action

            result = tek_action(
                "scope",
                "capture",
                folder,
                spec.model_dump(exclude={"kind"}),
                confirm=lambda action: approve(dict(phase=phase, scope=action)),
                cancel=cancel,
            )
            path = result["path"]
        else:
            path = digitizer(spec, phase)
        check()
        info = inspect(path)
        inputs[phase] = dict(path=info["path"], rows=info["rows"], sha256=digest(info["path"]))
        log("archived", phase=phase, **inputs[phase])
        return info["path"]

    log("planned", sha256=recipe_hash, protocol=summary)
    try:
        first = acquire(plan.training, "training")

        def second(frozen):
            lock = digest(frozen)
            log("handoff", frozen=lock, selection=json.loads(frozen.read_text()))
            path = acquire(plan.validation, "validation")
            if digest(frozen) != lock:
                raise ValueError("frozen parameters changed")
            return path

        split = acquire(plan.validation, "validation") if isinstance(plan.validation, File) else None
        result = run_study(
            first,
            plan.protocol,
            validation_path=split,
            validation_factory=second if summary["live"] else None,
            base=folder,
            cancel=cancel,
            notify=notify,
        )
        result.update(campaign=str(folder), inputs=inputs)
        log("finished", **result)
        write_json(folder / "outcome.json", result)
        return result
    except BaseException as exc:
        log("interrupted", message=str(exc) or type(exc).__name__)
        raise
