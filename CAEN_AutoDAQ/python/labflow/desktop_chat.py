"""Desktop-native Codex threads. Never edit the Codex database or session files."""

import json
import os
import selectors
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import UUID

PS = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"


def native(path):
    if os.getenv("WSL_DISTRO_NAME"):
        return subprocess.check_output(["wslpath", "-w", str(path)], text=True, timeout=5).strip()
    return str(path)


def executable():
    if not os.getenv("WSL_DISTRO_NAME"):
        return shutil.which("codex") or "codex"
    path = subprocess.check_output(
        [PS, "-NoProfile", "-NonInteractive", "-Command", "(Get-Command codex.exe).Source"],
        text=True,
        timeout=6,
    ).strip()
    if not path:
        raise RuntimeError("Windows 上未找到 Codex CLI")
    return subprocess.check_output(["wslpath", "-u", path], text=True, timeout=4).strip()


def query(method, params):
    if method not in ("thread/read", "thread/list"):
        raise ValueError(method)
    with (
        subprocess.Popen(
            [executable(), "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc,
        selectors.DefaultSelector() as sel,
    ):
        try:
            sel.register(proc.stdout, selectors.EVENT_READ)
            buf = b""
            deadline = time.monotonic() + 15

            def send(method, params, idx=None):
                msg = dict(method=method, params=params)
                if idx:
                    msg["id"] = idx
                proc.stdin.write((json.dumps(msg) + "\n").encode())
                proc.stdin.flush()

            send("initialize", dict(clientInfo=dict(name="labflow", version="1", title="LabFlow")), 1)
            while sel.select(max(0, deadline - time.monotonic())):
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    msg = json.loads(line)
                    if msg.get("id") not in (1, 2):
                        continue
                    if "error" in msg:
                        raise RuntimeError(msg["error"]["message"])
                    if msg["id"] == 2:
                        return msg["result"]
                    send("initialized", {})
                    send(method, params, 2)
                if time.monotonic() > deadline:
                    break
            raise TimeoutError("无法读取 Codex 会话，请核实本机账号")
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.terminate()


def verify(value):
    key = str(UUID(value.strip().rstrip("/").split("/")[-1].split("?")[0]))
    thread = query("thread/read", dict(threadId=key, includeTurns=False))["thread"]
    if thread["id"] != key or thread.get("ephemeral"):
        raise ValueError("非持久会话")
    return key


def marker(uid):
    return "LabFlow-" + UUID(uid).hex[:16]


def locate(uid):
    token = marker(uid)
    rows = query(
        "thread/list", dict(cwd=native(Path(__file__).resolve().parents[3]), archived=False, limit=80)
    )["data"]
    matches = {t["id"] for t in rows if t.get("preview", "").startswith(token) and not t.get("ephemeral")}
    if len(matches) > 1:
        raise ValueError("有多个匹配会话，请粘贴正确的会话链接")
    return next(iter(matches), None)


def url(folder, meta, task=""):
    prompt = task
    args = {}
    if meta.get("thread"):
        key = str(UUID(meta["thread"]))
    else:
        key = "new"
        args["path"] = native(Path(__file__).resolve().parents[3])
        prompt = (
            f"{marker(meta['id'])} 这是本实验的长期会话。实验目录 {native(folder)}。请读取目录中的 AGENTS.md、Plan.md、MEMORY.md、Notebook.md、topology.json，先用 LabFlow MCP agent_handoff 核对实验 ID、接线、现场状态、历史记录和已启动作业。没有 MCP 时在项目根目录用 .\\LabFlow-CLI.cmd agent agent_handoff，参数用 JSON 经标准输入传给 agent 工具名 -。由你规划并判断，只追问无法核实的条件。用户同意后用 create_run 提交步骤和 conditions，记录建立后按需用 record_checkpoint 交接。不要重发已提交的操作，未经批准不操作设备。离线研究先用 describe_archive、preflight_study 核实输入，优先用 run_analysis 提交，核实 analysis_status 和 audit_run 后再报告。"
            + task
        )
    if prompt:
        args["prompt"] = prompt
    return "codex://threads/" + key + ("?" + urlencode(args, quote_via=quote) if args else "")


def launch(uri):
    if not uri.startswith("codex://threads/") or len(uri) > 3500:
        raise ValueError("无效的 Codex 链接")
    if os.getenv("WSL_DISTRO_NAME"):
        subprocess.run(
            [
                PS,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "$ErrorActionPreference='Stop';Start-Process -FilePath ([Console]::ReadLine())",
            ],
            input=(uri + "\n").encode(),
            check=True,
            timeout=10,
        )
    else:
        subprocess.run(["xdg-open", uri], check=True, timeout=10)
