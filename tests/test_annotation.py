from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPlainTextEdit

from kurocapture.annotation.document import Annotation, AnnotationDocument, Style
from kurocapture.annotation.render import RenderError, render
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
from kurocapture.ui.editor import EditorOverlay
from kurocapture.ui.images import image_from_bgr


@pytest.mark.parametrize("kind", ["rect", "ellipse", "line", "arrow", "pen", "highlight",
                                  "mosaic", "solid", "text", "number"])
def test_each_tool_writes_only_composed_image(qt_app, kind):
    area = PixelRect(100, 200, 190, 280)
    y, x = np.indices((80, 90))
    pixels = np.stack((x, y, (x + y) % 256), axis=2).astype(np.uint8)
    base = image_from_bgr(pixels)
    old = base.copy()
    obj = Annotation(kind, ((110, 211), (162, 240)), Style(), "你好\n日本語" if kind == "text" else "1")
    out = render(base, area, (obj,))
    assert out.size() == base.size()
    assert out != base
    assert base == old
    assert out.pixelColor(89, 79) == base.pixelColor(89, 79)


def test_redaction_layers_do_not_resample_original_and_unknown_fails(qt_app):
    area = PixelRect(50, 50, 90, 90)
    base = image_from_bgr(np.full((40, 40, 3), 255, np.uint8))
    solid = Annotation("solid", ((55, 55), (85, 85)), Style(color="#000000", opacity=4))
    mosaic = Annotation("mosaic", ((55, 55), (85, 85)), Style(block=20))
    out = render(base, area, (solid, mosaic))
    assert out.pixelColor(20, 20) == QColor("#000000")
    assert out.pixelColor(0, 0) == QColor("#ffffff")
    assert out.pixelColor(5, 5) == QColor("#000000")
    assert out.pixelColor(35, 35) == QColor("#ffffff")
    with pytest.raises(RenderError):
        render(base, area, (solid, replace(mosaic, kind="invalid")))


def test_document_move_property_snapshot_and_history(qt_app):
    doc = AnnotationDocument()
    item = Annotation("line", ((20, 20), (35, 20)), Style(width=9))
    doc.add(item)
    doc.replace(0, replace(item.moved(40, 15), style=Style(width=3)))
    assert doc.hit((64, 35)) == 0
    assert item.style.width == 9
    doc.undo()
    assert doc.items == (item,)
    doc.redo()
    assert doc.items[0].style.width == 3
    doc.delete(0)
    doc.undo()
    doc.clear()
    doc.redo()
    assert not doc.items
    doc.add(Annotation("number", ((3, 5),), Style(), doc.next_number()))
    assert doc.next_number() == "2"


@pytest.fixture
def editor(qt_app):
    bounds = PixelRect(0, 0, 800, 600)
    pixels = np.full((600, 800, 3), 255, np.uint8)
    pixels.setflags(write=False)
    view = EditorOverlay(FrozenFrame(bounds, pixels, CaptureTopology(bounds, ())),
                         DisplayMapping(LogicalRect(0, 0, 800, 600), bounds, 1), ())
    view.show()
    view.selection.pick(PixelRect(55, 40, 500, 300))
    view.sync_selection()
    yield view
    view.close()
    view.deleteLater()


def test_editor_commit_move_undo_and_region_lock(editor):
    left = Qt.MouseButton.LeftButton
    editor.toolbar.menu_actions["solid"].trigger()
    QTest.mousePress(editor, left, pos=QPoint(100, 90))
    QTest.mouseMove(editor, QPoint(160, 140))
    QTest.mouseRelease(editor, left, pos=QPoint(160, 140))
    assert len(editor.document.items) == 1
    region = editor.selection.rect
    QTest.keyClick(editor, Qt.Key.Key_Right)
    assert editor.selection.rect == region
    assert editor.composed().pixelColor(60, 65) == QColor("#181818")
    editor.toolbar.buttons["object"].click()
    QTest.mousePress(editor, left, pos=QPoint(130, 120))
    QTest.mouseMove(editor, QPoint(145, 130))
    QTest.mouseRelease(editor, left, pos=QPoint(145, 130))
    assert editor.document.items[0].points[0] == (115, 100)
    editor.undo()
    assert editor.document.items[0].points[0] == (100, 90)
    editor.redo()
    assert editor.document.items[0].points[0] == (115, 100)


def test_qt_input_method_composition_and_multiline_edit(qt_app, editor):
    editor.set_tool("text")
    QTest.mouseClick(editor, Qt.MouseButton.LeftButton, pos=QPoint(200, 100))
    dialog = editor._dialog
    edit = dialog.findChild(QPlainTextEdit)
    qt_app.sendEvent(edit, QInputMethodEvent("にほん", []))
    assert not editor.document.items
    committed = QInputMethodEvent()
    committed.setCommitString("屏幕\n日本語")
    qt_app.sendEvent(edit, committed)
    dialog.accept()
    assert editor.document.items[0].text == "屏幕\n日本語"


def test_grouped_toolbar_geometry_and_original_svg(qt_app, editor, monkeypatch):
    from kurocapture.ui.icons import icon
    from kurocapture.ui.theme import DARK, LIGHT, current_theme

    monkeypatch.setenv("KUROCAPTURE_THEME", "dark")
    assert current_theme() == DARK
    assert not icon("arrow", DARK.ink, 1.25).isNull()
    assert editor.toolbar.buttons["geometry"].menu() is not None
    editor.toolbar.menu_actions["ellipse"].trigger()
    assert editor.tool == "ellipse" and editor.toolbar.properties.isVisible()
    assert editor.toolbar.buttons["geometry"].isChecked()
    assert editor.toolbar.geometry().right() < editor.width()
    monkeypatch.setenv("KUROCAPTURE_THEME", "light")
    assert current_theme() == LIGHT
    editor.toolbar._refresh_theme()
    assert LIGHT.panel in editor.toolbar.styleSheet()
