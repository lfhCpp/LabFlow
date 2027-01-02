"""Small synchronous ACP client. One background worker or terminal per connection."""

import json
import os
import selectors
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path


def environment():
    env = os.environ.copy()
    binary = os.getenv("LABFLOW_DSH") or shutil.which("dsh")
    if not binary:
        choices = list(Path.home().glob(".nvm/versions/node/*/bin/dsh"))
        if len(choices) == 1:
            binary = str(choices[0])
    if not binary or not Path(binary).is_absolute() or not os.access(binary, os.X_OK):
        raise RuntimeError("DSH not found. Set LABFLOW_DSH to the absolute path of dsh.")
    env["PATH"] = str(Path(binary).parent) + os.pathsep + env.get("PATH", "")
    return binary, env


def params(folder, experiment, thread=""):
    launcher = Path(__file__).resolve().parents[4] / "LabFlow"
    if not launcher.is_file():
        raise RuntimeError("LabFlow launcher missing")
    env = {
        name: os.environ[name]
        for name in ("XDG_RUNTIME_DIR", "LABFLOW_SETTINGS", "AUTODAQ_HOME")
        if name in os.environ
    }
    env.update(
        AUTODAQ_PERMISSION=os.getenv("AUTODAQ_PERMISSION", "read-only"),
        LABFLOW_SESSION_AGENT="dsh",
        LABFLOW_SESSION_EXPERIMENT=str(experiment),
        LABFLOW_SESSION_ID=thread,
    )
    return dict(
        cwd=str(folder.resolve()),
        mcpServers=[
            dict(
                name="labflow",
                command=str(launcher),
                args=["mcp"],
                env=[dict(name=name, value=value) for name, value in env.items()],
            )
        ],
    )


class Client:
    def __init__(self, proc, selector):
        self.proc = proc
        self.selector = selector
        self.buf = b""
        self.idx = 0

    def send(self, **data):
        self.proc.stdin.write((json.dumps(dict(jsonrpc="2.0", **data)) + "\n").encode())
        self.proc.stdin.flush()

    def call(self, method, params, events=None):
        self.idx += 1
        self.send(method=method, id=self.idx, params=params)
        until = time.monotonic() + 40
        while True:
            if events is None and time.monotonic() >= until:
                raise TimeoutError("DSH ACP timeout")
            if b"\n" not in self.buf:
                if not self.selector.select(None if events else max(0, until - time.monotonic())):
                    raise TimeoutError("DSH ACP timeout")
                part = os.read(self.proc.stdout.fileno(), 65536)
                if not part:
                    raise RuntimeError(
                        "DSH ACP disconnected. Check dsh acp --help and provider settings."
                    )
                self.buf += part
                if len(self.buf) > 8_000_000:
                    raise ValueError("ACP frame too large")
                continue
            line, self.buf = self.buf.split(b"\n", 1)
            msg = json.loads(line)
            if "method" in msg:
                if msg["method"] == "session/request_permission":
                    outcome = events(msg) if events else None
                    self.send(id=msg["id"], result={"outcome": outcome or {"outcome": "cancelled"}})
                elif "id" in msg:
                    self.send(id=msg["id"], error={"code": -32601, "message": "unsupported"})
                elif events and msg["method"] == "session/update":
                    events(msg)
                continue
            if msg.get("id") == self.idx:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"].get("message", "ACP error"))[:300])
                return msg["result"]


@contextmanager
def connect():
    binary, env = environment()
    with (
        subprocess.Popen(
            [binary, "acp"],
            env=env,
            cwd=Path.home(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc,
        selectors.DefaultSelector() as selector,
    ):
        try:
            selector.register(proc.stdout, selectors.EVENT_READ)
            client = Client(proc, selector)
            client.call("initialize", dict(protocolVersion=1, clientCapabilities={}))
            yield client
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
