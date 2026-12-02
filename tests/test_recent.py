from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
import numpy as np

from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.grab import CaptureTopology, FrozenFrame, Monitor
from kurocapture.geometry import DisplayLayout, DisplayMapping, LogicalRect, PixelRect
from kurocapture.annotation.document import Annotation, Style


def test_recent_preserves_raw_selection_undo_and_redaction(qt_app):
    ctl = CaptureController(qt_app)
    bounds = PixelRect(0, 0, 480, 320)
    display = DisplayMapping(LogicalRect(0, 0, 480, 320), bounds, 1)
    ctl.layout = DisplayLayout((display,))
    pixels = np.full((320, 480, 3), 180, dtype=np.uint8)
    pixels.setflags(write=False)
    ctl.frame = FrozenFrame(bounds, pixels, CaptureTopology(bounds, (Monitor("x", bounds),)))
    view = ctl.make_overlay(display, ())
    ctl._connect_editor(view)
    rect = PixelRect(21, 22, 126, 87)
    view.selection.pick(rect)
    view.sync_selection()
    ctl.state = State.EDITING
    solid = Annotation("solid", ((25, 26), (35, 40)), Style(color="#000000"))
    view.document.add(solid)
    view.document.add(Annotation("line", ((70, 65), (90, 68)), Style()))
    view.document.undo()
    ctl._output(view, "copy")
    assert ctl.state == State.IDLE and ctl.frame is None
    saved = ctl.recent
    assert saved.region.rect == rect and not saved.pixels.flags.writeable
    assert saved.pixels.shape == (65, 105, 3) and np.all(saved.pixels == 180)
    assert qt_app.clipboard().image().pixelColor(6, 8) == QColor("#000000")
    assert ctl.restore_last() and not ctl.restore_last()
    restored = ctl.result.editor
    assert restored.document.items == (solid,)
    assert restored.composed().pixelColor(6, 8) == QColor("#000000")
    assert restored.pixel_point(QPointF(6, 8)) == (27, 30)
    restored.redo()
    assert len(restored.document.items) == 2 and len(saved.document.items) == 1
    ctl.result.close()
    QTest.qWait(8)
    assert ctl.state == State.IDLE and ctl.recent is saved
    ctl.clear_recent()
    assert ctl.recent is None
    ctl.close()
