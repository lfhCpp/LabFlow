"""Dependency inspection never imports external plugin code or connects a device."""

import json
import os
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from labflow import dependencies as deps
from labflow import dependency_setup as setup


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    settings = tmp_path / "Settings.json"
    settings.write_text(json.dumps({"root": str(tmp_path)}))
    monkeypatch.setenv("LABFLOW_SETTINGS", str(settings))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(setup, "HOME", tmp_path)
    (tmp_path / "Drivers").mkdir()
    return tmp_path


def test_factory_and_mcp(workspace):
    from caen_autodaq.mcp.core import get_capabilities

    for folder, kind in [("Drivers", "driver"), ("AnalysisPlugins", "analysis")]:
        for p in (deps.BASE / folder).glob("*.py"):
            assert deps.resolve(kind + ":" + p.stem)[0] == p.stem
    assert deps.resolve("dt2740")[1].sdk == "dig2"
    assert deps.resolve("dt5740")[1].sdk == "dt5740"
    assert get_capabilities(topic="dependencies", instrument="analysis:crrc")["ready"]
    assert get_capabilities(topic="dependencies", instrument="n1419")["plugin"] == "caen_n14xx"


def test_custom(workspace):
    p = workspace / "Drivers" / "meter.deps.json"
    (p.parent / "meter.py").write_text("raise AssertionError()")
    p.write_text(json.dumps(dict(version=1, python={"labflow-uninstalled": "1.1"})))
    result = deps.report("driver:meter")
    assert not result["ready"] and result["checks"][0]["action"] == "manual"
    for spec in [{"command": "cmd"}, {"python": {"-r": "1"}}, {"sdk": "dig2"}, {"libraries": ["../a"]}]:
        p.write_text(json.dumps(dict(version=1, **spec)))
        with pytest.raises(ValueError):
            deps.report("driver:meter")
    with pytest.raises(ValueError):
        deps.resolve("driver:../meter")
    with pytest.raises(PermissionError):
        setup.run("install", "n1419")


def test_manifest_and_tampering(workspace):
    path = workspace / "kit"
    r = setup.run("export", "n1419", path=path, apply=True)
    assert r["separate"] == ["pyserial"] and not r["wheels"]
    assert not list(path.glob("*.so*"))
    assert setup.run("restore", "n1419", source=path, apply=True)["target"] == "n1419"
    r["wheels"]["unapproved"] = {}
    (path / "labflow-deps.json").write_text(json.dumps(r))
    with pytest.raises(ValueError, match="Wrong target"):
        setup.run("restore", "n1419", source=path, apply=True)
    _, req = deps.resolve("dt2740")
    manifest = setup.bundle("dt2740", req)
    assert "caen-felib" in manifest["separate"]
    assert not any("caen" in key for key in manifest["wheels"])
    wheel = deps.LOCK["wheels"]["pyusb"]
    (workspace / wheel["file"]).write_bytes(b"")
    with pytest.raises(ValueError, match="SHA-256"):
        setup.fetch("pyusb", path, workspace, False)


def test_sdk_ignores_unapproved_files(workspace):
    src = workspace / "inputs"
    src.mkdir()
    with tarfile.open(src / "sdk.tgz", "w:gz") as archive:
        archive.addfile(tarfile.TarInfo("../libCAENComm.so"))
    with pytest.raises(ValueError, match="unrecognized"):
        setup.stage_sdk(src, workspace / "stage", "dt5740")
    assert not (workspace / "libCAENComm.so").exists()


def test_real_sdk(workspace):
    src = os.getenv("LABFLOW_TEST_SDK")
    if not src:
        pytest.skip("Requires matching local SDK files")
    out = workspace / "stage"
    out.mkdir()
    files = setup.stage_sdk(Path(src), out, "dt5740")
    assert files.keys() == deps.native_files("dt5740").keys()
    setup.publish(files)
    for key, sha in deps.native_files("dt5740").items():
        setup.checked(workspace / key, sha)


def test_dialog(workspace, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from caen_autodaq.gui.dependencies import Manager, W
    from labflow.topology import LIBRARY
    from PySide6.QtTest import QTest

    app = W.QApplication.instance() or W.QApplication([])
    host = SimpleNamespace(space=SimpleNamespace(models=LIBRARY))
    dialog = Manager(None, host, "dt5740")
    dialog.show()
    for _ in range(300):
        if not dialog.running:
            break
        QTest.qWait(50)
    assert dialog.table.topLevelItemCount() > 5, dialog.message.toPlainText()
    assert "caen.it" in dialog.links.text()
    dialog.close()
    app.processEvents()


def test_schema_and_export_scope():
    import jsonschema

    schema = deps.read_json(Path(__file__).parents[1] / "docs/drivers-v1/dependencies.schema.json")
    for folder in ("Drivers", "AnalysisPlugins"):
        for path in (deps.BASE / folder).glob("*.deps.json"):
            jsonschema.validate(deps.read_json(path), schema)
    for target in ("dt5740", "dt2740", "n1419", "scope", "analysis:crrc"):
        _, req = deps.resolve(target)
        kit = setup.bundle(target, req)
        assert all(
            w["file"].endswith(".whl") and "caen" not in w["file"].lower() for w in kit["wheels"].values()
        )
