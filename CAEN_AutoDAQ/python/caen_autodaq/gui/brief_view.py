"""Read-only snapshot of the experiment. Render all experiment text literally."""

from html import escape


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
        f'<p style="font-size:17px;margin-bottom:5px"><b>{text(data["name"])}</b></p>',
        f'<p style="color:#174db3;margin-top:3px">{text(data["check_first"])}</p>',
    ]
    plan = [("目标", data["goal"])]
    if data["run_id"]:
        plan.extend([("运行", data["run_id"]), ("最近进度", data["message"])])
        if data["next_step"]:
            plan.append(("待办", data["next_step"]))
    for key, label in (("valid_event", "有效事件"), ("limits", "设备限制"), ("stop", "停止条件")):
        if data["context"].get(key):
            plan.append((label, data["context"][key]))
    if data["requirements"]:
        from labflow.acceptance import describe

        plan.append(("研究验收", describe(data["requirements"])))
    if data["goal"] or len(plan) > 1:
        parts.append(group("计划", plan))
    if data.get("conditions"):
        parts.append(group("记录中的条件", list(data["conditions"].items())))
    if cp := data.get("checkpoint"):
        parts.append(
            group("最近交接", [("摘要", cp["summary"]), *[("待核对", s) for s in cp["pending"]]])
        )
    categories = {
        "service": "设备服务",
        "activity": "正在执行",
        "interrupted": "记录",
        "paused": "计划",
        "wiring": "接线",
        "instrument": "仪器",
        "parameters": "仪器参数",
        "context": "实验信息",
        "evidence": "原始数据",
        "acceptance": "研究验收",
    }
    parts.append(
        group("待核对", [(categories.get(v["category"], "提示"), v["message"]) for v in data["concerns"]])
    )
    labels = {"match": "记录一致", "mismatch": "现场不符", "unchecked": "未核对"}
    parts.append(
        group(
            "接线　" + str(data["connection_count"]),
            [(labels.get(c["observation"]), c["route"]) for c in data["connections"]],
        )
    )
    parts.append(
        group("模块　" + str(data["device_count"]), [(d["status"], d["name"]) for d in data["devices"]])
    )
    if any(
        data[count] > len(data[rows])
        for count, rows in [
            ("device_count", "devices"),
            ("connection_count", "connections"),
            ("concerns_total", "concerns"),
        ]
    ):
        parts.append("<p>已截取部分条目，完整信息请查看画布。</p>")
    parts.append(f'<p style="color:#52637a">{text(data["permission"])}</p>')
    return "".join(parts)
