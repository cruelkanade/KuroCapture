"""Verify native cursor pixels on a synthetic, isolated X11 window."""

import ctypes as C
from dataclasses import replace
import json
import os
import shutil
import subprocess
import sys

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.grab import CaptureSession
from kurocapture.capture.stitch import ScrollState
from kurocapture.geometry import PixelRect
from kurocapture.platform.windows import WindowQuery
from kurocapture.services.storage import Storage
from kurocapture.ui.images import bgr_from_image
from scroll_probe import NativeWheel, wait_for


BACKGROUND = (120, 80, 40)
SIZES = (24, 48, 72, 96)


class XcursorImage(C.Structure):
    _fields_ = ([(name, C.c_uint32) for name in ("version", "size", "width", "height", "xhot", "yhot", "delay")]
                + [("pixels", C.POINTER(C.c_uint32))])


class NativeCursor(NativeWheel):
    def __init__(self):
        super().__init__()
        self.lib = C.CDLL("libXcursor.so.1")
        self.lib.XcursorImageCreate.argtypes = [C.c_int, C.c_int]
        self.lib.XcursorImageCreate.restype = C.POINTER(XcursorImage)
        self.lib.XcursorImageDestroy.argtypes = [C.POINTER(XcursorImage)]
        self.lib.XcursorImageLoadCursor.argtypes = [C.c_void_p, C.POINTER(XcursorImage)]
        self.lib.XcursorImageLoadCursor.restype = C.c_ulong
        self.x11.XDefineCursor.argtypes = [C.c_void_p, C.c_ulong, C.c_ulong]
        self.x11.XFreeCursor.argtypes = [C.c_void_p, C.c_ulong]

    def show(self, window, size, point, *, alternate=False):
        image = self.lib.XcursorImageCreate(size, size)
        assert image
        try:
            data = image.contents
            data.xhot, data.yhot = 5, 7
            pixels = np.ctypeslib.as_array(data.pixels, shape=(size*size,)).reshape(size, size)
            pixels.fill(0)
            pixels[:size//2, :size//2] = 0xff50a0d0 if alternate else 0xffdc5818
            pixels[size//2:, :] = 0x8064321e
            cursor = self.lib.XcursorImageLoadCursor(self.conn, image)
        finally:
            self.lib.XcursorImageDestroy(image)
        assert cursor
        self.x11.XDefineCursor(self.conn, window, cursor)
        self.x11.XFreeCursor(self.conn, cursor)
        # Move off the previous position without activating the shell hot corner.
        self.xtst.XTestFakeMotionEvent(self.conn, -1, point[0]+13, point[1]+17, 0)
        self.xtst.XTestFakeMotionEvent(self.conn, -1, *point, 0)
        self.x11.XSync(self.conn, 0)
        QTest.qWait(45)


def expected(region, size=0, point=(0, 0), *, alternate=False):
    frame = np.full((region.height, region.width, 3), BACKGROUND, np.uint8)
    columns = np.arange(region.left, region.right)[None, :] - (point[0]-5)
    rows = np.arange(region.top, region.bottom)[:, None] - (point[1]-7)
    frame[(rows >= 0) & (rows < size//2) & (columns >= 0) & (columns < size//2)] = (
        (208, 160, 80) if alternate else (24, 88, 220))
    frame[(rows >= size//2) & (rows < size) & (columns >= 0) & (columns < size)] = (90, 90, 120)
    return frame


def select(controller, area):
    wait_for(lambda: bool(controller.overlays))
    overlay = controller.overlays[0]
    overlay.selection.pick(area)
    overlay.sync_selection()
    return overlay


def assert_cursor(sampler, size, point):
    sprite = sampler.sample_cursor()
    x, y = point
    bounds = PixelRect(x-5, y-7, x-5+size, y-7+size)
    assert sprite.bounds == bounds, (sprite.bounds, bounds)


def verify_gif(controller, tool, xid, area, start, end, *, include):
    controller.apply_preferences(replace(controller.preferences, capture_cursor=False, gif_cursor=include))
    assert controller.start()
    overlay = select(controller, area)
    controller._output(overlay, "gif")
    wait_for(lambda: controller.state == State.GIF_RECORDING)

    spooled = []

    def measured(name, ms):
        if name == "gif_spool":
            spooled.append(ms)

    controller.measured.connect(measured)
    tool.show(xid, 48, start)
    with CaptureSession() as sampler:
        assert_cursor(sampler, 48, start)
    controller.gif_panel.buttons["start"].click()
    wait_for(lambda: len(spooled) >= 2)
    tool.show(xid, 72, end, alternate=True)
    already_spooled = len(spooled)
    wait_for(lambda: len(spooled) >= already_spooled+2)
    controller.gif_panel.buttons["finish"].click()
    wait_for(lambda: controller.state == State.GIF_PREVIEW, seconds=12)
    controller.measured.disconnect(measured)
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-threads", "1", "-i", str(controller.gif_result.path),
                                   "-f", "rawvideo", "-pix_fmt", "bgr24", "-threads", "1", "-"], timeout=8)
    frames = np.frombuffer(raw, np.uint8).reshape((-1, area.height, area.width, 3))
    if include:
        final = expected(area, 72, end, alternate=True)
        source = sorted(controller.gif_result.path.parent.glob("frame-*.png"))
        np.testing.assert_array_equal(cv2.imread(str(source[-1])), final, err_msg="Source cursor frame")
        np.testing.assert_array_equal(frames[0], expected(area, 48, start), err_msg="First recorded cursor")
        colors = np.unique(frames[-1].reshape(-1, 3), axis=0).tolist()
        np.testing.assert_array_equal(frames[-1], final, err_msg=f"Changed recorded cursor, decoded colors={colors}")
    else:
        assert np.all(frames == BACKGROUND)
    count = controller.gif_result.frames
    controller.cancel()
    return count


def probe(app):
    page = subprocess.Popen([sys.executable, __file__, "--page"], stdout=subprocess.PIPE, text=True)
    tool = NativeCursor()
    query = WindowQuery()
    controller = CaptureController(app)
    controller.storage = Storage()
    try:
        xid = int(page.stdout.readline())
        root = query.owned_bounds(xid)
        area = PixelRect(root.left+45, root.top+40, root.left+330, root.top+240)
        at_edge = area.left+2, area.top+2
        second = area.left+150, area.top+62
        controller.apply_preferences(replace(controller.preferences, capture_cursor=True))
        with CaptureSession() as sampler:
            for size in SIZES:
                # The hotspot can be outside the crop even though the sprite overlaps it.
                pt = (at_edge[0]-4, at_edge[1]-4) if size == 96 else at_edge
                tool.show(xid, size, pt)
                assert_cursor(sampler, size, pt)
                assert controller.start()
                editor = select(controller, area)
                np.testing.assert_array_equal(controller.frame.pixels[area.image_slices(controller.frame.bounds)],
                                              expected(area))
                np.testing.assert_array_equal(bgr_from_image(editor.composed()), expected(area, size, pt))
                controller._output(editor, "copy")
                np.testing.assert_array_equal(bgr_from_image(app.clipboard().image()), expected(area, size, pt))
                wait_for(lambda: controller.state == State.IDLE)

        tool.show(xid, 24, at_edge)
        assert controller.schedule_delay(1)
        tool.show(xid, 72, second, alternate=True)
        editor = select(controller, area)
        np.testing.assert_array_equal(bgr_from_image(editor.composed()), expected(area, 72, second, alternate=True))
        controller.cancel()

        controller.apply_preferences(replace(controller.preferences, capture_cursor=False))
        assert controller.start()
        editor = select(controller, area)
        np.testing.assert_array_equal(bgr_from_image(editor.composed()), expected(area))
        controller.cancel()

        controller.apply_preferences(replace(controller.preferences, capture_cursor=True, gif_cursor=True))
        tool.show(xid, 96, second)
        assert controller.start()
        editor = select(controller, area)
        assert controller.frame.cursor is not None
        scroll_frames = []
        controller.measured.connect(lambda name, ms: scroll_frames.append(ms) if name == "scroll_capture" else None)
        controller._output(editor, "scroll")
        wait_for(lambda: len(scroll_frames) >= 2)
        tool.show(xid, 24, at_edge)
        wait_for(lambda: len(scroll_frames) >= 4)
        latest = controller.scroll_job.latest()
        assert latest.state is ScrollState.WAITING and latest.height == area.height
        assert np.all(latest.pixels == BACKGROUND)
        controller.scroll_panel._finish()
        wait_for(lambda: controller.result is not None)
        np.testing.assert_array_equal(controller.result.editor.snapshot.pixels, expected(area))
        controller.cancel()
        gifs = None
        if shutil.which("ffmpeg"):
            center = area.left+65, area.top+65
            gifs = {name: verify_gif(controller, tool, xid, area, center, second, include=on)
                    for name, on in (("with_cursor", True), ("without_cursor", False))}
        print(json.dumps({"dpr": app.primaryScreen().devicePixelRatio(), "sizes": SIZES,
                          "ordinary_and_delayed_pixel_exact": True, "scroll_clean": True, "GIF_frames": gifs}))
    finally:
        controller.close(wait=True)
        query.close()
        tool.close()
        page.terminate()
        page.wait(timeout=4)


if __name__ == "__main__":
    assert os.environ.get("KUROCAPTURE_TEST_X11") == "1"
    app = QApplication(["kurocapture-cursor-probe", "-platform", "xcb"])
    app.setQuitOnLastWindowClosed(False)
    if "--page" in sys.argv:
        window = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.X11BypassWindowManagerHint)
        window.setStyleSheet("background: rgb(40, 80, 120);")
        window.setGeometry(88, 100, 420, 350)
        window.show()
        app.sync()
        QTest.qWait(300)
        print(int(window.winId()), flush=True)
        raise SystemExit(app.exec())
    probe(app)
