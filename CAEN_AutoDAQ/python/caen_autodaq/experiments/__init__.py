"""One real SDK owner per USB index. No implicit configuration, reset or FIFO clear."""

import copy
import fcntl
import hashlib
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from labflow.operation_guard import protect, require_clear

from ..storage import Archive, asjson, now, unique


def _usb_lock(usb, directory=None):
    if type(usb) is not int or not 0 <= usb <= 255:
        raise ValueError("USB index must be an integer in [0,255]")
    folder = directory or Path.home() / ".local/state/caen-autodaq"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o022:
        raise PermissionError("USB lock directory must be owned by user and private to writers")
    fd = os.open(folder / f"usb-{usb}.lock", os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    handle = os.fdopen(fd, "a")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise RuntimeError(f"USB {usb} is already in use by AutoDAQ") from exc
    except BaseException:
        handle.close()
        raise
    return handle


def _check_options(seconds, target_events, idle_timeout_s):
    if type(seconds) not in (float, int) or not 0 < seconds <= 86400:
        raise ValueError("duration must be >0 and <=86400 seconds")
    if target_events is not None and (type(target_events) is not int or target_events < 1):
        raise ValueError("target_events must be a positive integer")
    if idle_timeout_s is not None and (
        type(idle_timeout_s) not in (float, int) or not 0 < idle_timeout_s <= seconds
    ):
        raise ValueError("idle timeout must be positive and no greater than duration")


def _record(folder, kind, **detail):
    with (folder / "operations.jsonl").open("a", encoding="utf8") as stream:
        stream.write(asjson(dict(time=now(), operation=kind, **detail)) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def _preflight(info, cfg):
    """Check documented readable fields only. No corrective writes."""
    if info["firmware"] not in ("non-DPP", "DPP-QDC") or info["firmware_rc"] != 0:
        raise RuntimeError("unverified firmware, capture denied")
    if cfg.get("acq_mode") != 0:
        raise RuntimeError("requires software-controlled acquisition")
    if cfg.get("group_mask") == 0:
        raise RuntimeError("no group enabled")
    if info["firmware"] == "non-DPP":
        if cfg.get("zs") != 0:
            raise RuntimeError("requires standard waveforms with zero suppression off")
    elif cfg.get("dpp_mode") not in (1, 2) or cfg.get("save_param") != 4:
        raise RuntimeError("x740D requires QDC List/Mixed and ChargeAndTime per UM1935 rev.22 p.78")


def decode(d, raw, info, cfg):
    data = d.decode(raw)
    if info["firmware"] == "DPP-QDC" and cfg.get("save_param") == 4:
        for row in data:
            row["charge"] = row["sdk_charge"]
            row["timestamp"] = row["sdk_time_tag"]
    return data


class _Counts:
    """Track committed triggers, not waveform rows. No guessed rollover width."""

    def __init__(self, standard):
        self.standard = standard
        self.events = self.rows = self.empty_packets = 0
        self.first_counter = self.last_counter = None
        self.breaks = self.repeated = self.backwards = 0
        self.examples = []

    def add(self, packet, rows):
        self.rows += len(rows)
        if not rows:
            self.empty_packets += 1
        if not self.standard:
            self.events += len(rows)
            return
        previous_index = None
        for row in rows:
            index = row["packet_event"]
            if index == previous_index:
                continue
            previous_index = index
            self.events += 1
            current = row["counter"]
            if self.last_counter is None:
                self.first_counter = current
            elif current != self.last_counter + 1:
                self.breaks += 1
                self.repeated += int(current == self.last_counter)
                self.backwards += int(current < self.last_counter)
                if len(self.examples) < 8:
                    self.examples.append(
                        dict(
                            packet=packet, packet_event=index, previous=self.last_counter, current=current
                        )
                    )
            self.last_counter = current

    def summary(self):
        out = dict(
            rows=self.rows,
            events=self.events,
            empty_packets=self.empty_packets,
            event_unit="global_trigger" if self.standard else "qdc_hit",
        )
        if self.standard:
            out.update(
                first_counter=self.first_counter,
                last_counter=self.last_counter,
                counter_breaks=self.breaks,
                counter_repeats=self.repeated,
                counter_backwards_or_wrap=self.backwards,
                counter_examples=self.examples.copy(),
            )
        return out


def enumerate_usb(indices):
    """Use the same advisory lock as connection, even for read-only enumeration."""
    from _caen_hw import Device

    out = []
    for i in indices:
        try:
            with _usb_lock(i):
                d = Device(i)
                try:
                    out.append(dict(usb=i, **d.info()))
                finally:
                    d.close()
        except (RuntimeError, OSError, ValueError) as e:
            out.append(dict(usb=i, error=str(e)))
    return out


class Session:
    def __init__(self, root="data", supervised=False):
        from labflow.workspace import output

        self.root = Path(output(root)).resolve()
        self.supervised = supervised
        self.device = None
        self.worker = None
        self.cancel = threading.Event()
        self._mutex = threading.RLock()
        self._state = dict(connected=False, active=False)
        self.preview = []
        self.lockfile = None

    @property
    def state(self):
        return self.status()

    def _update(self, **fields):
        with self._mutex:
            self._state.update(fields)

    def status(self):
        with self._mutex:
            return copy.deepcopy(self._state)

    def _idle(self):
        if (
            self._state.get("decoding")
            or self._state["active"]
            or (self.worker and self.worker.is_alive())
        ):
            raise RuntimeError("acquisition or replay busy")

    def require(self):
        with self._mutex:
            self._idle()
            if self.device is None:
                raise RuntimeError("设备未连接")
            if self._state.get("needs_reconnect"):
                raise RuntimeError("manual device check required before reconnection")
            return self.device

    @contextmanager
    def replay_lease(self):
        with self._mutex:
            d = self.require()
            self._state["decoding"] = True
        try:
            yield d
        finally:
            self._update(decoding=False)

    def connect(self, usb=0):
        from _caen_hw import Device

        with self._mutex:
            self._idle()
            if self.device is not None:
                raise RuntimeError("disconnect first")
            lock = _usb_lock(usb)
            try:
                d = Device(usb)
                try:
                    info = d.info()
                    cfg = d.configuration()
                except BaseException:
                    d.close()
                    raise
            except BaseException:
                lock.close()
                raise
            self.device = d
            self.lockfile = lock
            self._state = dict(connected=True, active=False, usb=usb, board=info, configuration=cfg)
            return self.status()

    def refresh(self):
        with self._mutex:
            self._state["configuration"] = self.require().configuration()
            return self.status()

    def close(self):
        with self._mutex:
            self._idle()
            if self.device is not None:
                try:
                    self.device.close()
                except Exception as exc:
                    self._state.update(needs_reconnect=True, error=f"close failed: {exc}")
                    raise
                self.device = None
                self.lockfile.close()
                self.lockfile = None
                self.preview = []
                self._state = dict(connected=False, active=False)

    def authorize(self, serial):
        with self._mutex:
            dev = self.require()
            if self.supervised is not True or type(serial) is not int or dev.info()["serial"] != serial:
                raise PermissionError("requires supervised session and verified serial")
            require_clear("CAEN", serial)
            return dev

    def threshold(self, group, value, serial):
        if (
            type(group) is not int
            or not 0 <= group < 4
            or type(value) is not int
            or not 0 <= value <= 4095
        ):
            raise ValueError("threshold requires integer group 0–3 and ADC code 0–4095")
        with self._mutex:
            dev = self.authorize(serial)
            info = dev.info()
            key = f"g{group}_threshold"
            if info["firmware"] != "non-DPP" or info["firmware_rc"] != 0:
                raise PermissionError("group threshold only available for standard waveforms")
            before = dev.configuration()
            if key not in before:
                raise ValueError("threshold unavailable")
            if before != self._state["configuration"]:
                raise RuntimeError("configuration changed, refresh and confirm again")
            folder = unique(self.root, "config")
            _record(folder, "request", before=before, board=info, requested={key: value})
            self._state["configuration_log"] = str(folder / "operations.jsonl")
            try:
                with protect("CAEN", serial, "threshold", folder) as confirmed:
                    dev.set_threshold(group, value, serial, before[key])
                    after = dev.configuration()
                    self._state["configuration"] = after
                    if after.get(key) != value:
                        raise RuntimeError("threshold verification failed")
                    _record(folder, "readback", after=after, verified=True)
                    confirmed()
                return self.status()
            except Exception as exc:
                self._state.update(needs_reconnect=True, error=str(exc))
                try:
                    observed = dev.configuration()
                except Exception as read_error:
                    observed = {"read_error": str(read_error)}
                _record(
                    folder,
                    "write_unverified",
                    error=str(exc),
                    after=observed,
                    action="check board manually",
                )
                raise

    def start(
        self,
        seconds,
        serial,
        *,
        target_events=None,
        idle_timeout_s=None,
        topology=None,
        max_raw_bytes=None,
    ):
        """Bounded raw capture. Stop on a complete SDK packet, including any overshoot."""
        _check_options(seconds, target_events, idle_timeout_s)
        if max_raw_bytes is not None and (type(max_raw_bytes) is not int or max_raw_bytes < 1):
            raise ValueError("Invalid raw byte limit")
        with self._mutex:
            d = self.authorize(serial)
            info = d.info()
            cfg = d.configuration()
            _preflight(info, cfg)
            if cfg != self._state["configuration"] or info != self._state["board"]:
                raise RuntimeError("configuration changed, refresh and confirm again")
            dest = unique(self.root, "run") / "experiment.h5"
            meta = dict(
                waveform_schema="labflow.waveform.v1",
                model=info.get("model"),
                serial=info.get("serial"),
                trace_units={"raw_adc": "code"} if info["firmware"] == "non-DPP" else {},
                board_info=info,
                firmware_info={k: info[k] for k in ("roc", "amc", "firmware", "firmware_enum")},
                acquisition_config=cfg,
                duration_s=seconds,
                max_raw_bytes=max_raw_bytes,
                idle_timeout_s=idle_timeout_s,
                target_events=target_events,
                trace_identity="SDK probe indices retained",
                usb=self._state["usb"],
            )
            if topology is not None:
                blob = asjson(topology).encode()
                (dest.parent / "experiment.json").write_bytes(blob)
                meta["topology_sha256"] = hashlib.sha256(blob).hexdigest()
            _record(dest.parent, "request", metadata=meta)
            self.cancel.clear()
            guard = getattr(self, "start_guard", None)
            if guard:
                guard.check()
            self.preview = []
            counts = _Counts(info["firmware"] == "non-DPP")
            self._state = dict(
                usb=meta["usb"],
                board=info,
                configuration=cfg,
                connected=True,
                active=True,
                stage="starting",
                path=str(dest),
                packets=0,
                bytes=0,
                error=None,
                target_events=target_events,
                idle_timeout_s=idle_timeout_s,
                duration_s=seconds,
                max_raw_bytes=max_raw_bytes,
                stop_reason=None,
                **counts.summary(),
            )
            self.worker = threading.Thread(
                target=self._capture, args=(d, dest, meta, counts), name="daq", daemon=False
            )
            try:
                self.worker.start()
            except BaseException as exc:
                self._state.update(
                    active=False, stage="failed", error=str(exc), stop_reason="thread_error"
                )
                self.worker = None
                _record(dest.parent, "thread_error", error=str(exc))
                raise
            return self.status()

    def stop(self):
        with self._mutex:
            worker = self.worker
            if worker and worker.is_alive() and self._state["active"]:
                self.cancel.set()
                self._state["stage"] = "stopping"
        if worker and worker is not threading.current_thread():
            worker.join(timeout=2)
        return self.status()

    def _capture(self, d, dest, meta, counts):
        """The worker alone owns the SDK from the pre-start check through Stop."""
        start = time.monotonic()
        target = meta["target_events"]
        timeout = meta["idle_timeout_s"]
        duration = meta["duration_s"]
        folder = dest.parent
        started = False
        stopped = False
        error = None
        reason = "archive_error"
        packets_read = 0
        bytes_read = 0
        committed = 0

        def progress():
            elapsed = time.monotonic() - start
            return dict(
                **counts.summary(),
                packets=committed,
                packets_read=packets_read,
                bytes=bytes_read,
                seconds=elapsed,
                MBps=bytes_read / 1e6 / max(0.001, elapsed),
            )

        def summary():
            return dict(
                **progress(),
                stop_reason=reason,
                partial=error is not None or reason == "user_stop",
                started=started,
                stop_confirmed=stopped,
                target_events=target,
                target_reached=counts.events >= target if target else None,
                excess_events=max(0, counts.events - target) if target else None,
                error=error,
            )

        def readout(archive):
            nonlocal reason, packets_read, bytes_read, committed
            last_event = start
            last_log = start
            while True:
                elapsed = time.monotonic() - start
                if target and counts.events >= target:
                    reason = "target_reached"
                    break
                if meta.get("max_raw_bytes") and bytes_read >= meta["max_raw_bytes"]:
                    reason = "raw_byte_limit"
                    break
                if self.cancel.is_set():
                    reason = "user_stop"
                    break
                if timeout and time.monotonic() - last_event >= timeout:
                    reason = "idle_timeout"
                    raise TimeoutError("no decoded events within idle timeout")
                if elapsed >= duration:
                    reason = "duration"
                    break
                if time.monotonic() - last_log >= 5:
                    reason = "log_error"
                    current = progress()
                    _record(folder, "progress", **current)
                    self._update(**current)
                    last_log = time.monotonic()
                reason = "read_error"
                raw = d.read()
                if not raw:
                    self.cancel.wait(0.003)
                    continue
                packets_read += 1
                bytes_read += len(raw)
                reason = "packet_write_error"
                packet = archive.packet(raw)
                committed += 1
                reason = "decode_error"
                data = decode(d, raw, meta["board_info"], meta["acquisition_config"])
                reason = "event_write_error"
                archive.append(data, packet)
                counts.add(packet, data)
                if data:
                    self.preview = data[-256:]
                    last_event = time.monotonic()
                self._update(**progress())
            if not counts.events:
                reason = "zero_events" if packets_read else "zero_packets"
                raise RuntimeError("no decoded events; verify trigger and acquisition configuration")
            if target and counts.events < target:
                raise RuntimeError(f"raw event target not reached: {counts.events}/{target}")

        try:
            with Archive(dest, meta) as archive:
                try:
                    reason = "preflight_error"
                    if d.info() != meta["board_info"] or d.configuration() != meta["acquisition_config"]:
                        raise RuntimeError("board or configuration changed after confirmation")
                    if self.cancel.is_set():
                        reason = "cancelled_before_start"
                        raise RuntimeError("cancelled before hardware start")
                    reason = "start_error"
                    with protect(
                        "CAEN", meta["board_info"]["serial"], "acquisition", folder
                    ) as confirmed:
                        if self.cancel.is_set():
                            reason = "cancelled_before_start"
                            confirmed()
                            raise RuntimeError("cancelled before hardware start")
                        d.start(meta["board_info"]["serial"])
                        started = True
                        start = time.monotonic()
                        try:
                            self._update(
                                stage="running" if not self.cancel.is_set() else "stopping", started=True
                            )
                            reason = "log_error"
                            archive.log("SWStartAcquisition succeeded")
                            _record(folder, "started", path=str(dest))
                            readout(archive)
                        finally:
                            self._update(stage="stopping")
                            try:
                                d.stop()
                                stopped = True
                            except Exception as stop_error:
                                previous = stop_error.__context__
                                reason = "stop_error"
                                detail = f"stop unconfirmed: {stop_error}"
                                if previous:
                                    detail += f" after {previous}"
                                raise RuntimeError(detail) from stop_error
                            confirmed()
                    archive.log("SWStopAcquisition succeeded, no drain or ClearData requested")
                except Exception as exc:
                    error = str(exc)
                    raise
                finally:
                    archive.f.attrs["run_summary"] = asjson(summary())
        except Exception as exc:
            if error != str(exc):
                reason = "archive_error"
                error = f"{error}; {exc}" if error else str(exc)
        finally:
            needs_reconnect = reason in ("stop_error", "start_error", "read_error") or (
                started and not stopped
            )
            final = summary()
            try:
                _record(folder, "finished", **final)
            except Exception as log_error:
                final.update(error=f"{error or reason}; final log unavailable: {log_error}", partial=True)
            self._update(
                **final,
                needs_reconnect=needs_reconnect,
                active=False,
                stage="failed" if final["error"] else "stopped",
            )
