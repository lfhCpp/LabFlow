import os
from uuid import uuid4

import pytest
from labflow import agents
from labflow.agents import dsh
from labflow.agents._acp import connect, params
from labflow.journal import Journal
from labflow.topology import Layout
from labflow.workspace import Workspace


def test_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    space = Workspace()
    space.select(tmp_path / "root")
    layout = Layout(name="Session check").model_dump()
    j = space.journal
    path = tmp_path / "diagram.json"
    j.ensure(space, layout, path)
    assert agents.selected(j.meta) == "codex"
    old = str(uuid4())
    j.bind(old)
    j.commit(agent="dsh")
    new = str(uuid4())
    j.bind(new, "dsh")
    read = Journal()
    read.find(space.path, path)
    assert agents.selected(read.meta) == "dsh"
    assert read.snapshot()["agent_sessions"]["codex"] == old
    assert agents.session(read.meta, "dsh") == (new, False)
    other = Journal()
    other.ensure(space, layout, tmp_path / "other.json")
    with pytest.raises(ValueError):
        other.bind(new, "dsh")
    scope = ["dsh", read.meta["id"], new]
    agents.check_scope(read.meta, scope)
    for meta in (other.meta, dict(read.meta, agent="codex")):
        with pytest.raises(PermissionError):
            agents.check_scope(meta, scope)
    read.set_session("dsh")
    with pytest.raises(PermissionError):
        agents.check_scope(read.meta, scope)
    assert read.meta["thread"] == old
    with pytest.raises(ValueError):
        agents.selected({"agent": "../unexpected"})


@pytest.mark.skipif(
    not os.getenv("LABFLOW_TEST_DSH"), reason="opt in with LABFLOW_TEST_DSH=1 and local DSH"
)
def test_acp_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    monkeypatch.setenv("AUTODAQ_PERMISSION", "read-only")
    folder = tmp_path / "实验 folder"
    folder.mkdir()
    experiment = uuid4().hex
    with connect() as c:
        key = c.call("session/new", params(folder, experiment))["sessionId"]
        c.call("session/close", dict(sessionId=key))
    assert dsh.verify(folder, key) == key
    with pytest.raises(ValueError):
        dsh.verify(tmp_path, key)
    with connect() as c:
        c.call("session/resume", dict(sessionId=key, **params(folder, experiment, key)))
        c.call("session/close", dict(sessionId=key))


def test_provider_menu(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "Settings.json"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from caen_autodaq.gui import W, Window

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    w.select_root(tmp_path / "lab")
    w.show()
    app.processEvents()
    panel = w.canvas.tasks
    try:
        assert panel.choices["codex"].isChecked()
        panel.choices["dsh"].trigger()
        assert panel.choices["dsh"].isChecked()
        j = w.space.journal
        assert agents.selected(j.meta) == "dsh"
        thread = str(uuid4())
        j.bind(thread, "dsh")
        w.sync()
        scope = ["dsh", j.meta["id"], thread]
        assert w.dispatch(dict(action="core_context", _agent_session=scope))["agent"] == "dsh"
        panel.choices["codex"].trigger()
        with pytest.raises(PermissionError):
            w.dispatch(dict(action="core_context", _agent_session=scope))
        assert agents.session(j.meta, "dsh")[0] == thread
        w.space.start(w.canvas.snapshot(), "离线核对", "检查会话")
        w.sync()
        assert not panel.providers.isEnabled()
        with pytest.raises(ValueError):
            panel.choose_agent("dsh")
        panel.control("stop")
    finally:
        w.close()
