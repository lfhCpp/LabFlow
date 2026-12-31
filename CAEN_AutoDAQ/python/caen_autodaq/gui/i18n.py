"""Display language selected once per desktop process, independent of experiment files."""

import os

from labflow.topology import read_json
from labflow.workspace import save, settings

from .english import EN


def language():
    code = os.getenv("LABFLOW_LANG")
    if not code:
        try:
            code = read_json(settings().with_name("Language.json")).get("language")
        except (OSError, ValueError, AttributeError):
            pass
    return "en" if code == "en" else "zh"


LANG = language()


def ui_text(source):
    return EN.get(source, source) if LANG == "en" else source


def save_language(code):
    if code not in ("zh", "en"):
        raise ValueError("Expected zh or en")
    path = settings().with_name("Language.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    save(path, {"language": code})


def select_language(host):
    from PySide6 import QtWidgets as W

    labels = ["简体中文", "English"]
    value, ok = W.QInputDialog.getItem(
        host, "Language / 语言", "Language / 语言", labels, int(LANG == "en"), False
    )
    if ok:
        try:
            save_language(("zh", "en")[labels.index(value)])
        except OSError as exc:
            W.QMessageBox.warning(host, "Language / 语言", str(exc))
            return
        W.QMessageBox.information(
            host, "Language / 语言", "重启 LabFlow 后生效。\nRestart LabFlow to apply the change."
        )


def install_qt(app):
    from PySide6 import QtCore as C

    if LANG == "zh":
        translator = C.QTranslator(app)
        if translator.load("qtbase_zh_CN", C.QLibraryInfo.path(C.QLibraryInfo.TranslationsPath)):
            app.installTranslator(translator)


def verification_text(level):
    return {
        "manual_verified": ui_text("手册已验证"),
        "family_pending": ui_text("系列兼容待实测"),
        "hardware_verified": ui_text("实机已验证"),
    }.get(level, "")


def model_text(model, value):
    """Only translate factory definitions, never reinterpret imported labels."""
    from labflow.software import BUILTINS
    from labflow.topology import LIBRARY

    if model.id and model in (LIBRARY.get(model.id), BUILTINS.get(model.id)):
        return ui_text(value)
    return value


def node_name(node, model):
    return model_text(model, node.name) if node.name == model.name else node.name


def experiment_name(name):
    return ui_text(name) if name == "未命名实验" else name


def status_text(value):
    if LANG == "en" and value.startswith("采集中 "):
        return EN["采集中 {}"].format(value.split(" ", 1)[1])
    return ui_text(value)


def warning_text(value):
    if LANG == "en":
        return (
            value.replace(
                "MPR-16 偏压上限 ±400 V，请核对探测器限值与极性",
                "MPR-16 bias limit ±400 V. Check detector limits and polarity.",
            )
            .replace("信号类型不匹配 ", "Signal mismatch: ")
            .replace(" 多线占用", " has multiple wires")
        )
    return value


def criteria(req):
    from labflow.acceptance import describe

    if LANG == "zh":
        return describe(req)
    mode = {
        "holdout": "holdout",
        "replicate": "holdout and frozen replication",
        "separate_archive": "holdout and frozen replication on a separate archive",
    }[req["verification"]]
    interval = ", difference interval required" if req["require_interval"] else ""
    return f"CH {req['channel']} / {req['trace']} · {mode} · at least {req['min_valid']:,} valid events per segment and {req['min_roi_entries']:,} peak counts per spectrum{interval}"
