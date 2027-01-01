"""Legacy CAEN USB acquisition and WaveDAQ shared session."""

from pathlib import Path


def backend():
    from caen_autodaq.experiments import Session

    return Session()


def enumerate_usb(indices):
    from caen_autodaq.experiments import enumerate_usb

    return enumerate_usb(indices)


def attach(stack, b, p):
    usb = int(p.connection.address)
    if not b.state["connected"]:
        b.connect(usb)
        stack.callback(b.close)
    if b.state["usb"] != usb:
        raise ValueError("Wrong USB device")


def identity(dev, p):
    return dev.status()["board"]


def settings(dev, p, info):
    if dev.state["active"]:
        raise RuntimeError("Use live data during capture")
    if dev.require().info() != info:
        raise RuntimeError("Board identity changed")
    return dev.refresh()["configuration"]


def command(b, action, kw, confirm):
    if action == "connect":
        usb = kw["usb"]
        if b.state["connected"] and b.state["usb"] == usb:
            return b.status()
        return b.connect(usb)
    elif action == "redecode":
        from caen_autodaq.experiments.replay import redecode

        b.root = Path(kw["root"]).resolve()
        return redecode(b, kw["path"])
    elif action == "configuration":
        return b.refresh()
    elif action == "board":
        return b.require().info()
    elif action in ("threshold", "start"):
        if kw.pop("expected", None) != b.status().get("configuration"):
            raise RuntimeError("配置已变化，请重新确认")
        if not confirm or not confirm(
            dict(
                action=action,
                serial=b.state["board"]["serial"],
                configuration=b.state["configuration"],
            )
        ):
            raise PermissionError("缺少确认或设备配置已变化")
        b.root = Path(kw.pop("root")).resolve()
        b.supervised = True
        try:
            result = (b.start if action == "start" else b.threshold)(**kw)
        finally:
            b.supervised = False
    else:
        raise ValueError("未知操作")
    return result


def _key(action, params):
    field = action.removeprefix("set_")
    return f"g{params['group']}_{field}" if "group" in params else field


def action_snapshot(dev, p, info, action, params):
    if dev.state["active"] or dev.state.get("needs_reconnect") or info["firmware"] != "non-DPP":
        raise PermissionError("Reconnect idle standard firmware")
    return dev.refresh()["configuration"]


def execute(dev, p, action, params, folder, cancel):
    key = _key(action, params)
    if cancel.is_set():
        raise InterruptedError()
    with dev._mutex:
        dev._idle()
        board = dev.require()
        before = dev.state["configuration"]
        if before != board.configuration():
            raise RuntimeError("Device changed")
        try:
            board.set_acquisition(
                key, params.get("group", 0), params["value"], int(p.serial), before[key]
            )
        except Exception:
            dev._state["needs_reconnect"] = True
            raise
    return {key: params["value"]}


def verify(action, params, before, observed):
    return observed == dict(before, **{_key(action, params): params["value"]})
