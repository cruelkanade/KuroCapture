import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QColorDialog, QPushButton

from kurocapture.annotation.document import Annotation, Style
from kurocapture.platform import input_method as ime
from kurocapture.preferences import DEFAULT_ACCENT, PreferencesStore
from kurocapture.ui.settings import PAGES, SettingsWindow
from kurocapture.ui.theme import contrast, current_theme
from test_output import redacted


@pytest.mark.parametrize("requested,native,portal,expected", [
    ("fcitx", True, 27, "原生前端"),
    ("fcitx", False, 27, "Portal 接口"),
    ("fcitx", False, 88, "缺少"),
    ("fcitx", False, None, "缺少"),
    ("compose", False, 27, "当前 Qt 会话"),
])
def test_fcitx_frontend_only_falls_back_to_the_same_fcitx_process(monkeypatch, requested, native, portal, expected):
    def frontend(keys, _env):
        return "ibus" in keys or native

    monkeypatch.setattr(ime, "_qt_frontend", frontend)
    monkeypatch.setattr(ime, "_pid", lambda service: 27 if service == ime.FCITX else portal)
    env = {"QT_IM_MODULE": requested, "XMODIFIERS": "@im=fcitx"}
    result = ime.prepare_input_method("xcb", env)
    assert expected in result
    assert env["XMODIFIERS"] == "@im=fcitx"
    if expected == "Portal 接口":
        assert env["QT_IM_MODULE"] == "ibus" and env["IBUS_USE_PORTAL"] == "1"
    else:
        assert env["QT_IM_MODULE"] == requested and "IBUS_USE_PORTAL" not in env


def test_fcitx_does_not_override_an_explicit_qt_module_list(monkeypatch):
    def unexpected(*_args):
        pytest.fail("Explicit Qt frontend order should win")

    monkeypatch.setattr(ime, "_qt_frontend", unexpected)
    env = {"QT_IM_MODULE": "fcitx", "QT_IM_MODULES": "fcitx;compose"}
    ime.prepare_input_method("xcb", env)
    assert env == {"QT_IM_MODULE": "fcitx", "QT_IM_MODULES": "fcitx;compose"}


def test_fcitx_qt_environment_only_changes_during_initialization(monkeypatch):
    monkeypatch.setenv("QT_IM_MODULE", "fcitx")
    monkeypatch.delenv("QT_IM_MODULES", raising=False)
    monkeypatch.delenv("IBUS_USE_PORTAL", raising=False)
    monkeypatch.setattr(ime, "_qt_frontend", lambda keys, _env: "ibus" in keys)
    monkeypatch.setattr(ime, "_pid", lambda _service: 27)
    with ime.input_method_environment("xcb") as label:
        assert "Portal" in label
        assert os.environ["QT_IM_MODULE"] == "ibus" and os.environ["IBUS_USE_PORTAL"] == "1"
    assert os.environ["QT_IM_MODULE"] == "fcitx" and "IBUS_USE_PORTAL" not in os.environ


@pytest.mark.parametrize("mode", ["light", "dark", "system"])
@pytest.mark.parametrize("accent", [DEFAULT_ACCENT, "#000000", "#ffffff", "#ff0000", "#00ff00", "#0000ff"])
def test_accent_contrast_and_independent_capture_outline(qt_app, mode, accent):
    palette = current_theme(mode, accent)
    assert palette.accent == accent
    assert contrast(palette.ink, palette.active) >= 4.5
    assert contrast(palette.accent_ink, palette.accent) >= 4.5
    assert contrast(palette.accent_edge, palette.field) >= 3
    assert contrast(palette.accent_edge, palette.panel) >= 3
    assert palette.selection_accent == current_theme(mode, DEFAULT_ACCENT).selection_accent


def test_accent_settings_preview_presets_picker_and_persistence(qt_app, tmp_path):
    path = tmp_path/"settings.json"
    path.write_text(json.dumps({"schema": 3, "settings": {
        "border_color": "#114455", "annotation_color": "#991111", "theme": "light"}}))
    store = PreferencesStore(path)
    assert store.current.accent_color == DEFAULT_ACCENT
    window = SettingsWindow(store)
    window.nav.setCurrentRow(PAGES.index("外观"))
    window.show()
    entry = window.controls["accent_color"]
    try:
        index = window.accent_presets.findData("#7cabe4")
        assert index > 0
        window.accent_presets.activated.emit(index)
        assert window.preview.values["accent_color"] == "#7cabe4"
        assert current_theme("light", "#7cabe4").active in window.styleSheet()
        assert store.current.accent_color == DEFAULT_ACCENT

        entry.setText("#A05AA0")
        assert window.accent_presets.currentIndex() == 0
        button = next(b for b in entry.parentWidget().findChildren(QPushButton) if b.text() == "选色")
        observed = []

        def observe():
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, QColorDialog):
                dialog.setCurrentColor(QColor("#445577"))
                observed.append(window.preview.values["accent_color"])
                dialog.reject()

        QTimer.singleShot(0, observe)
        button.click()
        assert observed == ["#445577"] and entry.text() == "#A05AA0"
        window.save()
        persisted = PreferencesStore(path).current
        assert persisted.accent_color == "#a05aa0"
        assert (persisted.border_color, persisted.annotation_color) == ("#114455", "#991111")

        reset = next(b for b in window.findChildren(QPushButton) if b.text() == "恢复默认强调色")
        reset.click()
        assert entry.text() == DEFAULT_ACCENT and window.controls["border_color"].text() == "#114455"
        window.save()
        assert PreferencesStore(path).current.accent_color == DEFAULT_ACCENT
    finally:
        window.shutdown()


def test_save_unmaps_every_overlay_and_restores_same_session_on_cancel(qt_app, monkeypatch):
    from kurocapture.capture import controller as capture

    controller, view = redacted(qt_app)
    peer = controller.make_overlay(view.mapping, ())
    controller.overlays.append(peer)
    view.show()
    peer.show()

    def cancel(chooser_owner):
        assert chooser_owner is view
        assert not view.isVisible() and not peer.isVisible()
        return None

    monkeypatch.setattr(capture, "choose_destination", cancel)
    try:
        before = (view.selection.rect, view.document.items)
        controller._output(view, "save")
        assert controller.state == capture.State.EDITING
        assert view.isVisible() and peer.isVisible()
        assert (view.selection.rect, view.document.items) == before
    finally:
        controller.close(wait=True)


def test_save_button_commits_inline_text_without_changing_quick_output(qt_app):
    controller, view = redacted(qt_app)
    observed = []
    view.action.connect(observed.append)
    view.show()
    view._text_editor(Annotation("text", ((16, 16),), Style(), "test text"))
    try:
        view.request_output("quick")
        view.confirm()
        assert not observed and view._dialog is not None
        view.toolbar.buttons["save"].click()
        assert observed == ["save"] and view._dialog is None
        assert view.document.items[-1].text == "test text"
    finally:
        controller.close(wait=True)


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires native X11")
def test_real_save_button_and_ctrl_s_dialog():
    probe = Path(__file__).with_name("desktop_fixes_probe.py")
    run = subprocess.run([sys.executable, str(probe)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
