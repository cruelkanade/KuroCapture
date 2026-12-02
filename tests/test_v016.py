"""Regression coverage for release-preview desktop settings."""

from dataclasses import asdict, replace
import ast
import json
import os
from pathlib import Path
import re
import string
import subprocess
import sys

import numpy as np
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QPushButton

from kurocapture.annotation.document import Annotation, Style
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
from kurocapture.i18n import english_catalog, resolve_language, set_language, tr
from kurocapture.platform.input_method import prepare_input_method
from kurocapture.platform import input_method
from kurocapture.preferences import Preferences, PreferencesStore, UI_SCALES
from kurocapture.ui.editor import EditorOverlay
from kurocapture.ui.images import bgr_from_image
from kurocapture.ui.settings import PAGES, SettingsWindow
from kurocapture.ui.theme import current_theme
from kurocapture.ui.tray import AppTray


@pytest.mark.parametrize("locale,language", [("zh_Hans_CN", "zh_CN"), ("zh_CN", "zh_CN"),
                                           ("zh_Hant_TW", "en"), ("it_IT", "en"), ("C", "en")])
def test_system_language_resolution(locale, language):
    assert resolve_language("system", locale) == language
    assert resolve_language("en", locale) == "en"


def test_locale_catalog_has_all_literal_messages_and_placeholders():
    root = Path(__file__).parents[1]/"src/kurocapture"
    catalog = english_catalog()
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "tr"
                    and node.args and isinstance(node.args[0], ast.Constant)
                    and re.search(r"[\u3400-\u9fff]", node.args[0].value)):
                source = node.args[0].value
                assert source in catalog, (path, node.lineno, source)
                fields = {name for _, name, _, _ in string.Formatter().parse(catalog[source]) if name}
                assert fields == {kw.arg for kw in node.keywords}, (path, node.lineno)


def test_input_defaults_and_ibus_backend_leave_explicit_settings_untouched(monkeypatch):
    monkeypatch.setattr(input_method, "_qt_frontend", lambda keys, _env: keys == {"ibus"})
    monkeypatch.setattr(input_method, "_pid", lambda _service: None)
    clean = {}
    assert prepare_input_method("xcb", clean) == "普通键盘 · Qt 默认"
    assert clean == {}
    explicit = {"QT_IM_MODULE": "ibus", "XMODIFIERS": "@im=fcitx"}
    saved = explicit.copy()
    assert prepare_input_method("xcb", explicit) == "IBus · Qt 前端"
    assert explicit == saved
    from_x11 = {"XMODIFIERS": "@im=ibus"}
    assert prepare_input_method("xcb", from_x11) == "IBus · Qt 前端"
    assert from_x11 == {"QT_IM_MODULE": "ibus", "XMODIFIERS": "@im=ibus"}


def test_legacy_and_new_config_keep_language_and_independent_scales(tmp_path):
    path = tmp_path/"settings.json"
    assert PreferencesStore(path).current.language == "system"
    legacy = {"schema": 3, "settings": {"border_color": "#114455", "ocr_language": "eng"}}
    path.write_text(json.dumps(legacy))
    store = PreferencesStore(path)
    assert store.current.language == "zh_CN"
    assert (store.current.settings_scale, store.current.toolbar_scale) == (100, 100)
    store.save({**asdict(store.current), "language": "en", "settings_scale": 75, "toolbar_scale": 200})
    new = PreferencesStore(path).current
    assert (new.language, new.settings_scale, new.toolbar_scale) == ("en", 75, 200)
    assert (new.border_color, new.ocr_language) == ("#114455", "eng")


@pytest.mark.parametrize("scale", UI_SCALES)
def test_settings_scale_keeps_small_window_usable_and_persists_size(qt_app, tmp_path, scale):
    settings = tmp_path/"settings.json"
    state = tmp_path/"size.json"
    store = PreferencesStore(settings)
    window = SettingsWindow(store)
    window.attach_window_state(state)
    baseline = window.font().pointSizeF()
    window.fill(replace(store.current, settings_scale=scale, toolbar_scale=150))
    try:
        assert window.font().pointSizeF() == pytest.approx(baseline*scale/100)
        window.resize(540, 365)
        window.show()
        window.nav.setCurrentRow(PAGES.index("外观"))
        qt_app.processEvents()
        current = window.stack.currentWidget()
        assert current.viewport().height() > 0
        if scale >= 150:
            assert current.verticalScrollBar().maximum() > 0
        assert window.findChild(QPushButton, "settingsSave") is None
        save = window.findChild(QPushButton, "settingsReset")
        assert window.rect().contains(save.mapTo(window, QPoint()), True)
        assert window.controls["toolbar_scale"].currentData() == 150
        window.save()
        expected = window.size()
        window.hide()
    finally:
        window.shutdown()
    reopened = SettingsWindow(PreferencesStore(settings))
    try:
        reopened.attach_window_state(state)
        assert reopened.size() == expected
        assert reopened.controls["settings_scale"].currentData() == scale
        assert reopened.controls["toolbar_scale"].currentData() == 150
    finally:
        reopened.shutdown()


@pytest.mark.parametrize("scale", UI_SCALES)
@pytest.mark.parametrize("dpr", [1.0, 1.25])
def test_toolbar_wrap_without_changing_physical_output(qt_app, scale, dpr):
    w, h = round(520*dpr), round(330*dpr)
    area = PixelRect(-29, 13, w-29, h+13)
    y, x = np.indices((h, w))
    pixels = np.dstack((x % 251, y % 253, (x+y) % 255)).astype(np.uint8)
    pixels.setflags(write=False)
    mapping = DisplayMapping(LogicalRect(0, 0, 520, 330), area, dpr)
    chosen = PixelRect(area.left+25, area.top+40, area.right-25, area.bottom-30)
    options = ("save", "quick", "pin", "ocr", "qr", "scroll", "gif")
    views = []
    try:
        for percent in (100, scale):
            frame = FrozenFrame(area, pixels, CaptureTopology(area, ()))
            overlay = EditorOverlay(frame, mapping, (), options, replace(Preferences(), toolbar_scale=percent))
            views.append(overlay)
            overlay.show()
            overlay.selection.pick(chosen)
            overlay.sync_selection()
            overlay.set_tool("text")
            overlay.document.add(Annotation("line", ((10, 85), (250, 180)), Style(color="#55aabb", width=5)))
            qt_app.processEvents()
            toolbar = overlay.toolbar
            assert overlay.rect().contains(toolbar.geometry())
            assert toolbar.buttons["save"].width() == round(32*percent/100)
            for name in toolbar.buttons:
                assert toolbar.buttons[name].isVisible() or name in toolbar._spill_actions
            assert overlay.selection.rect == chosen
            assert overlay.composed().width() == chosen.width and overlay.composed().height() == chosen.height
        np.testing.assert_array_equal(bgr_from_image(views[1].composed()), bgr_from_image(views[0].composed()))
    finally:
        for overlay in views:
            overlay.dispose()


def test_bilingual_settings_tray_and_dark_popup(qt_app, tmp_path):
    set_language("en", qt_app)
    store = PreferencesStore(tmp_path/"settings.json")
    window = SettingsWindow(store)
    window.fill(replace(store.current, theme="dark", language="en"))
    tray = AppTray(qt_app, lambda _name: None)
    try:
        assert window.windowTitle() == "KuroCapture"
        assert window.nav.item(0).text() == "General"
        assert window.nav.item(2).text() == "Appearance"
        assert tr("保存截图") == "Save screenshot"
        assert any(action.text() == "Settings" for action in tray.menu.actions())
        window.nav.setCurrentRow(PAGES.index("外观"))
        window.show()
        combo = window.controls["theme"]
        combo.showPopup()
        qt_app.processEvents()
        popup = combo.view().window()
        expected = current_theme("dark")
        assert popup.palette().color(QPalette.ColorRole.Base) == QColor(expected.field)
        pixels = popup.grab().toImage()
        mid = pixels.height()//2
        assert pixels.pixelColor(0, mid) == QColor(expected.border)
        assert pixels.pixelColor(pixels.width()-1, mid) == QColor(expected.border)
        assert pixels.pixelColor(1, mid) == QColor(expected.field)
        assert "QComboBoxPrivateContainer" in window.styleSheet()
        combo.hidePopup()
        set_language("zh_CN", qt_app)
        tray.retranslate()
        assert any(action.text() == "设置" for action in tray.menu.actions())
        assert tr("保存截图") == "保存截图"
    finally:
        tray.close()
        window.shutdown()
        set_language("zh_CN", qt_app)


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires X11")
@pytest.mark.parametrize("scale", ["1", "1.25"])
def test_real_own_windows_and_delay(scale):
    probe = Path(__file__).with_name("v016_native_probe.py")
    run = subprocess.run([sys.executable, str(probe)], env={**os.environ, "QT_SCALE_FACTOR": scale},
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires X11")
def test_live_language_switch_preserves_window_state():
    probe = Path(__file__).with_name("v016_native_probe.py")
    run = subprocess.run([sys.executable, str(probe), "--switch"], capture_output=True, text=True, timeout=15)
    assert run.returncode == 0, run.stdout + run.stderr
