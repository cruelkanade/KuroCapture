"""Verify long capture with a synthetic page, native wheel events, and exact pixels."""

import ctypes
import json
import os
from time import perf_counter

import numpy as np
from PySide6.QtCore import QEventLoop, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from kurocapture.annotation.document import Annotation, Style
from kurocapture.capture import controller as capture_module
from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.scroll_job import ScrollJob
from kurocapture.capture.stitch import ScrollState
from kurocapture.i18n import set_language
from kurocapture.ui.images import bgr_from_image
from selection_probe import _stats
from test_capture_x11 import _native_window_bounds


def document(width, height):
    """Render a deterministic, rich-text-like reference with distinct sections."""
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#eaf3f7"))
    with QPainter(image) as painter:
        font = QFont("DejaVu Sans")
        font.setPixelSize(13)
        painter.setFont(font)
        for i, y in enumerate(range(12, height, 37)):
            painter.fillRect(QRect(8, y+1, 11+i % 27, 21), QColor.fromHsv(i*71 % 360, 178, 210))
            painter.fillRect(QRect(44, y+22, width//2 + i*11 % 98, 4), QColor("#abc9d1"))
            painter.fillRect(QRect(0, y+31, width, 2), QColor("#cadae1"))
            painter.setPen(QColor("#172d3a"))
            painter.drawText(50, y+16, f"Sample document · Section {i+1:02d} · {9876-i*139}")
    return image


def wait_for(predicate, seconds=4):
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(8)
    matched = False

    def check():
        nonlocal matched
        if predicate():
            matched = True
            loop.quit()

    poll.timeout.connect(check)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    poll.start()
    deadline.start(round(seconds*1000))
    check()
    if not matched:
        loop.exec()
    assert matched, "Timed out waiting for the X11 observation"


def open_view(controller):
    assert controller.start()
    wait_for(lambda: bool(controller.overlays))
    return controller.overlays[0]


class ScrollPage(QWidget):
    def __init__(self, dpr):
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.X11BypassWindowManagerHint
        super().__init__(None, flags)
        self.scale = dpr
        self.height_px = round(240*dpr)
        self.source = document(round(420*dpr), 1600)
        self.offset = 0
        self.step = 40
        self.resize(420, 240)
        self.move(96, 100)

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.scale(1/self.scale, 1/self.scale)
            painter.drawImage(QPointF(), self.source,
                              QRect(0, self.offset, self.source.width(), self.height_px))

    def wheelEvent(self, event):
        amount = self.step if event.angleDelta().y() < 0 else -self.step
        self.offset = max(0, min(self.source.height()-self.height_px, self.offset+amount))
        self.repaint()
        event.accept()


class NativeWheel:
    """Inject a wheel event only into the isolated display under test."""

    def __init__(self):
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.xtst = ctypes.CDLL("libXtst.so.6")
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XFlush.argtypes = [ctypes.c_void_p]
        self.x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                                   ctypes.c_int, ctypes.c_ulong]
        self.xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.conn = self.x11.XOpenDisplay(None)
        assert self.conn

    def wheel(self, down, bounds=None):
        button = 5 if down else 4
        # Send motion and click on the same connection in native coordinates.
        if bounds is not None:
            x, y = bounds.left + bounds.width//2, bounds.top + bounds.height//2
            self.xtst.XTestFakeMotionEvent(self.conn, -1, x, y, 0)
        self.xtst.XTestFakeButtonEvent(self.conn, button, 1, 0)
        self.xtst.XTestFakeButtonEvent(self.conn, button, 0, 0)
        self.x11.XSync(self.conn, 0)

    def close(self):
        self.x11.XCloseDisplay(self.conn)


def probe(app):
    app.setQuitOnLastWindowClosed(False)
    page = ScrollPage(app.primaryScreen().devicePixelRatio())
    old_pos = QCursor.pos()
    wheel = NativeWheel()
    controller = CaptureController(app)
    widgets = app.topLevelWidgets
    app.topLevelWidgets = lambda: [window for window in widgets() if window is not page]
    samples = {}
    trace = []
    controller.measured.connect(lambda name, ms: samples.setdefault(name, []).append(ms))
    sample_job = capture_module.ScrollJob

    class ObservedJob(ScrollJob):
        def _publish(self, state, width, height, detail="", added=None):
            point = (page.offset, state.name, height, detail)
            if not trace or trace[-1] != point:
                trace.append(point)
            super()._publish(state, width, height, detail, added)

    capture_module.ScrollJob = ObservedJob
    try:
        page.show()
        app.sync()
        QTest.qWait(70)
        native = _native_window_bounds(page)
        view = open_view(controller)
        view.selection.pick(native)
        view.sync_selection()
        view.toolbar.buttons["scroll"].click()
        wait_for(lambda: controller.scroll_job is not None and controller.scroll_job.latest() is not None)
        panel = controller.scroll_panel
        job = controller.scroll_job
        assert job.latest().state == ScrollState.WAITING

        def scroll_to(target):
            previous_offset = page.offset
            page.step = abs(previous_offset-target)
            wheel.wheel(previous_offset < target, native)
            try:
                wait_for(lambda: page.offset == target)
            except AssertionError as error:
                raise AssertionError(f"Wheel from {previous_offset} to {target} stopped at {page.offset}") from error

        def move(target, expected_height, *states):
            previous = panel._identity
            started = perf_counter()
            scroll_to(target)
            try:
                wait_for(lambda: panel._identity is not None and panel._identity is not previous
                         and panel._identity.state in states and panel._identity.height == expected_height)
            except AssertionError as error:
                update = job.latest()
                wanted = "/".join(state.name for state in states)
                raise AssertionError(f"Expected {wanted} at row {target}, got {update.state.name}: {trace[-12:]}") from error
            samples.setdefault("scroll_preview_visible", []).append((perf_counter()-started)*1000)

        move(46, native.height + 46, ScrollState.APPENDED)
        move(110, native.height + 110, ScrollState.APPENDED)
        move(492, native.height + 110, ScrollState.GAP)
        assert not panel.finish.isEnabled() or job.latest().state == ScrollState.GAP
        move(90, native.height + 110, ScrollState.RECOVERED)
        assert job.latest().height == native.height + 110
        panel.pause.click()
        wait_for(lambda: job.latest().state == ScrollState.PAUSED)
        scroll_to(175)
        QTest.qWait(130)
        assert job.latest().height == native.height + 110
        panel.pause.click()
        wait_for(lambda: job.latest().height == native.height + 175)
        scroll_to(236)
        panel._finish()
        wait_for(lambda: controller.result is not None)
        assert controller.state == State.EDITING
        editor = controller.result.editor
        source = bgr_from_image(page.source)
        expected = source[:native.height+236]
        np.testing.assert_array_equal(editor.snapshot.pixels, expected)
        editor.document.add(Annotation("solid", ((native.left+10, native.top+20),
                                                 (native.left+20, native.top+30)), Style(color="#000000")))
        composed = expected.copy()
        composed[20:30, 10:20] = 0
        controller._output(editor, "copy")
        np.testing.assert_array_equal(bgr_from_image(app.clipboard().image()), composed)
        assert controller.restore_last()
        controller.result.close()
        assert controller.recapture_last()
        wait_for(lambda: bool(controller.overlays))
        second = controller.overlays[0]
        assert second.selection.rect == native and not second.document.items
        np.testing.assert_array_equal(bgr_from_image(second.composed()), source[236:236+native.height])
        controller.cancel()

        # Use an unquantized origin and size to catch DPR rounding errors.
        original = native.__class__(native.left+7, native.top+7, native.left+124, native.top+104)
        view = open_view(controller)
        view.selection.pick(original)
        view.sync_selection()
        controller._output(view, "pin")
        pin, = controller.pins.windows
        assert _native_window_bounds(pin) == original
        data = pin.image()
        pin.set_opacity(60)
        actual = pin.geometry()
        pin.close()
        QTest.qWait(20)
        restored = controller.pins.restore()
        assert restored.geometry() == actual and restored.opacity == 60
        assert _native_window_bounds(restored) == original
        np.testing.assert_array_equal(bgr_from_image(restored.image()), bgr_from_image(data))
        restored.set_passthrough(True)
        app.sync()
        page.step = 40
        wheel.wheel(True, original)
        wait_for(lambda: page.offset == 276)
        controller.pins.set_passthrough(False)
        app.sync()
        before = restored._scale
        wheel.wheel(True, original)
        wait_for(lambda: restored._scale != before)
        assert page.offset == 276
        return {"DPR": page.scale, "long_px": [native.width, native.height+236], "pixel_diff": 0,
                "gap_recovered": True, "native_wheel_passthrough": True, "pin_error_px": 0,
                "samples": {key: _stats(values) for key, values in samples.items() if key.startswith("scroll_")}}
    finally:
        controller.close(wait=True)
        capture_module.ScrollJob = sample_job
        wheel.close()
        QCursor.setPos(old_pos)
        page.close()


if __name__ == "__main__":
    app = QApplication(["kurocapture-scroll-probe", "-platform", "xcb"])
    set_language(os.environ.get("KUROCAPTURE_TEST_UI_LANGUAGE", "zh_CN"), app)
    print(json.dumps(probe(app), ensure_ascii=False))
