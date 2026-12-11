"""Exercise the frozen-to-live transition using only an owned X11 test window."""

import argparse
import json
from time import perf_counter

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from kurocapture.capture import controller as capture
from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.grab import CaptureSession
from kurocapture.capture.scroll_job import ScrollJob
from kurocapture.capture.stitch import ScrollState, _agreement
from kurocapture.geometry import DisplayMapping, LogicalRect
from kurocapture.platform.x11 import qt_display_layout
from kurocapture.ui.editor import EditorOverlay
from kurocapture.ui.images import bgr_from_image, image_from_bgr
from scroll_probe import document, wait_for
from test_capture_x11 import _native_window_bounds


class IdlePage(QWidget):
    def __init__(self, screen):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.X11BypassWindowManagerHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setScreen(screen)
        self.dpr = screen.devicePixelRatio()
        self.resize(540, 300)
        available = screen.availableGeometry()
        self.move(available.left()+80, available.top()+90)
        self.w, self.h = round(self.width()*self.dpr), round(self.height()*self.dpr)
        self.source = 255 - bgr_from_image(document(self.w, 1554))
        self.offset = 0
        self.activity = 0
        self.timer = QTimer(self, interval=151)
        self.timer.timeout.connect(lambda: self.paint_page(activity=1+self.activity % 3))
        self.paint_page()

    def pixels(self, activity):
        frame = self.source[self.offset:self.offset+self.h].copy()
        if activity:
            frame[17:34, 50:82] = (66, 112, 171)  # A hover highlight over the title.
            if activity != 2:
                frame[112:133, 121:123] = (200, 190, 183)  # A blinking caret.
            frame[198:216, 54+activity-1:72+activity-1] = (30, 150, 200)  # A moving badge.
        return frame

    def paint_page(self, *, activity=0, offset=None):
        self.activity = activity
        if offset is not None:
            self.offset = offset
        self.image = image_from_bgr(self.pixels(activity))
        self.repaint()

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.scale(1/self.dpr, 1/self.dpr)
            painter.drawImage(QPointF(), self.image, QRect(0, 0, self.w, self.h))


def probe(app, idle, observe_only):
    app.setQuitOnLastWindowClosed(False)
    page = IdlePage(app.primaryScreen())
    controller = CaptureController(app)
    original_job = capture.ScrollJob
    trace = []
    errors = []
    first = {}
    count = 0

    def record_error(error):
        errors.append(type(error).__name__)
        controller.cancel()

    controller._error = record_error

    class ObservedJob(ScrollJob):
        def _capture(self, grab):
            nonlocal count
            pixels = super()._capture(grab)
            if count == 0:
                changes = np.any(pixels != frozen.pixels, axis=2)
                first.update(equal=not np.any(changes).item(), pixel_agreement=_agreement(frozen.pixels, pixels)[0],
                             changed_pixels=np.count_nonzero(changes),
                             expected_live=np.array_equal(pixels, expected_first),
                             changed_edges=int(changes[:3].sum()+changes[-3:].sum()
                                               +changes[3:-3, :3].sum()+changes[3:-3, -3:].sum()))
                gradient = lambda frame: cv2.morphologyEx(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY),
                                                        cv2.MORPH_GRADIENT, np.ones((1, 3), np.uint8)) >= 12
                edge = gradient(frozen.pixels) | gradient(pixels)
                equal = cv2.inRange(cv2.absdiff(frozen.pixels, pixels), (0, 0, 0), (8, 8, 8)) != 0
                first["foreground_agreement"] = float(np.mean(equal[edge]))
            count += 1
            return pixels

        def _publish(self, state, width, height, detail="", added=None):
            point = (state.name, height, detail)
            if not trace or trace[-1] != point:
                trace.append(point)
            super()._publish(state, width, height, detail, added)

    capture.ScrollJob = ObservedJob
    try:
        page.show()
        app.sync()
        QTest.qWait(120)
        bounds = _native_window_bounds(page)
        with CaptureSession() as sampler:
            frozen = sampler.grab_region(bounds)
        assert np.array_equal(frozen.pixels, page.pixels(0)), "The controlled X11 window was not unobstructed"
        layout = qt_display_layout(app, frozen.topology)
        display = next(screen for screen in layout.displays if screen.physical.contains(bounds))
        left, top = display.logical_origin(bounds.left, bounds.top)
        mapping = DisplayMapping(LogicalRect(left, top, left+page.width(), top+page.height()), bounds, display.dpr)
        view = EditorOverlay(frozen, mapping, (), ("scroll",), controller.preferences)
        controller.frame, controller.layout = frozen, layout
        controller._connect_editor(view)
        view.selection.pick(bounds)
        view.sync_selection()
        view.show()
        app.sync()
        QTest.qWait(35)
        page.paint_page(activity=1)
        expected_first = page.pixels(1)
        app.sync()
        view.toolbar.buttons["scroll"].click()
        wait_for(lambda: count > 0 or bool(errors))
        wait_for(lambda: count > 1 or bool(errors))
        assert first.get("expected_live"), (first, trace, errors)
        page.timer.start()
        begun = perf_counter()
        frames_at_start = count
        wait_for(lambda: perf_counter()-begun >= idle, seconds=idle+2)
        idle_trace = list(trace)
        report = {"bounds_px": [bounds.width, bounds.height], "dpr": page.dpr, "first": first,
                  "idle_seconds": round(perf_counter()-begun, 2), "frames_before_scroll": count,
                  "idle_trace": idle_trace, "capture_errors": errors}
        if observe_only:
            return report
        assert not errors and idle_trace == [("WAITING", bounds.height, "")], report
        assert count - frames_at_start >= max(1, int(2*idle)), report

        page.timer.stop()
        page.paint_page(offset=47)
        job = controller.scroll_job
        panel = controller.scroll_panel
        wait_for(lambda: job.latest().height == bounds.height+47 and job.latest().state is ScrollState.APPENDED)
        panel.pause.click()
        wait_for(lambda: job.latest().state is ScrollState.PAUSED)
        page.paint_page(offset=103)
        until = perf_counter() + .22
        wait_for(lambda: perf_counter() >= until)
        assert job.latest().state is ScrollState.PAUSED and job.latest().height == bounds.height+47
        panel.pause.click()
        wait_for(lambda: job.latest().height == bounds.height+103 and job.latest().state is ScrollState.APPENDED)
        page.paint_page(offset=156)
        wait_for(lambda: job.latest().height == bounds.height+156 and job.latest().state is ScrollState.APPENDED)
        panel._finish()
        wait_for(lambda: controller.result is not None)
        assert controller.state is State.EDITING and not errors
        snapshot = controller.result.editor.snapshot
        assert not snapshot.partial
        expected = page.source[:bounds.height+156]
        assert snapshot.pixels.shape == expected.shape, (snapshot.pixels.shape, expected.shape, trace)
        changed_rows = np.flatnonzero(np.any(snapshot.pixels != expected, axis=(1, 2)))
        assert not len(changed_rows), (len(changed_rows), int(changed_rows[0]), int(changed_rows[-1]), trace)
        report.update(pause_resume=True, pixel_diff=0, final_height=len(snapshot.pixels))
        return report
    finally:
        page.timer.stop()
        controller.close(wait=True)
        capture.ScrollJob = original_job
        page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--idle", type=float, default=30)
    parser.add_argument("--observe-only", action="store_true")
    args = parser.parse_args()
    app = QApplication(["kurocapture-idle-probe", "-platform", "xcb"])
    print(json.dumps(probe(app, args.idle, args.observe_only), ensure_ascii=False))
