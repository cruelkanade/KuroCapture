"""Integration checks for the native artwork and preference controls."""
from dataclasses import replace

from PySide6.QtSvg import QSvgRenderer
from PySide6.QtTest import QTest

from kurocapture.identity import ASSETS
from kurocapture.preferences import PreferencesStore
from kurocapture.ui.settings import PAGES, SettingsWindow
from kurocapture.ui.sky import TABS
from kurocapture.ui.toolbar import TOOLS


def test_all_action_and_category_svgs(qt_app):
    for name in set(TABS) | set(TOOLS) | {"radio-on", "radio-off"}:
        assert QSvgRenderer(str(ASSETS / f"sky-{name}.svg")).isValid(), name


def test_visual_inputs_round_trip(qt_app, tmp_path):
    store = PreferencesStore(tmp_path/"settings.json")
    window = SettingsWindow(store)
    try:
        window.nav.setCurrentRow(2)
        window.show()
        qt_app.processEvents()
        window.choices["theme"].buttons[2].click()
        window.choices["magnifier"].buttons[1].click()
        window.sliders["mask_opacity"].setValue(39)
        window.swatch_rows["border_color"][1].click()
        QTest.qWait(430)
        saved = PreferencesStore(store.path).current
        assert (saved.theme, saved.magnifier, saved.mask_opacity, saved.border_color) == (
            "dark", False, 39, "#ff535d")
        window.fill(replace(saved, magnifier=True, mask_opacity=72, theme="light", border_color="#36d995"))
        assert window.choices["magnifier"].buttons[0].isChecked()
        assert window.choices["theme"].buttons[1].isChecked()
        assert window.sliders["mask_opacity"].value() == 72
        assert window.swatch_rows["border_color"][3].selected
        assert not window._dirty
        window.brand.close_button.click()
        assert not window.isVisible()
    finally:
        window.shutdown()


def test_pen_presets_and_collapsed_groups(qt_app):
    import numpy as np
    from kurocapture.capture.grab import CaptureTopology, FrozenFrame
    from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
    from kurocapture.preferences import Preferences
    from kurocapture.ui.editor import EditorOverlay

    area = PixelRect(0, 0, 440, 300)
    mapping = DisplayMapping(LogicalRect(0, 0, 440, 300), area, 1)
    frame = FrozenFrame(area, np.zeros((300, 440, 3), np.uint8), CaptureTopology(area, ()))
    view = EditorOverlay(frame, mapping, (), ("save", "quick", "pin", "ocr", "qr", "scroll", "gif"),
                         Preferences(toolbar_scale=200))
    try:
        view.show()
        view.selection.pick(PixelRect(15, 15, 420, 190))
        view.sync_selection()
        view.toolbar.buttons["privacy"].click()
        assert view.tool == "mosaic" and view.toolbar.style().mode == "brush"
        assert not view.toolbar.diameter.isHidden()
        view.set_tool("solid")
        assert view.toolbar.style().mode == "rectangle"
        view.set_tool("pen")
        bar = view.toolbar
        bar.width_buttons[-1].click()
        assert bar.style().width == 8
        bar.swatches["#24b880"].click()
        assert bar.style().color == "#24b880"
        assert set(bar._spill_actions).intersection(bar._active_member)
        bar._sync_overflow()
        assert all(not a.icon().isNull() for a in bar._spill_actions.values())
    finally:
        view.dispose()


def test_delay_field_and_sidebar_pages(qt_app, tmp_path):
    from PySide6.QtWidgets import QLineEdit

    window = SettingsWindow(PreferencesStore(tmp_path/"settings.json"))
    try:
        window.show()
        window.nav.setCurrentRow(PAGES.index("快捷键"))
        qt_app.processEvents()
        field = window.controls["global_delay"]
        assert field.isVisible() and field.findChild(QLineEdit).text() == "F3"
        assert window.controls["mosaic_mode"].currentData() == "brush"
        assert PAGES[-4:] == ("长截图", "诊断", "GIF", "关于")
        assert TABS[-4:] == ("scroll", "diagnose", "gif", "about")
        for page, child in (("长截图", window.controls["scroll_interval"]), ("诊断", window.tray_note),
                            ("GIF", window.gif_note), ("关于", window.logo)):
            window.nav.setCurrentRow(PAGES.index(page))
            assert window.stack.currentWidget().isAncestorOf(child)
    finally:
        window.shutdown()
