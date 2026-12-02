"""Atomic settings updates and footer layout under repeated autosave."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox, QPushButton

from kurocapture.i18n import set_language
from kurocapture.preferences import Preferences, PreferencesStore, UI_SCALES
from kurocapture.ui.settings import SettingsWindow


def test_autosave_debounces_and_protects_invalid_input(qt_app, tmp_path, monkeypatch):
    store = PreferencesStore(tmp_path/"settings.json")
    window = SettingsWindow(store)
    writes = []
    original = store.save

    def track(values):
        writes.append(values["border_color"])
        return original(values)

    monkeypatch.setattr(store, "save", track)
    try:
        border = window.controls["border_color"]
        for text in ("#a", "#a2b", "#a2b6dd"):
            border.setText(text)
            QTest.qWait(20)
        assert not writes
        QTest.qWait(390)
        assert writes == ["#a2b6dd"]
        border.setText("#invalid")
        window.controls["handles"].setChecked(False)
        QTest.qWait(40)
        assert store.current.border_color == "#a2b6dd" and not store.current.handles
        assert window.status.message
        border.setText("#124577")
        window.close()
        assert PreferencesStore(store.path).current.border_color == "#124577"
    finally:
        window.shutdown()


def test_write_failure_is_reported_and_valid_settings_survive(qt_app, tmp_path, monkeypatch):
    store = PreferencesStore(tmp_path/"settings.json")
    window = SettingsWindow(store)
    window.show()
    original = store.save

    def fail(_values):
        raise OSError("test read-only")

    try:
        monkeypatch.setattr(store, "save", fail)
        window.controls["handles"].setChecked(False)
        QTest.qWait(20)
        assert window.status.message == "test read-only"
        assert store.current.handles
        window.close()
        assert window.isVisible()
        monkeypatch.setattr(store, "save", original)
        window.close()
        assert not window.isVisible() and not PreferencesStore(store.path).current.handles
    finally:
        window.shutdown()


def test_storage_and_reset_require_explicit_confirmation(qt_app, tmp_path, monkeypatch):
    store = PreferencesStore(tmp_path/"settings.json")
    window = SettingsWindow(store)
    answers = iter([QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes,
                    QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes])
    monkeypatch.setattr(QMessageBox, "question", lambda *args: next(answers))
    entry = window.controls["save_directory"]
    try:
        for expected in ("", str(tmp_path)):
            entry.setText(str(tmp_path))
            entry.editingFinished.emit()
            QTest.qWait(20)
            assert store.current.save_directory == expected
        window.restore_defaults()
        assert store.current.save_directory == str(tmp_path)
        window.restore_defaults()
        assert store.current == Preferences()
    finally:
        window.shutdown()


@pytest.mark.parametrize("scale", UI_SCALES)
@pytest.mark.parametrize("language,theme", [("zh_CN", "light"), ("en", "dark")])
def test_footer_stays_aligned_and_visible(qt_app, tmp_path, scale, language, theme):
    set_language(language, qt_app)
    window = SettingsWindow(PreferencesStore(tmp_path/"settings.json"))
    try:
        window.fill(replace(Preferences(), language=language, theme=theme, settings_scale=scale))
        window.resize(360, 280)
        window.show()
        qt_app.processEvents()
        button = window.findChild(QPushButton, "settingsReset")
        assert window.findChild(QPushButton, "settingsSave") is None
        parent = button.parentWidget()
        baseline = parent.geometry()
        window.show_saved()
        qt_app.processEvents()
        assert window.status.text() and parent.geometry() == baseline
        button_rect = QRect(button.mapTo(window, QPoint()), button.size())
        assert window.rect().contains(button_rect)
        window._clear_saved()
        qt_app.processEvents()
        assert parent.geometry() == baseline
    finally:
        window.shutdown()
        set_language("zh_CN", qt_app)
