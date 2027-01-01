"""Real Qt, saved declarative projects, no hardware or generated detector data."""

import json
from pathlib import Path

import pytest
from labflow.topology import LIBRARY, Instrument, Layout, read_json
from labflow.wiring import banks, csv_rows, edits, export_rows, mapping, overview


def setup_graph():
    g = Layout()
    ids = []
    for i, kind in enumerate(("mpr16", "mpr16", "dt5740", "dt5740")):
        g, k = g.edit("add", kind=kind, x=i // 2 * 445, y=i % 2 * 300, installed=LIBRARY)
        ids.append(k)
    return g, ids


def test_banks_and_tracks():
    g, (a, b, c, d) = setup_graph()
    assert banks(LIBRARY["mpr16"])["OUT"][0] == "OUT1"
    m = LIBRARY["dt5740"].model_dump()
    custom = Instrument.model_validate(dict(m, port_groups={"odd": ["CH3", "CH1"]}))
    assert banks(custom) == {"odd": ["CH3", "CH1"]}
    for pins in [[], ["CH0", "CH0"], ["CH32"]]:
        with pytest.raises(ValueError):
            Instrument.model_validate(dict(m, port_groups={"bad": pins}))
    g, key = g.edit("bundle", source=a, target=c, outputs="OUT", inputs="CH[0:16]", logical_start=0)
    assert len(g.cables) == 16 and not g.warnings
    assert mapping(g, node=c, limit=5)["next_offset"] == 5
    assert mapping(g, logical="3")["rows"][0]["output"] == "OUT4"
    assert overview(g)["bundles"][0]["mapped"] == 16
    text = export_rows([w.model_dump() for w in g.cables])
    rows = csv_rows("\ufeff" + text)
    rows[5]["input"], rows[8]["input"] = "CH8", "CH5"
    rows[5]["excluded"] = True
    g2, same = g.edit("bundle", id=key, source=a, target=c, csv_text=export_rows(rows))
    assert key == same and len(g2.cables) == 16 and g2.cables[5].excluded
    assert g2.cables[5].id == g.cables[5].id and g2.cables[5].input == "CH8"
    assert g2.revision != g.revision and not g2.warnings
    reversed_g, other = g2.edit(
        "bundle", source=b, target=c, outputs="OUT", inputs="CH[16:32]", reverse=True
    )
    assert reversed_g.bundles[other][0].input == "CH31"
    mismatch, _ = g.edit("bundle", source=b, target=c, outputs=["BIAS"], inputs=["CH0"])
    assert mismatch.warnings
    for args in [
        dict(outputs="OUT", inputs="CH"),
        dict(outputs="OUT", inputs="CH[16:33]"),
        dict(outputs=["OUT0"], inputs=["CH0"]),
        dict(rows=[]),
        dict(csv_text="not a table"),
    ]:
        with pytest.raises(ValueError):
            g.edit("bundle", source=a, target=c, **args)
    removed, _ = g.edit("remove", id=key)
    assert not removed.cables and len(removed.nodes) == 4


def test_declarations():
    g, (a, b, c, d) = setup_graph()
    steps = [
        dict(operation="group", params=dict(name="front", members=[a, b])),
        dict(
            operation="relation",
            params=dict(
                type="synchronized", name="sync", members=[c, d], clock="common", trigger="common"
            ),
        ),
        dict(operation="relation", params=dict(type="manual", name="local", members=[a])),
        dict(operation="bundle", params=dict(source=a, target=c, outputs="OUT", inputs="CH[0:16]")),
    ]
    out, ids = edits(g, "batch", dict(steps=steps), LIBRARY)
    assert not g.cables and out.relations[0].source == "declared"
    assert Layout.model_validate_json(out.model_dump_json()) == out
    assert len(out.relations) == 2 and len(ids) == 4
    for params in [dict(members=[a, b]), dict(members=[c, c]), dict(members=[d, "missing"])]:
        with pytest.raises(ValueError):
            out.edit("group", name="bad", **params)
    with pytest.raises(ValueError):
        out.edit("relation", source="verified", name="x", members=[a, b], type="synchronized")
    with pytest.raises(ValueError):
        edits(g, "batch", dict(steps=steps + [dict(operation="start", params={})]), LIBRARY)
    assert not g.groups
    clean, _ = out.edit("remove", id=a)
    assert not clean.cables and not clean.groups and len(clean.relations) == 1
    clean, _ = clean.edit("remove", id=c)
    assert not clean.relations


def test_new_canvas(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from caen_autodaq.gui import C, W, Window, wiring_ui

    app = W.QApplication.instance() or W.QApplication([])
    w = Window()
    try:
        w.select_root(tmp_path / "lab")
        w.show()
        p = w.canvas
        g, (a, b, c, d) = setup_graph()
        p.commit(g, "wiring")
        key = p.apply("bundle", source=a, target=c, outputs="OUT", inputs="CH[0:16]", logical_start=0)
        assert key and len(p.view.visible) == 1
        p.focus(key)
        wiring_ui.choose(p, "bundle", True)
        assert len(p.view.visible) == 16
        checked = []

        def dialog():
            box = app.activeModalWidget()
            table = box.findChild(W.QTableWidget)
            checked.append(table.rowCount())
            table.item(4, 2).setText("strip4")
            box.findChild(W.QDialogButtonBox).button(W.QDialogButtonBox.Ok).click()

        C.QTimer.singleShot(10, dialog)
        wiring_ui.bundle(p, key)
        assert checked == [16] and p.graph.cables[4].logical == "strip4"
        p.undo()
        assert p.graph.cables[4].logical == "4"
        group = p.apply("group", name="pre", members=[a, b])
        assert group in p.view.cards and a not in p.view.cards
        p.open_bundles.clear()
        other = p.apply("bundle", source=b, target=c, outputs="OUT", inputs="CH[16:32]", logical_start=16)
        assert p.view.wires[key].path().pointAtPercent(0.5) != p.view.wires[other].path().pointAtPercent(
            0.5
        )
        p.undo()
        p.view.cards[group].moveBy(15, 7)
        p.view.finish_move()
        assert p.graph.node(a).x == 15 and p.graph.node(b).y == 307
        p.apply("group", id=group, collapsed=False)
        assert a in p.view.cards
        p.apply("relation", name="DAQ", members=[c, d], type="synchronized", clock="common")
        context = w.dispatch({"action": "core_context"})
        assert not context["cables"] and context["bundles"][0]["count"] == 16
        assert context["relations"][0]["trigger"] == "unknown"
        resp = w.dispatch(dict(action="channel_map", filters=dict(node=c)))
        assert len(resp["rows"]) == 16 and len(resp["port_groups"]["CH"]) == 32
        dest = tmp_path / "layout.json"
        p.write(p.graph, "save", str(dest))
        assert Layout.model_validate(read_json(dest)) == p.graph
        record = w.space.start(p.snapshot(), "wiring only", "inspect")
        data = json.loads((Path(record["directory"]) / "Metadata/channel_map.json").read_text())
        assert data["source"] == "declared" and data["cables"] == p.snapshot()["layout"]["cables"]
        w.space.update(record["id"], "done", state="cancelled")
    finally:
        w.canvas.dirty = False
        w.close()
        app.processEvents()


def test_large_wiring():
    # Static wiring only. No device handles or acquired data.
    nodes = []
    cables = []
    for i in range(64):
        src, dst = f"pre{i}", f"daq{i}"
        nodes.extend(
            [
                dict(id=src, kind="mpr16", name=src, x=0, y=i * 300),
                dict(id=dst, kind="dt5740", name=dst, x=400, y=i * 300),
            ]
        )
        cables.extend(
            dict(
                id=f"line{16 * i + j}",
                source=src,
                target=dst,
                bundle=f"bank{i}",
                output=f"OUT{j + 1}",
                input=f"CH{j}",
                logical=str(16 * i + j),
            )
            for j in range(16)
        )
    graph = Layout(nodes=nodes, cables=cables)
    assert len(graph.cables) == 1024 and not graph.warnings
    assert len(overview(graph)["bundles"]) == 64
    assert mapping(graph, logical="1023")["rows"][0]["input"] == "CH15"
    assert Layout.model_validate_json(graph.model_dump_json()) == graph
