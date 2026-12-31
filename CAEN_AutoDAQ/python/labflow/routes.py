"""Bounded, read-only traversal of declared cables. No assumed internal routing."""

from collections import defaultdict, deque
from graphlib import CycleError, TopologicalSorter

from .topology import Layout

SUPPORT = {"power", "trigger", "clock", "data"}


def connections(graph):
    warnings = graph.warnings
    result = []
    for w in graph.cables:
        a = graph.port(w.source, w.output)
        b = graph.port(w.target, w.input)
        result.append(
            dict(
                **w.model_dump(),
                signals=[a.signal, b.signal],
                directions=[a.direction, b.direction],
                warnings=warnings.get(w.id, []),
            )
        )
    return result


def describe_path(snapshot, node, port, direction="upstream"):
    """Follow declared arrow directions. Adjacent connections stay visible even on mismatches."""
    if direction not in ("upstream", "downstream"):
        raise ValueError("请选择 upstream 或 downstream")
    graph = Layout.model_validate(snapshot["layout"])
    first = graph.port(node, port)
    upstream = direction == "upstream"
    here, pin, there = ("target", "input", "source") if upstream else ("source", "output", "target")
    edges = connections(graph)
    adjacent = defaultdict(list)
    for edge in edges:
        adjacent[edge[here]].append(edge)
    reachable = {node: 0}
    queue = deque([node])
    selected = []
    traversed = set()
    ambiguities = []
    topology = TopologicalSorter()
    while queue:
        current = queue.popleft()
        options = []
        for edge in adjacent[current]:
            if current == node and edge[pin] != port:
                continue
            # Auxiliary inputs must not become inferred analog sources.
            near = edge["signals"][1 if upstream else 0]
            if current != node and (near in SUPPORT or first.signal in SUPPORT) and near != first.signal:
                continue
            options.append(edge["id"])
            other = edge[there]
            topology.add(current, other)
            selected.append(dict(edge, hop=reachable[current] + 1))
            traversed.add(edge["id"])
            if other not in reachable:
                reachable[other] = reachable[current] + 1
                queue.append(other)
        if len(options) > 1:
            ambiguities.append(dict(node=current, cables=options))
    cycle = []
    try:
        topology.prepare()
    except CycleError as exc:
        cycle = exc.args[1]
    branches = []
    for e in edges:
        if e["id"] in traversed:
            continue
        if e["source"] not in reachable and e["target"] not in reachable:
            continue
        same = (e["source"], e["output"]) == (node, port) or (e["target"], e["input"]) == (node, port)
        category = (
            "opposite_direction"
            if same
            else "auxiliary"
            if SUPPORT.intersection(e["signals"])
            else "adjacent"
        )
        branches.append(dict(e, category=category))
    modules = []
    pending = []
    for key in reachable:
        obj = graph.node(key)
        model = graph.catalog[obj.kind]
        binding = snapshot.get("bindings", {}).get(key, {})
        parameters = []
        for field in model.parameters:
            parameters.append(
                dict(
                    key=field.key,
                    label=field.label,
                    value=obj.values.get(field.key),
                    unit=field.unit,
                    required=field.required,
                )
            )
            if field.required and field.key not in obj.values:
                pending.append(dict(node=key, reason="missing_parameter", key=field.key))
        if model.role and model.actions and not binding.get("device"):
            pending.append(dict(node=key, reason="check_binding"))
        modules.append(
            dict(
                node=key,
                name=obj.name,
                kind=obj.kind,
                note=obj.note,
                adapter=model.adapter,
                interface=model.role,
                driver=model.driver,
                binding=binding,
                parameters=parameters,
                unknowns=model.unknowns,
            )
        )
    if not selected:
        pending.append(dict(node=node, port=port, reason="no_cable_in_requested_direction"))
    return dict(
        revision=snapshot.get("revision", graph.revision),
        experiment_id=snapshot.get("workspace", {}).get("experiment", {}).get("id"),
        node=node,
        port=port,
        direction=direction,
        signal=first.signal,
        cables=selected,
        adjacent=branches,
        modules=modules,
        branch_points=ambiguities,
        cycle=cycle,
        checks=pending,
        physical_wiring_verified=False,
        note="按声明方向追踪，设备内端口关系、工作模式与真实接线需另行核实。分支均为候选，不能推断哪路信号已启用。",
    )
