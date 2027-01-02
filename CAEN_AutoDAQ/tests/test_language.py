"""Check UI localization in separate Qt processes, with no connected devices."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_catalog():
    import ast

    from caen_autodaq.gui.english import EN

    for source, translated in EN.items():
        assert translated.strip() and source.count("{}") == translated.count("{}"), source
    folder = Path(__file__).parents[1] / "python/caen_autodaq/gui"
    for file in folder.glob("*.py"):
        for n in ast.walk(ast.parse(file.read_text())):
            if (
                isinstance(n, ast.Call)
                and getattr(n.func, "id", None) == "ui_text"
                and isinstance(n.args[0], ast.Constant)
            ):
                assert n.args[0].value in EN, (file.name, n.lineno)


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_desktop_language(tmp_path, lang):
    env = dict(
        os.environ,
        LABFLOW_SETTINGS=str(tmp_path / "Settings.json"),
        QT_QPA_PLATFORM="offscreen",
        XDG_RUNTIME_DIR=str(tmp_path),
        LABFLOW_LANG=lang,
        EXAMPLE=str(
            Path(__file__).resolve().parents[1] / "docs/drivers-v1/examples/ds1054z_read.instrument.json"
        ),
    )
    code = """
from caen_autodaq.gui import W,Window
from caen_autodaq.gui.i18n import save_language,language,install_qt
from caen_autodaq.gui.brief_view import view
from pathlib import Path
import os
app=W.QApplication([])
install_qt(app)
w=Window()
root=Path(os.environ['XDG_RUNTIME_DIR'])/'实验目录'
import shutil
root.mkdir()
(root/"Instruments").mkdir()
shutil.copy(Path(os.environ["EXAMPLE"]),root/"Instruments")
w.select_root(root)
w.show()
app.processEvents()
en=language()=='en'
assert w.canvas.tasks.plan.text()==('Write plan' if en else '手写计划')
tabs=w.canvas.tasks.tabs
assert [tabs.tabText(i) for i in range(3)]==(['Experiment details','Current run','History'] if en else ['实验信息','当前运行','历史记录'])
assert ('Untitled experiment' if en else '未命名实验') in w.windowTitle()
assert any(a.text()=='Language / 语言…' for menu in w.findChildren(W.QMenu) for a in menu.actions())
assert ('Experiment goal' if en else '实验目标') in view(w.dispatch({'action':'brief'}))
w.canvas.apply("context",goal="自定义目标")
w.canvas.add('csa')
app.processEvents()
s=w.canvas.snapshot()
node=s['layout']['nodes'][0]
assert node['name']=='电荷灵敏前放' and s['layout']['context']['goal']=='自定义目标'
assert s['bindings'][node['id']]['status']=='参数记录'
assert w.canvas.view.cards[node['id']].state.text()==('Metadata only' if en else '参数记录')
from caen_autodaq.gui.wavedaq import Workbench
from caen_autodaq.gui.manager import DeviceManager
panel=DeviceManager(w)
panel.refresh()
assert ("Connections" if en else "设备连接管理") in panel.windowTitle()
from caen_autodaq.gui.instrument_panel import InstrumentPanel
from labflow.topology import N14_MODELS
MONITORS=(*N14_MODELS,"mhv4","n1081b")
for kind in (*MONITORS,"mpr16"):
    w.canvas.add(kind)
    widget=InstrumentPanel(w,w.canvas.graph.nodes[-1])
    assert ("monitor" in widget.buttons)==(kind in MONITORS)
    assert set(widget.model.operations) <= widget.buttons.keys()
    if kind in MONITORS and kind != "n1081b":
        assert widget.readings.rowCount()==4 and widget.readings.item(0,1) is None
    if kind in N14_MODELS:
        assert widget.adapter=="n14xx" and not widget.verify.isEnabled()
        pending=kind in ("n1410","n1471h")
        assert widget.level.text()==(("Family protocol · bench test pending" if en else "系列兼容待实测") if pending else ("Manual verified" if en else "手册已验证"))
    widget.close()
    box=panel.controls["instrument"]
    box.setCurrentIndex(box.findData(kind))
    assert panel.probe.isHidden()
    if kind in MONITORS:
        assert panel.controls["model"].text()==("MHV-4" if kind=="mhv4" else kind.upper())
from labflow.instruments import ADAPTERS
for kind,driver in {**ADAPTERS,"scope":"scope","generator":"generator"}.items():
    w.canvas.add(kind)
    widget=InstrumentPanel(w,w.canvas.graph.nodes[-1])
    op="capture_events" if driver=="caen_dig2" else "upload_waveform" if driver in ("generator","visa_awg") else "capture_frame"
    assert op in widget.buttons and not widget.buttons[op].isEnabled()
    box.setCurrentIndex(box.findData(kind))
    if driver=="caen_dig2":
        assert panel.controls["type"].currentData()=="dig2"
    widget.close()
from PySide6 import QtCore
def inspect_plugins():
    dialog=app.activeModalWidget()
    tree=dialog.findChild(W.QTreeWidget)
    scripts={tree.topLevelItem(i).text(1) for i in range(tree.topLevelItemCount())}
    assert {"rigol_read.py","caen_dt5740.py","visa_bench.py","caen_dig2.py"}<=scripts
    dialog.reject()
QtCore.QTimer.singleShot(0,inspect_plugins)
w.plugins()
w.canvas.add("ds1054z_read")
widget=InstrumentPanel(w,w.canvas.graph.nodes[-1])
assert widget.custom["read_transfer"]["field"].count()==4
assert not widget.buttons["read_transfer"].isEnabled()
widget.close()
panel.close()
studio=Workbench(studio=True,offline=True)
assert studio.shaping.pz.specialValueText()==("Off" if en else "禁用")
assert studio.shaping.kind.currentText()==("Trapezoid" if en else "梯形")
studio.close()
save_language("zh" if en else "en")
assert language()==os.environ.pop('LABFLOW_LANG')
assert language()==('zh' if en else 'en')
w.canvas.dirty=False
w.close()
"""
    subprocess.run([sys.executable, "-c", code], env=env, check=True, timeout=25)
    assert json.loads((tmp_path / "Settings.json").read_text())["root"] == str(tmp_path / "实验目录")
