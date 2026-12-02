"""Drive capture overlays on X11 with known painted pixels and native pointer events."""

import argparse
import ctypes
from dataclasses import replace
import os
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from mss import MSS
from mss.linux import xcb
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QCursor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from kurocapture.annotation.document import Style
from kurocapture.capture import controller as capture_module
from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.grab import CaptureSession
from kurocapture.capture.scroll_job import ScrollJob
from kurocapture.capture.stitch import ScrollState
from kurocapture.geometry import PixelRect
from kurocapture.platform.windows import WindowQuery
from kurocapture.platform.x11 import qt_display_layout, qt_screen_signature, screen_for_mapping
from kurocapture.preferences import UI_SCALES, Preferences
from kurocapture.ui.images import bgr_from_image, image_from_bgr
from gnome_probe import Keys
from scroll_probe import document, wait_for


class Tile(QWidget):
    def __init__(self, screen, display, rect, offset):
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.X11BypassWindowManagerHint | Qt.WindowType.Tool
        super().__init__(None, flags)
        self.setScreen(screen)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setProperty("captureVisibleContent", True)
        self.setProperty("restoreAfterCapture", True)
        self.native = rect
        y, x = np.indices((rect.height, rect.width))
        self.pixels = np.dstack(((x*13+offset) % 251, (y*3+offset) % 253, (x+y+offset) % 255)).astype(np.uint8)
        self.image = image_from_bgr(self.pixels)
        self.image.setDevicePixelRatio(display.dpr)
        start = QPointF(*display.logical_origin(rect.left, rect.top)).toPoint()
        self.move(start)
        self.resize(round(rect.width/display.dpr), round(rect.height/display.dpr))

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.drawImage(0, 0, self.image)


def show_tile(app, query, display, rect, offset):
    tile = Tile(screen_for_mapping(app, display), display, rect, offset)
    tile.show()
    app.sync()
    query.configure_owned(tile.winId(), rect)
    assert query.owned_bounds(tile.winId()) == rect
    return tile


def scroll_fixture(output):
    app = QApplication(["kc-controlled-scroll-source", "-platform", "xcb"])
    screen = next(s for s in app.screens() if s.name() == output)
    with CaptureSession() as sampler:
        topology = sampler.topology()
        display = next(d for d in qt_display_layout(app, topology).displays
                       if screen_for_mapping(app, d) is screen)
    bounds = display.physical
    x, y = bounds.left+300, bounds.top+250
    region = PixelRect(x, y, x+384, y+240)

    class Page(Tile):
        def __init__(self):
            super().__init__(screen, display, region, 0)
            self.offset = 0
            self.source = document(region.width, 760)
            self.update_frame()

        def wheelEvent(self, event):
            if event.angleDelta().y() < 0 and self.offset < 240:
                self.offset += 40
                self.update_frame()
                self.repaint()
                print(self.offset, flush=True)
            event.accept()

        def update_frame(self):
            self.image = self.source.copy(0, self.offset, region.width, region.height)
            self.image.setDevicePixelRatio(display.dpr)

    page = Page()
    page.show()
    page.raise_()
    page.activateWindow()
    app.sync()
    QTest.qWait(120)
    print(region.left, region.top, region.right, region.bottom, flush=True)
    app.exec()


def scroll_on_screen(controller, sampler, keys, query, topology, output):
    child = subprocess.Popen([sys.executable, __file__, "--scroll-fixture", output], stdout=subprocess.PIPE, text=True)
    try:
        with DefaultSelector() as selector:
            selector.register(child.stdout, EVENT_READ)
            assert selector.select(5), "External scroll fixture did not map"
        region = PixelRect(*map(int, child.stdout.readline().split()))
        source = bgr_from_image(document(region.width, 760))
        controller.apply_preferences(replace(Preferences(), border_color="#db4188", border_width=4))
        wait_for(lambda: np.array_equal(sampler.grab_region(region).pixels, source[:region.height]))
        start(controller, topology, query)
        view = next(v for v in controller.overlays if v.mapping.physical.contains(region))
        view.selection.pick(region)
        view.sync_selection()
        assert np.array_equal(bgr_from_image(view.composed()), source[:region.height])
        overlay_sample = sampler.grab_region(region).pixels
        observations = []
        capture = ScrollJob._capture

        def observe(grab):
            frame = capture(job, grab)
            if len(observations) < 12:
                rows, columns = np.nonzero(np.any(frame != source[:region.height], axis=2))
                bounds = (int(columns.min()), int(rows.min()), int(columns.max()), int(rows.max())) if rows.size else None
                overlay_diff = np.count_nonzero(np.any(frame != overlay_sample, axis=2))
                observations.append((int(rows.size), bounds, int(overlay_diff), bool(not np.any(frame))))
            return frame

        controller._output(view, "scroll")
        job = controller.scroll_job
        job._capture = observe
        wait_for(lambda: controller.scroll_job is not None and controller.scroll_job.latest() is not None)
        panel = controller.scroll_panel
        strips = tuple(query.owned_bounds(edge.winId()) for edge in panel._borders)
        expected_width = round(4*view.mapping.dpr)
        assert len(strips) == 4 and all(min(strip.width, strip.height) == expected_width for strip in strips)

        def visible_border():
            for strip in strips:
                x, y = strip.left+strip.width//2, strip.top+strip.height//2
                sample = sampler.grab_region(PixelRect(x, y, x+1, y+1)).pixels
                if tuple(sample[0, 0]) != (136, 65, 219):
                    return False
            return True

        wait_for(visible_border)
        panel.pause.click()
        wait_for(lambda: job.latest().state == ScrollState.PAUSED)
        assert visible_border()
        panel.pause.click()
        try:
            wait_for(lambda: job.latest().state == ScrollState.WAITING)
        except AssertionError as error:
            latest = job.latest()
            raise AssertionError((controller.state, latest.state, latest.detail, observations)) from error
        initial_pending = np.count_nonzero(np.any(sampler.grab_region(region).pixels != source[:region.height], axis=2))
        native_move(keys, (region.left+region.width//2-15, region.top+region.height//2))
        native_move(keys, (region.left+region.width//2, region.top+region.height//2))
        keys.wheel(True)
        try:
            wait_for(lambda: job.latest().state == ScrollState.APPENDED and job.latest().height == region.height+40)
        except AssertionError as error:
            fresh = sampler.grab_region(region).pixels
            captured_offsets = [int(np.count_nonzero(np.any(fresh != source[row:row+region.height], axis=2)))
                                for row in (0, 40)]
            with DefaultSelector() as selector:
                selector.register(child.stdout, EVENT_READ)
                offset = child.stdout.readline().strip() if selector.select(0) else "no wheel event"
            panel = controller.scroll_panel
            panel_geometry = [query.owned_bounds(w.winId()) for w in panel.windows()] if panel else []
            latest = job.latest()
            raise AssertionError((controller.state, latest.state, latest.height, latest.detail,
                                  initial_pending, captured_offsets, offset, panel_geometry)) from error
        controller.scroll_panel.finish.click()
        wait_for(lambda: controller.result is not None)
        editor = controller.result.editor
        expected = source[:region.height+40]
        assert np.array_equal(editor.snapshot.pixels, expected)
        controller._output(editor, "pin")
        pin, = controller.pins.windows
        assert np.array_equal(bgr_from_image(pin.image()), expected)
        pin.close()
        print(f"{output} · visible {expected_width}px border, pause, scrolling and pin {region.width}×{region.height+40} · 0 px", flush=True)
    finally:
        controller.cancel()
        child.terminate()
        child.communicate(timeout=5)


def native_move(keys, point):
    keys.xtst.XTestFakeMotionEvent(keys.conn, -1, *point, 0)
    keys.x11.XFlush(keys.conn)
    QTest.qWait(26)


def mouse(keys, pressed):
    keys.xtst.XTestFakeButtonEvent(keys.conn, 1, pressed, 0)
    keys.x11.XFlush(keys.conn)
    QTest.qWait(32)


def drag(keys, first, last):
    native_move(keys, first)
    mouse(keys, True)
    native_move(keys, ((first[0]+last[0])//2, (first[1]+last[1])//2))
    native_move(keys, last)
    mouse(keys, False)


def start(controller, topology, query):
    assert controller.start()
    wait_for(lambda: controller.state == State.IDLE or
             len(controller.overlays) == len(topology.monitors) and all(v.isVisible() for v in controller.overlays),
             seconds=7)
    assert controller.state != State.IDLE
    assert controller.frame.topology == topology
    for view in controller.overlays:
        assert query.owned_bounds(view.winId()) == view.mapping.physical
        assert view.windowHandle().screen() is screen_for_mapping(controller.app, view.mapping)


def seam_tiles(layout):
    for a in layout.displays:
        for b in layout.displays:
            left, right = a.physical, b.physical
            if left.right == right.left and min(left.bottom, right.bottom)-max(left.top, right.top) >= 300:
                y = max(left.top, right.top)+120
                seam = left.right
                return ((a, PixelRect(seam-192, y, seam, y+240)), (b, PixelRect(seam, y, seam+192, y+240)))
    return ()


def cursor_signature(conn):
    image = xcb.xfixes_get_cursor_image(conn)
    return image.width, image.height, image.xhot, image.yhot


def cursor_scales(controller, keys, query, topology, display, sample):
    center = (sample.left+94, sample.top+110)
    signatures = []
    with MSS(with_cursor=True) as source:
        xcb.xfixes_query_version(source._impl.conn, xcb.XFIXES_MAJOR_VERSION, xcb.XFIXES_MINOR_VERSION)
        for scale in UI_SCALES:
            controller.apply_preferences(Preferences(settings_scale=275-scale, toolbar_scale=scale,
                                                     mosaic_mode="brush", brush_diameter=46, magnifier=False))
            native_move(keys, center)
            start(controller, topology, query)
            view = next(v for v in controller.overlays if v.mapping == display)
            native_move(keys, (center[0]+2, center[1]))
            wait_for(lambda: view.cursor().shape() == Qt.CursorShape.CrossCursor)
            cross = cursor_signature(source._impl.conn)
            view.selection.pick(sample)
            view.sync_selection()
            native_move(keys, center)
            wait_for(lambda: view.cursor().shape() == Qt.CursorShape.SizeAllCursor)
            QTest.qWait(34)
            move = cursor_signature(source._impl.conn)
            native_move(keys, (sample.left, sample.top))
            wait_for(lambda: view.cursor().shape() == Qt.CursorShape.SizeFDiagCursor)
            QTest.qWait(34)
            resize = cursor_signature(source._impl.conn)
            view.set_tool("mosaic")
            native_move(keys, center)
            wait_for(lambda: view._brush_point == center)
            assert view._brush_radius() == 23
            blank = cursor_signature(source._impl.conn)
            signatures.append((cross, move, resize, blank))
            controller.cancel()
        assert len(set(signatures)) == 1, signatures
    print(f"XFixes width/height/xhot/yhot at all six scales · DPR {display.dpr} · {signatures[0]}", flush=True)


def layout_recovery(controller, sampler, query):
    display_number = os.environ.get("KUROCAPTURE_NESTED_DISPLAY", "78")
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    assert str(runtime).startswith("/tmp/sc-v014-x11.")
    assert os.environ.get("DISPLAY") == f":{display_number}"
    assert os.environ.get("XDG_CURRENT_DESKTOP") == "Xephyr"
    assert Path(os.environ["XAUTHORITY"]) == runtime.parent / "auth"
    initial = sampler.topology()
    simulated_error = RuntimeError("controlled capture failure")
    with patch.object(controller, "_freeze", side_effect=simulated_error):
        assert controller.start()
        wait_for(lambda: controller.state == State.IDLE)
    assert not controller.overlays and controller.frame is None
    start(controller, initial, query)
    ids = [int(view.winId()) for view in controller.overlays]
    try:
        subprocess.run(["xrandr", "--output", "default", "--mode", "1280x1024"], check=True, timeout=5)
        wait_for(lambda: controller.state == State.IDLE and not query.viewable(ids))
        adjusted = sampler.topology()
        assert (adjusted.root.width, adjusted.root.height) == (1280, 1024)
        start(controller, adjusted, query)
        controller.cancel()
    finally:
        subprocess.run(["xrandr", "--output", "default", "--mode", f"{initial.root.width}x{initial.root.height}"],
                       check=True, timeout=5)
    wait_for(lambda: controller.app.primaryScreen().geometry().width() == initial.root.width)
    start(controller, initial, query)
    controller.cancel()


def probe(physical=False, cursor_only=False, layout_change=False, scroll_output=None):
    app = QApplication(["kc-controlled-multiscreen", "-platform", "xcb"])
    app.setQuitOnLastWindowClosed(False)
    keys = Keys()
    keys.xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                               ctypes.c_int, ctypes.c_ulong]
    query = WindowQuery()
    controller = CaptureController(app)
    errors = []
    controller._warn = lambda error: errors.append(str(error))
    old_cursor = QCursor.pos()
    tiles = []
    try:
        QTest.qWait(250)
        with CaptureSession() as sampler, TemporaryDirectory() as output:
            topology = sampler.topology()
            initial = qt_screen_signature(app)
            print("native", topology, "Qt", initial, "virtual",
                  [s.virtualGeometry().getRect() for s in app.screens()], flush=True)
            layout = qt_display_layout(app, topology)
            if physical:
                assert len(layout.displays) > 1
            if scroll_output:
                scroll_on_screen(controller, sampler, keys, query, topology, scroll_output)
                assert not errors, errors
                return
            if layout_change:
                layout_recovery(controller, sampler, query)
                assert len(errors) == 2, errors
                print("X11 mode change, overlay cleanup and next capture passed", flush=True)
                return
            if cursor_only:
                display = layout.displays[0]
                rect = display.physical
                cursor_scales(controller, keys, query, topology, display,
                              PixelRect(rect.left+rect.width//3, rect.top+rect.height//3,
                                        rect.left+rect.width//3+244, rect.top+rect.height//3+204))
                assert not errors, errors
                return
            seam = seam_tiles(layout)
            assert len(layout.displays) >= 2
            locations = seam or tuple((d, PixelRect(d.physical.left+96, d.physical.top+96,
                                                    d.physical.left+288, d.physical.top+336))
                                      for d in layout.displays)
            for i, (display, rect) in enumerate(locations):
                tiles.append(show_tile(app, query, display, rect, i*41))
            QTest.qWait(210)
            for display, tile in zip((d for d, _ in locations), tiles):
                q = tile.native
                part = PixelRect(q.left+32, q.top+38, q.right-28, q.bottom-30)
                reference = tile.pixels[38:-30, 32:-28]
                wait_for(lambda: np.array_equal(sampler.grab_region(part).pixels, reference))
                expected = sampler.grab_region(part).pixels
                native_move(keys, (part.left+12, part.top+13))
                start(controller, topology, query)
                assert controller.overlays and QApplication.activeWindow().mapping == display
                drag(keys, (part.left, part.top), (part.right, part.bottom))
                view = next(v for v in controller.overlays if v.mapping == display)
                assert view.selection.rect == part, (view.selection.rect, part)
                assert np.array_equal(bgr_from_image(view.composed()), expected), "Single-display crop differs"
                target = Path(output)/f"screen-{part.left}.png"
                with patch.object(capture_module, "choose_destination", return_value=target):
                    controller._output(view, "save")
                assert np.array_equal(bgr_from_image(QImage(str(target))), expected), "Saved PNG differs"
                assert controller.state == State.IDLE
                print(f"{screen_for_mapping(app, display).name()} · region {part} · save 0 px", flush=True)
            if seam and seam[0][0].dpr == seam[1][0].dpr:
                boundary = tiles[0].native.right
                y = tiles[0].native.top
                whole = PixelRect(boundary-242, y, boundary+144, y+240)
                span = show_tile(app, query, seam[0][0], whole, 67)
                tiles.append(span)
                cross = PixelRect(boundary-96, y+44, boundary+104, y+202)
                rows, columns = cross.image_slices(whole)
                reference = span.pixels[rows, columns]
                wait_for(lambda: np.array_equal(sampler.grab_region(cross).pixels, reference))
                expected = sampler.grab_region(cross).pixels
                start(controller, topology, query)
                drag(keys, (cross.left, cross.top), (cross.right, cross.bottom))
                left_view, right_view = (next(v for v in controller.overlays if v.mapping == d) for d, _ in seam)
                assert left_view.selection.rect == cross, (left_view.selection.rect, cross)
                assert right_view.preview_owner is left_view
                assert np.array_equal(bgr_from_image(left_view.composed()), expected), "Cross-display crop differs"
                left_view.set_tool("solid")
                left_view.toolbar.set_style(Style(color="#002040"))
                drag(keys, (boundary+16, cross.top+14), (boundary+52, cross.top+63))
                assert len(left_view.document.items) == 1
                composed = bgr_from_image(left_view.composed())
                assert tuple(composed[26, 126]) == (64, 32, 0)
                assert np.array_equal(composed[:, :96], expected[:, :96]), "Unedited screen pixels differ"
                controller._output(left_view, "pin")
                pin = next(iter(controller.pins.windows))
                assert np.array_equal(bgr_from_image(pin.image()), composed), "Pinned pixels differ"
                controller.pins.close()
                assert controller.recapture_last()
                wait_for(lambda: controller.state == State.ADJUSTING and
                         len(controller.overlays) == len(topology.monitors), seconds=7)
                restored = next(v for v in controller.overlays if v.selection.rect is not None)
                assert restored.selection.rect == cross
                controller.cancel()
                span.close()
                span = show_tile(app, query, seam[0][0], whole, 67)
                tiles.append(span)
                wait_for(lambda: np.array_equal(sampler.grab_region(cross).pixels, reference))
                start(controller, topology, query)
                drag(keys, (cross.right, cross.bottom), (cross.left, cross.top))
                other = next(v for v in controller.overlays if v.mapping == seam[1][0])
                assert other.selection.rect == cross
                assert np.array_equal(bgr_from_image(other.composed()), expected)
                controller.cancel()
                print(f"Cross-screen region {cross} · crop, annotation, pin and recapture 0 px", flush=True)
            elif seam:
                (left, a), (right, b) = seam
                for display, begin, end in ((left, (a.right-82, a.top+55), (b.left+58, b.top+135)),
                                            (right, (b.left+82, b.top+55), (a.right-58, a.top+135))):
                    start(controller, topology, query)
                    drag(keys, begin, end)
                    view = next(v for v in controller.overlays if v.mapping == display)
                    assert display.physical.contains(view.selection.rect)
                    assert not any(v.preview_owner for v in controller.overlays)
                    controller.cancel()
                print("Mixed-DPR drags stay on their starting display", flush=True)
            assert qt_screen_signature(app) == initial and sampler.topology() == topology
            assert not errors, errors
    finally:
        controller.close(wait=True)
        for tile in tiles:
            tile.close()
        QCursor.setPos(old_cursor)
        query.close()
        keys.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--physical", action="store_true")
    parser.add_argument("--cursor-only", action="store_true")
    parser.add_argument("--layout-change", action="store_true")
    parser.add_argument("--scroll-output")
    parser.add_argument("--scroll-fixture")
    args = parser.parse_args()
    if args.scroll_fixture:
        scroll_fixture(args.scroll_fixture)
    else:
        assert args.physical or os.environ.get("KUROCAPTURE_TEST_X11") == "1"
        probe(args.physical, args.cursor_only, args.layout_change, args.scroll_output)
