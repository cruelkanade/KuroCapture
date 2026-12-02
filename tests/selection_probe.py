"""Controlled X11 interaction and performance probe with synthetic pixels."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QCursor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kurocapture.annotation.document import Annotation, Style
from kurocapture.capture import controller as capture_module
from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.grab import CaptureSession
from kurocapture.capture.selection import handles
from kurocapture.geometry import PixelRect
from kurocapture.ipc import CommandServer, send_command
from kurocapture.ui.images import bgr_from_image, image_from_bgr
from test_capture_x11 import PatternWindow, _native_window_bounds
from test_ocr import _image

LEFT = Qt.MouseButton.LeftButton
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
KEY = Qt.Key


def wait_for(predicate, seconds=4):
    timeout = monotonic() + seconds
    while monotonic() < timeout:
        if predicate():
            return
        QTest.qWait(2)
    raise AssertionError("Timed out waiting for the Qt/X11 condition")


def px_rect(native, scale, a, b):
    return PixelRect(native.left + round(a.x()*scale), native.top + round(a.y()*scale),
                     native.left + round(b.x()*scale), native.top + round(b.y()*scale))


def open_view(controller):
    assert controller.start()
    assert not controller.start()
    wait_for(lambda: bool(controller.overlays))
    return controller.overlays[0]


def crop_fixture(window, native, expected):
    return window.pattern[expected.image_slices(native)]


def drag(view, start, end):
    QTest.mousePress(view, LEFT, pos=start)
    QTest.mouseMove(view, end)
    QTest.mouseRelease(view, LEFT, pos=end)


def compare_qt(actual, expected):
    np.testing.assert_array_equal(bgr_from_image(actual), expected)


def compare_external_clipboard(expected):
    child = subprocess.Popen([sys.executable, "-c", """
import hashlib
from PySide6.QtWidgets import QApplication
from kurocapture.ui.images import bgr_from_image
app = QApplication(["clipboard-reader", "-platform", "xcb"])
print(hashlib.sha256(bgr_from_image(app.clipboard().image()).tobytes()).hexdigest())
"""], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_for(lambda: child.poll() is not None)
        out, error = child.communicate()
        assert child.returncode == 0, error
        assert out.strip() == hashlib.sha256(expected.tobytes()).hexdigest()
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate()


def main_probe(app, controller, window, tmp):
    scale = app.primaryScreen().devicePixelRatio()
    native = _native_window_bounds(window)
    view = open_view(controller)
    overlay_native = _native_window_bounds(view)
    l, t = view.geometry().left(), view.geometry().top()
    start, end = QPoint(120-l, 112-t), QPoint(240-l, 192-t)
    QTest.mouseMove(view, start)
    assert view.hover == native, (view.hover, native)
    QTest.mouseClick(view, LEFT, pos=start)
    assert view.selection.rect == native
    QTest.keyClick(view, KEY.Key_A, CTRL)
    assert view.selection.rect == view.mapping.physical
    QTest.keyClick(view, KEY.Key_R)
    drag(view, end, start)
    initial = px_rect(overlay_native, scale, start, end)
    assert view.selection.rect == initial
    for part, (x, y) in handles(initial).items():
        view.selection.pick(initial)
        view.sync_selection()
        anchor = QPoint(round((x - overlay_native.left)/scale), round((y - overlay_native.top)/scale))
        d = round(8*scale)
        drag(view, anchor, anchor + QPoint(8, 8))
        expected = PixelRect(initial.left + (d if "w" in part else 0),
                             initial.top + (d if "n" in part else 0),
                             initial.right + (d if "e" in part else 0),
                             initial.bottom + (d if "s" in part else 0))
        assert view.selection.rect == expected
    view.selection.pick(initial)
    view.sync_selection()
    center = (start + end) / 2
    drag(view, center, center + QPoint(8, 8))
    moved = PixelRect(initial.left+d, initial.top+d, initial.right+d, initial.bottom+d)
    assert view.selection.rect == moved
    QTest.keyClick(view, KEY.Key_Right)
    QTest.keyClick(view, KEY.Key_Down, SHIFT)
    expected = PixelRect(moved.left+1, moved.top, moved.right+1, moved.bottom+1)
    assert view.selection.rect == expected
    target = crop_fixture(window, native, expected)
    compare_qt(view.composed(preview=True), target)
    QTest.keyClick(view, KEY.Key_C, CTRL)
    assert controller.state == State.IDLE
    compare_qt(app.clipboard().image(), target)
    compare_external_clipboard(target)

    view = open_view(controller)
    drag(view, start, end)
    view.toolbar.menu_actions["solid"].trigger()
    a, b = start + QPoint(14, 14), start + QPoint(44, 44)
    drag(view, a, b)
    covered = px_rect(overlay_native, scale, a, b)
    expected_annotated = crop_fixture(window, native, initial).copy()
    expected_annotated[covered.image_slices(initial)] = 24
    compare_qt(view.composed(preview=True), expected_annotated)
    with CaptureSession() as session:
        middle = PixelRect(covered.left+3, covered.top+3, covered.left+11, covered.top+11)
        wait_for(lambda: bool(np.all(session.grab_region(middle).pixels == 24)))
    QTest.keyClick(view, KEY.Key_C, CTRL)
    compare_qt(app.clipboard().image(), expected_annotated)

    for kind in ("solid", "mosaic"):
        view = open_view(controller)
        drag(view, start, end)
        view.set_tool(kind)
        toolbar = view.toolbar
        toolbar.area_mode.setCurrentIndex(toolbar.area_mode.findData("brush"))
        toolbar.diameter.setValue(12)
        toolbar.block.setValue(10)
        a = start + QPoint(14, 30)
        b = end - QPoint(14, 50)
        drag(view, a, b)
        stroke, = view.document.items
        p1, p2 = (view.pixel_point(point.toPointF()) for point in (a, b))
        assert (stroke.points[0], stroke.points[-1]) == (p1, p2) and stroke.style.diameter == 12
        original = crop_fixture(window, native, initial)
        output = bgr_from_image(view.composed(preview=True)).copy()
        np.testing.assert_array_equal(output[:10], original[:10])
        np.testing.assert_array_equal(output[-10:], original[-10:])
        for x in range(p1[0], p2[0] + 1):
            y = round(p1[1] + (p2[1] - p1[1]) * (x - p1[0]) / (p2[0] - p1[0]))
            actual = output[y-initial.top, x-initial.left]
            if kind == "solid":
                assert np.all(actual == 24)
            else:
                # The centerline must be continuously covered, even with one move event.
                assert not np.array_equal(actual, original[y-initial.top, x-initial.left])
        view.undo()
        compare_qt(view.composed(), original)
        view.redo()
        QTest.keyClick(view, KEY.Key_C, CTRL)
        compare_qt(app.clipboard().image(), output)

    # Move the synthetic window to the root edge, then select against that edge.
    window.move(l, t)
    app.sync()
    QTest.qWait(75)
    edge_native = _native_window_bounds(window)
    for action in ("save", "pin"):
        view = open_view(controller)
        drag(view, QPoint(0, 8), QPoint(144, 96))
        expected = px_rect(overlay_native, scale, QPoint(0, 8), QPoint(144, 96))
        assert view.selection.rect == expected, (view.selection.rect, expected)
        pixels = crop_fixture(window, edge_native, expected)
        if action == "save":
            filename = tmp / "edge.png"
            capture_module.choose_destination = lambda _parent: filename
            QTest.keyClick(view, KEY.Key_S, CTRL)
            compare_qt(QImage(str(filename)), pixels)
        else:
            QTest.keyClick(view, KEY.Key_T, CTRL)
            pin = next(iter(controller.pins.windows))
            compare_qt(pin.image(), pixels)

    # Put an actual mapped pin over the source and verify it was excluded, then restored.
    window.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
    window.move(l + 90, t + 90)
    window.show()
    QTest.qWait(85)
    managed_native = _native_window_bounds(window)
    pin.move(window.pos() + QPoint(16, 16))
    pin.raise_()
    app.sync()
    QTest.qWait(90)
    pin_native = _native_window_bounds(pin)
    px = PixelRect(pin_native.left+3, pin_native.top+3, pin_native.left+5, pin_native.top+5)
    assert managed_native.contains(px)
    with CaptureSession() as session:
        mapped = session.grab_region(px).pixels
        assert not np.array_equal(mapped, crop_fixture(window, managed_native, px))
    view = open_view(controller)
    assert not pin.isVisible()
    np.testing.assert_array_equal(controller.frame.crop(px), crop_fixture(window, managed_native, px))
    app.clipboard().setText("synthetic untouched")
    QTest.keyClick(view, KEY.Key_Escape)
    assert pin.isVisible() and app.clipboard().text() == "synthetic untouched"
    pin.close()
    QTest.qWait(30)
    assert not controller.pins.windows
    screen = app.primaryScreen().geometry()
    window.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint |
                          Qt.WindowType.X11BypassWindowManagerHint)
    window.move(screen.right() - window.width() + 1, screen.bottom() - window.height() + 1)
    window.show()
    app.sync()
    QTest.qWait(80)
    corner = _native_window_bounds(window)
    view = open_view(controller)
    near, far = QPoint(view.width()-92, view.height()-72), QPoint(view.width()-1, view.height()-1)
    drag(view, far, near)
    expected = PixelRect(overlay_native.left + round(near.x()*scale),
                         overlay_native.top + round(near.y()*scale),
                         overlay_native.right, overlay_native.bottom)
    assert view.selection.rect == expected, (view.selection.rect, expected)
    QTest.keyClick(view, KEY.Key_Enter)
    compare_qt(app.clipboard().image(), crop_fixture(window, corner, expected))
    return {"DPR": scale, "region": [expected.width, expected.height], "offset_error_px": 0,
            "size_error_px": 0, "pixel_diff": 0, "handles": 8, "visible_pin_excluded": True,
            "native_brush": ["solid", "mosaic"]}


def _rss_kib():
    return int(re.search(r"^VmRSS:\s+(\d+)", Path("/proc/self/status").read_text(), re.M)[1])


def _stats(values):
    return {"n": len(values), "mean_ms": round(mean(values), 2),
            "p95_ms": round(sorted(values)[ceil(len(values)*.95)-1], 2)}


def benchmark(app, controller, window, tmp):
    native = _native_window_bounds(window)
    sample = PixelRect(native.left, native.top+20, native.left+16, native.top+36)
    expected_sample = crop_fixture(window, native, sample)
    cursor_before = QCursor.pos()
    outside = app.primaryScreen().geometry().bottomRight() - QPoint(14, 14)
    stamps = {}
    controller.measured.connect(lambda name, ms: stamps.update({name: perf_counter(), name+"_ms": ms}))
    measures = {key: [] for key in ("ipc_dispatch", "setup", "hide", "mss_init", "conversion", "overlay_create",
                                   "ipc_freeze", "native", "windows", "freeze_visible", "entry", "drag_repaint",
                                   "selection_release", "resize_repaint", "annotation_repaint", "compose",
                                   "clipboard", "ocr")}
    server = CommandServer(lambda _command: (controller.start(), None)[1])
    path = tmp / "capture.sock"
    server.listen(path)
    captured = []
    rss = []
    cancel_rss = []
    try:
        with ThreadPoolExecutor(max_workers=1) as client, CaptureSession() as sampler:
            for index in range(22):
                # Leaving the pointer over the fixture highlights it instead of dimming it.
                QCursor.setPos(outside)
                app.sync()
                QTest.qWait(3)
                stamps.clear()
                begin = perf_counter()
                sent = client.submit(send_command, path, "capture")
                try:
                    wait_for(lambda: bool(controller.overlays) and "paint" in stamps)
                except AssertionError as error:
                    issue = getattr(controller, "_alert", None)
                    raise AssertionError(
                        f"capture {index}: {controller.state}, sample tags {sorted(stamps)}, "
                        f"IPC {sent.exception(timeout=3)!s}, alert {issue.text() if issue else ''}"
                    ) from error
                sent.result(timeout=3)
                try:
                    wait_for(lambda: not np.array_equal(sampler.grab_region(sample).pixels, expected_sample))
                except AssertionError as error:
                    view = controller.overlays[0]
                    from kurocapture.platform.windows import WindowQuery
                    query = WindowQuery()
                    try:
                        raise AssertionError(
                            f"capture {index}: paint fired but sentinel unchanged; "
                            f"mapped={query.is_viewable(view.winId())}, stacking={query.stacking()[:4]}"
                        ) from error
                    finally:
                        query.close()
                exposed = perf_counter()
                view = controller.overlays[0]
                start, end = QPoint(125, 120), QPoint(250, 195)
                QTest.mousePress(view, LEFT, pos=start)
                t = perf_counter()
                QTest.mouseMove(view, end)
                view.repaint()
                drag_time = (perf_counter()-t)*1000
                t = perf_counter()
                QTest.mouseRelease(view, LEFT, pos=end)
                released = (perf_counter()-t)*1000
                QTest.mousePress(view, LEFT, pos=end)
                t = perf_counter()
                QTest.mouseMove(view, end + QPoint(8, 8))
                view.repaint()
                resize_time = (perf_counter()-t)*1000
                QTest.mouseRelease(view, LEFT, pos=end+QPoint(8, 8))
                view.set_tool("pen")
                QTest.mousePress(view, LEFT, pos=start+QPoint(15, 15))
                t = perf_counter()
                QTest.mouseMove(view, end-QPoint(16, 16))
                view.repaint()
                annotation = (perf_counter()-t)*1000
                QTest.mouseRelease(view, LEFT, pos=end-QPoint(16, 16))
                view._cache = None
                immediate = view.composed()
                QTest.keyClick(view, KEY.Key_C, CTRL)
                assert controller.state == State.IDLE
                if index >= 2:
                    for key, value in {
                        "ipc_dispatch": (stamps["setup"]-begin)*1000-stamps["setup_ms"],
                        **{key: stamps[key+"_ms"] for key in (
                            "setup", "hide", "mss_init", "conversion", "overlay_create")},
                        "ipc_freeze": (stamps["freeze"]-begin)*1000,
                        "native": stamps["native_ms"], "windows": stamps["windows_ms"],
                        "freeze_visible": (exposed-stamps["freeze"])*1000,
                        "entry": (exposed-begin)*1000, "drag_repaint": drag_time,
                        "selection_release": released,
                        "resize_repaint": resize_time, "annotation_repaint": annotation,
                        "compose": stamps["render_ms"], "clipboard": stamps["clipboard_ms"],
                    }.items():
                        measures[key].append(value)
                if index in (1, 6, 11, 16, 21):
                    count = index - 1
                    if 0 < count <= 15:
                        captured.append(controller.pins.add(immediate))
                    QTest.qWait(18)
                    rss.append([count, len(captured), _rss_kib()])
                # After the first pin, move all test pins away from the sentinel pixel.
                for i, pin in enumerate(captured):
                    pin.move(510 + 24*i, 220 + 38*i)
                QTest.qWait(8)
            for pin in captured:
                pin.close()
            QTest.qWait(30)
            rss.append([20, 0, _rss_kib()])
            cancel_rss.append([0, _rss_kib()])
            for index in range(1, 11):
                view = open_view(controller)
                QTest.keyClick(view, KEY.Key_Escape)
                QTest.qWait(20)
                assert controller.state == State.IDLE and controller.frame is None and not controller.overlays
                if index % 5 == 0:
                    cancel_rss.append([index, _rss_kib()])
        image = image_from_bgr(_image("KuroCapture sample.\nSecond line.", "DejaVu Sans", 24, False))
        for _ in range(5):
            begin = perf_counter()
            controller._open_ocr(image)
            dialog = next(iter(controller.ocr_windows))
            wait_for(lambda: "Second line." in dialog.text.toPlainText(), seconds=10)
            measures["ocr"].append((perf_counter()-begin)*1000)
            dialog.close()
            QTest.qWait(12)
    finally:
        server.close()
        QCursor.setPos(cursor_before)
    return {"timings": {key: _stats(samples) for key, samples in measures.items()},
            "rss_kib": rss, "cancel_rss_kib": cancel_rss}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    app = QApplication(["selection-probe", "-platform", "xcb"])
    app.setQuitOnLastWindowClosed(False)
    window = PatternWindow(app.primaryScreen().devicePixelRatio())
    window.move(80, 80)
    window.show()
    QTest.qWait(110)
    controller = CaptureController(app)
    original_widgets = app.topLevelWidgets
    app.topLevelWidgets = lambda: [w for w in original_widgets() if w is not window]
    try:
        with TemporaryDirectory(prefix="sc-ui-", dir="/tmp") as work:
            fn = benchmark if args.benchmark else main_probe
            print(json.dumps(fn(app, controller, window, Path(work)), ensure_ascii=False))
    finally:
        controller.close()
        window.close()


if __name__ == "__main__":
    main()
