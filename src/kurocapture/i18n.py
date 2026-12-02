"""Translate application UI and Qt-provided widget labels."""

import json
from functools import lru_cache
from pathlib import Path

_current = "zh_CN"


def resolve_language(preference, system=None):
    if preference in ("zh_CN", "en"):
        return preference
    if system is None:
        from PySide6.QtCore import QLocale

        system = QLocale.system().name()
    code = system.replace("-", "_").lower().split("_")
    return "zh_CN" if code[0] == "zh" and not set(code[1:]) & {"tw", "hk", "mo", "hant"} else "en"


def set_language(preference, app=None):
    global _current
    requested = resolve_language(preference)
    changed = requested != _current
    _current = requested
    if app is not None and getattr(app, "_native_language", None) != requested:
        if translator := getattr(app, "_native_translator", None):
            app.removeTranslator(translator)
            translator.deleteLater()
        app._native_translator = None
        app._native_language = requested
        if requested == "zh_CN":
            from PySide6.QtCore import QLibraryInfo, QTranslator

            translator = QTranslator(app)
            directory = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
            if translator.load("qtbase_zh_CN", directory):
                app.installTranslator(translator)
                app._native_translator = translator
            else:
                translator.deleteLater()
    return changed


@lru_cache(maxsize=1)
def english_catalog():
    return json.loads((Path(__file__).with_name("locales") / "en.json").read_text(encoding="utf-8"))


def tr(source, **values):
    message = english_catalog().get(source, source) if _current == "en" else source
    return message.format(**values) if values else message
