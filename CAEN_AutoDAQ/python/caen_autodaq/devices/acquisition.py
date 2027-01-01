"""Qt-free acquisition commands. The service owns hardware and validates writes."""


def execute(session, message, *, supervised=False, approve=None, topology=None, local=False):
    action = message["action"]
    if action == "status":
        return session.status()
    if action == "board":
        return session.require().info()
    if action == "configuration":
        return session.refresh()["configuration"]
    if action == "connect":
        return session.connect(int(message["usb"]))
    if action not in ("disconnect", "start", "stop", "configure"):
        raise ValueError("unknown action")
    if local and action == "stop":
        return session.stop()
    if not supervised and not (local and action == "disconnect"):
        raise PermissionError("请先选择监督模式")
    state = session.status()
    if not state["connected"]:
        raise RuntimeError("未连接")
    serial = state["board"]["serial"]
    plan = dict(message)
    if action != "stop":
        config = session.refresh()["configuration"]
        if action == "configure":
            previous = config.get(f"g{plan['group']}_threshold")
            if previous is None:
                raise ValueError("不支持写入此组")
            plan["previous"] = previous
    if approve is None or approve(serial, plan) is not True:
        raise PermissionError("操作已取消")
    current = session.status()
    if not current["connected"] or current["board"]["serial"] != serial:
        raise PermissionError("设备绑定失效")
    if action == "stop":
        return session.stop()
    if action == "disconnect":
        session.close()
        return session.status()
    if session.expected != config:
        raise PermissionError("配置已变化，请重新确认")
    session.supervised = True
    try:
        if action == "start":
            return session.start(
                int(plan["seconds"]),
                serial,
                target_events=plan.get("target_events"),
                idle_timeout_s=plan.get("idle_timeout_s"),
                topology=topology,
            )
        return session.threshold(int(plan["group"]), int(plan["threshold"]), serial)
    finally:
        session.supervised = False
