"""DeepSeek Harness via its persistent ACP profile."""

import shutil
import subprocess
import sys
from uuid import UUID

from ._acp import connect, params

label = "DSH"
hint = "DSH ACP session ID (UUID)"
locate = None
clipboard = True


def verify(folder, value):
    key = str(UUID(value.strip()))
    args = dict(cwd=str(folder.resolve()))
    with connect() as client:
        for _ in range(100):
            page = client.call("session/list", args)
            if any(row["sessionId"] == key for row in page["sessions"]):
                return key
            if not page.get("nextCursor"):
                break
            args["cursor"] = page["nextCursor"]
    raise ValueError("No matching DSH session for this experiment directory")


def launch(folder, experiment, thread, task):
    terminal = shutil.which("x-terminal-emulator") or shutil.which("xterm")
    if not terminal:
        raise RuntimeError("Install xterm or x-terminal-emulator")
    if not thread:
        with connect() as client:
            thread = str(UUID(client.call("session/new", params(folder, experiment))["sessionId"]))
            client.call("session/close", dict(sessionId=thread))
    key = str(UUID(thread))
    subprocess.Popen(
        [
            terminal,
            "-e",
            sys.executable,
            "-P",
            "-m",
            "labflow.agents._terminal",
            str(folder.resolve()),
            str(UUID(experiment)),
            key,
        ],
        start_new_session=True,
    )
    return key
