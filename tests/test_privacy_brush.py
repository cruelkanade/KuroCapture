from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPlainTextEdit

from kurocapture.annotation.document import Annotation, Style, hit_object
from kurocapture.annotation.render import render
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
from kurocapture.preferences import Preferences
from kurocapture.ui.editor import EditorOverlay
from kurocapture.ui.images import bgr_from_image, image_from_bgr


def fixture(dpr, settings):
    w, h = round(800*dpr), round(600*dpr)
    pixels = np.random.default_rng(59).integers(0, 256, (h, w, 3), dtype=np.uint8)
    pixels.setflags(write=False)
    area = PixelRect(0, 0, w, h)
    frame = FrozenFrame(area, pixels, CaptureTopology(area, ()))
    view = EditorOverlay(frame, DisplayMapping(LogicalRect(0, 0, 800, 600), area, dpr), (),
                         ("save", "quick", "pin", "ocr"), settings)
    view.show()
    region = PixelRect(round(65*dpr), round(50*dpr), round(510*dpr), round(310*dpr))
    view.selection.pick(region)
    view.sync_selection()
    return view, frame, region


@pytest.mark.parametrize("dpr", [1.0, 1.25])
@pytest.mark.parametrize("tool", ["mosaic", "solid"])
def test_fast_path_is_one_undoable_physical_brush(qt_app, dpr, tool):
    prefs = replace(Preferences(), mosaic_mode="brush", mosaic_block=7,
                    brush_diameter=46, annotation_width=3)
    view, frame, region = fixture(dpr, prefs)
    try:
        view.set_tool(tool)
        view.toolbar.area_mode.setCurrentIndex(1)
        assert view.toolbar.diameter.value() == 46
        assert view.toolbar.block.value() == 7
        a, b = QPoint(95, 140), QPoint(390, 140)
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=a)
        QTest.mouseMove(view, b)
        before_release = bgr_from_image(view.composed(preview=True))
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=b)
        expect_a = (round(a.x()*dpr), round(a.y()*dpr))
        expect_b = (round(b.x()*dpr), round(b.y()*dpr))
        item, = view.document.items
        assert (item.points[0], item.points[-1]) == (expect_a, expect_b)
        assert item.style.block == 7 and item.style.diameter == 46
        out = bgr_from_image(view.composed())
        np.testing.assert_array_equal(out, before_release)
        base = frame.crop(region)
        row = expect_a[1] - region.top
        x1, x2 = expect_a[0] - region.left, expect_b[0] - region.left
        covered = out[row, x1+10:x2-10]
        if tool == "solid":
            assert np.all(covered == 24)
        else:
            assert np.mean(np.any(covered != base[row, x1+10:x2-10], axis=1)) > .95
        np.testing.assert_array_equal(out[row+24], base[row+24])
        assert hit_object(item, ((expect_a[0]+expect_b[0])//2, expect_a[1]))
        view.toolbar.diameter.setValue(92)
        view.toolbar.block.setValue(28)
        assert view.document.items[0].style.diameter == 46
        assert view.document.items[0].style.block == 7
        view.undo()
        assert not view.document.items
        view.redo()
        np.testing.assert_array_equal(bgr_from_image(view.composed()), out)
        view.document.replace(0, item.moved(0, 35))
        assert not np.array_equal(bgr_from_image(view.composed()), out)
        view.document.delete(0)
        np.testing.assert_array_equal(bgr_from_image(view.composed()), base)
    finally:
        view.dispose()


def test_single_click_is_opaque_and_selection_clip_preserves_edges(qt_app):
    region = PixelRect(100, 200, 190, 270)
    source = np.full((70, 90, 3), 255, np.uint8)
    stroke = Annotation("solid", ((101, 201),), Style(color="#000000", opacity=4, mode="brush", diameter=26))
    image = render(image_from_bgr(source), region, (stroke,))
    assert image.pixelColor(0, 0) == QColor("#000000")
    assert image.pixelColor(17, 0) == QColor("#ffffff")
    assert image.size().width() == 90 and image.size().height() == 70
    assert np.all(source == 255)


def test_settings_are_used_by_overlay_and_key_capture_ignores_ime(qt_app):
    prefs = replace(Preferences(), border_color="#aa4455", border_width=5, mask_opacity=31,
                    handles=False, magnifier=False, quick_enabled=False, key_copy="Ctrl+F8")
    view, _, region = fixture(1, prefs)
    try:
        assert view.accent() == QColor("#aa4455")
        assert not view._show_handles() and not view._magnifier
        assert view.preferences.border_width == 5 and view.preferences.mask_opacity == 31
        hits = []
        view.confirmed.connect(hits.append)
        view.set_tool("text")
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(160, 140))
        edit = view._dialog.findChild(QPlainTextEdit)
        qt_app.sendEvent(edit, QInputMethodEvent("にほん", []))
        QTest.keyClick(view, Qt.Key.Key_F8, Qt.KeyboardModifier.ControlModifier)
        assert not hits
        view._dialog.reject()
        QTest.keyClick(view, Qt.Key.Key_F8, Qt.KeyboardModifier.ControlModifier)
        assert hits == [region]
    finally:
        view.dispose()


@pytest.mark.parametrize(("color", "width", "opacity"), [("#c24555", 1, 0), ("#135b97", 5, 65)])
def test_custom_border_and_mask_are_actually_painted(qt_app, color, width, opacity):
    settings = replace(Preferences(), border_color=color, border_width=width, mask_opacity=opacity,
                       handles=False, magnifier=False)
    view, frame, region = fixture(1, settings)
    try:
        image = view.grab().toImage()
        y = (region.top + region.bottom) // 2
        assert image.pixelColor(region.left, y) == QColor(color)
        assert (image.pixelColor(region.left - 2, y) == QColor(color)) == (width == 5)
        alpha = round(opacity * 2.55)
        base = frame.pixels[10, 10].astype(int)
        expected = (base * (255-alpha) + np.array([32, 23, 11]) * alpha + 127) // 255
        np.testing.assert_allclose(bgr_from_image(image)[10, 10], expected, atol=1)
    finally:
        view.dispose()
