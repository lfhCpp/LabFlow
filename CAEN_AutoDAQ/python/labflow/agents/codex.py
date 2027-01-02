"""Codex Desktop, including existing WSL deep links."""

from .. import desktop_chat

label = "Codex"
hint = "Codex ID / codex://threads/…"
locate = desktop_chat.locate


def verify(folder, value):
    return desktop_chat.verify(value)


def launch(folder, experiment, thread, task):
    if thread:
        verify(folder, thread)
    desktop_chat.launch(desktop_chat.url(folder, dict(id=experiment, thread=thread), task))
    return thread
