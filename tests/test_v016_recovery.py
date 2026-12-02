"""Regression coverage for UI scale, display seams and capture recovery."""

import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtTest import QTest

from kurocapture.capture import controller as capture_module
from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.geometry import DisplayLayout, DisplayMapping, LogicalRect, PixelRect
from kurocapture.i18n import set_language
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.ui.editor import EditorOverlay

NATIVE = os.environ.get("KUROCAPTURE_TEST_X11") == "1"
PROBE = Path(__file__).with_name("v016_multiscreen_probe.py")


@pytest.mark.parametrize("language,theme", [("zh_CN", "light"), ("en", "dark")])
@pytest.mark.parametrize("width,height", [(426, 264), (773, 377)])
def test_rescale_layout_with_reopened_preferences(qt_app, tmp_path, language, theme, width, height):
    set_language(language, qt_app)
    dpr = 1.25
    area = PixelRect(0, 0, round(width*dpr), round(height*dpr))
    mapping = DisplayMapping(LogicalRect(0, 0, width, height), area, dpr)
    pixels = np.zeros((area.height, area.width, 3), np.uint8)
    frame = FrozenFrame(area, pixels, CaptureTopology(area, ()))
    region = PixelRect(area.right-108, area.bottom-98, area.right-16, area.bottom-12)
    path = tmp_path/"settings.json"
    initial = {"theme": theme, "settings_scale": 150, "toolbar_scale": 100, "language": language}
    PreferencesStore(path).save(initial)
    options = ("save", "quick", "pin", "ocr", "qr", "scroll", "gif")

    def build(preferences):
        view = EditorOverlay(frame, mapping, (), options, preferences)
        view.show()
        view.selection.pick(region)
        view.sync_selection()
        view.set_tool("text")
        return view

    def check(view, scale):
        qt_app.processEvents()
        toolbar = view.toolbar
        assert view.rect().contains(toolbar.geometry())
        assert view.selection.rect == region
        assert view.composed().width() == region.width
        viewport = toolbar._viewport.viewport()
        for name, button in toolbar.buttons.items():
            if name in toolbar._spill_actions:
                assert toolbar._spill_actions[name].isVisible()
                continue
            assert button.isVisible() and toolbar.main.contentsRect().contains(button.geometry())
            assert QRect(button.mapTo(viewport, QPoint()), button.size()).intersects(viewport.rect())
        for name in ("cancel", "copy", "save"):
            button = toolbar.buttons[name]
            assert button.isVisible() and viewport.rect().contains(QRect(button.mapTo(viewport, QPoint()), button.size()))
            assert button.iconSize().width() == round(22*scale/100)
        control = toolbar.font_choice
        assert control.isVisible() and toolbar.properties.contentsRect().contains(control.geometry())
        assert control.width() == round(134*scale/100)
        return toolbar.geometry(), toolbar.main.geometry(), control.geometry()

    view = build(PreferencesStore(path).current)
    try:
        baseline = check(view, 100)
        for scale in (150, 100, 200, 75, 100, 125, 175, 200, 150, 100):
            PreferencesStore(path).save({**initial, "toolbar_scale": scale})
            stored = PreferencesStore(path).current
            view.toolbar.set_scale(stored.toolbar_scale)
            geometry = check(view, scale)
            if scale == 100:
                assert geometry == baseline
        renewed = build(PreferencesStore(path).current)
        try:
            assert check(renewed, 100) == baseline
        finally:
            renewed.dispose()
    finally:
        view.dispose()
        set_language("zh_CN", qt_app)


def test_native_geometry_bridges_qt_islands_and_rejects_mixed_dpr_and_gaps():
    a = DisplayMapping(LogicalRect(-480, -500, 20, -100), PixelRect(-480, -500, 520, 300), 2)
    b = DisplayMapping(LogicalRect(520, -300, 920, 100), PixelRect(520, -300, 1320, 500), 2)
    c = DisplayMapping(LogicalRect(520, -300, 1160, 340), b.physical, 1.25)
    cross = PixelRect(488, -240, 560, 250)
    assert DisplayLayout((a, b)).covers_root_selection(cross)
    assert not DisplayLayout((a, c)).covers_root_selection(cross)
    assert DisplayLayout((a, c)).selection_extent(a) == a.physical
    assert DisplayLayout((a, c)).covers_root_selection(c.physical)
    assert not DisplayLayout((a, b)).covers_root_selection(PixelRect(488, -400, 560, 200))

    below = DisplayMapping(LogicalRect(-100, 300, 200, 500), PixelRect(-100, 300, 500, 700), 2)
    layout = DisplayLayout((a, below))
    assert layout.covers_root_selection(PixelRect(-90, 280, 410, 550))


def test_changed_topology_cancels_but_duplicate_notifications_do_not(qt_app, monkeypatch):
    capture = CaptureController(qt_app)
    initial = ("DP-1", (("DP-1", (0, 0, 600, 440), 1.0),))
    multi = ("DP-2", (*initial[1], ("DP-2", (600, 120, 640, 480), 1.25)))
    snapshots = [initial]
    monkeypatch.setattr(capture_module, "qt_screen_signature", lambda _app: snapshots[-1])
    monkeypatch.setattr(capture, "_submit", lambda _token: None)
    warnings = []
    monkeypatch.setattr(capture, "_warn", warnings.append)
    try:
        assert capture.start()
        for _ in range(7):
            capture._layout_changed()
        QTest.qWait(50)
        assert capture.state == State.ACQUIRING and not warnings
        capture.cancel()
        assert capture.schedule_delay(60)
        snapshots.append(multi)
        capture._layout_changed()
        QTest.qWait(50)
        assert capture.state == State.IDLE and len(warnings) == 1
        assert capture.start()
        snapshots.append(initial)
        capture._layout_changed()
        QTest.qWait(50)
        assert capture.state == State.IDLE and len(warnings) == 2
        assert capture.start()
    finally:
        capture.close(wait=True)


@pytest.mark.skipif(not NATIVE, reason="requires X11")
@pytest.mark.parametrize("dpr", ["1", "1.25"])
def test_native_cursor_image_and_hotspot_are_independent_of_ui_scales(dpr):
    run = subprocess.run([sys.executable, str(PROBE), "--cursor-only"],
                         env={**os.environ, "QT_SCALE_FACTOR": dpr}, text=True, capture_output=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.skipif(
    not NATIVE or os.environ.get("XDG_CURRENT_DESKTOP") != "Xephyr"
    or os.environ.get("DISPLAY") != ":" + os.environ.get("KUROCAPTURE_NESTED_DISPLAY", "78"),
    reason="requires the private Xephyr server",
)
def test_native_mode_change_and_capture_error_release_overlays():
    run = subprocess.run([sys.executable, str(PROBE), "--layout-change"],
                         env={**os.environ, "QT_SCALE_FACTOR": "1"}, text=True, capture_output=True, timeout=25)
    assert run.returncode == 0, run.stdout + run.stderr
