"""Read-only snapshot of the experiment. Render all experiment text literally."""

from html import escape

from .i18n import experiment_name, status_text, ui_text


def view(data):
    def text(v):
        return escape(str(v)) if v else "—"

    def group(title, rows):
        if not rows:
            return ""
        table = [
            f'<p style="margin-top:18px;margin-bottom:6px;color:#56677d"><b>{text(title)}</b></p>',
            '<table width="100%" cellspacing="0" cellpadding="5">',
        ]
        for i, (left, right) in enumerate(rows):
            bg = "#f2f5f9" if not i % 2 else "#ffffff"
            table.append(
                f'<tr bgcolor="{bg}"><td width="25%" style="color:#56677d">{text(left)}</td><td>{text(right)}</td></tr>'
            )
        table.append("</table>")
        return "".join(table)

    parts = [
        f'<p style="font-size:17px;margin-bottom:5px"><b>{text(experiment_name(data["name"]))}</b></p>',
        f'<p style="color:#174db3;margin-top:3px">{text(message(data["check_first"]))}</p>',
    ]
    plan = [(ui_text("目标"), data["goal"])]
    if data["run_id"]:
        plan.extend([(ui_text("运行"), data["run_id"]), (ui_text("最近进度"), data["message"])])
        if data["next_step"]:
            plan.append((ui_text("待办"), data["next_step"]))
    for key, label in (
        ("valid_event", ui_text("有效事件")),
        ("limits", ui_text("设备限制")),
        ("stop", ui_text("停止条件")),
    ):
        if data["context"].get(key):
            plan.append((label, data["context"][key]))
    if data["requirements"]:
        from .i18n import criteria as describe

        plan.append((ui_text("研究验收"), describe(data["requirements"])))
    if data["goal"] or len(plan) > 1:
        parts.append(group(ui_text("计划"), plan))
    if data.get("conditions"):
        parts.append(group(ui_text("记录中的条件"), list(data["conditions"].items())))
    if cp := data.get("checkpoint"):
        parts.append(
            group(
                ui_text("最近交接"),
                [(ui_text("摘要"), cp["summary"]), *[(ui_text("待核对"), s) for s in cp["pending"]]],
            )
        )
    categories = {
        "service": ui_text("设备服务"),
        "activity": ui_text("正在执行"),
        "interrupted": ui_text("记录"),
        "paused": ui_text("计划"),
        "wiring": ui_text("接线"),
        "instrument": ui_text("仪器"),
        "parameters": ui_text("仪器参数"),
        "context": ui_text("实验信息"),
        "evidence": ui_text("原始数据"),
        "acceptance": ui_text("研究验收"),
    }
    parts.append(
        group(
            ui_text("待核对"),
            [
                (categories.get(v["category"], ui_text("提示")), message(v["message"]))
                for v in data["concerns"]
            ],
        )
    )
    labels = {
        "match": ui_text("记录一致"),
        "mismatch": ui_text("现场不符"),
        "unchecked": ui_text("未核对"),
    }
    parts.append(
        group(
            ui_text("接线\u3000") + str(data["connection_count"]),
            [(labels.get(c["observation"]), c["route"]) for c in data["connections"]],
        )
    )
    parts.append(
        group(
            ui_text("模块\u3000") + str(data["device_count"]),
            [(status_text(d["status"]), d["name"]) for d in data["devices"]],
        )
    )
    if any(
        data[count] > len(data[rows])
        for count, rows in [
            ("device_count", "devices"),
            ("connection_count", "connections"),
            ("concerns_total", "concerns"),
        ]
    ):
        parts.append(ui_text("<p>已截取部分条目，完整信息请查看画布。</p>"))
    parts.append(f'<p style="color:#52637a">{text(ui_text(data["permission"]))}</p>')
    return "".join(parts)


def message(value):
    from .i18n import LANG

    if LANG != "en":
        return value
    if value.startswith("核实待办与所需条件 · "):
        return ui_text("核实待办与所需条件 · ") + value.split(" · ", 1)[1]
    if value.startswith("待补充 · "):
        return ui_text("待补充 · ") + ", ".join(ui_text(s) for s in value.split(" · ", 1)[1].split("、"))
    if value.startswith("画布有 ") and value.endswith(" 条提示，请核对端口与接线"):
        return "Check ports and cables. Wiring warnings: " + value.split(" ")[1]
    if value.startswith("有 ") and value.endswith(" 项仪器参数待填写"):
        return "Missing instrument parameters: " + value.split(" ")[1]
    if " · " in value:
        name, status = value.rsplit(" · ", 1)
        return name + " · " + ui_text(status)
    return ui_text(value)
