import json
import os
import re
import subprocess
import sys
from pathlib import Path
from statistics import mean
from time import perf_counter

import numpy as np
import pytest
from mss import MSS
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from kurocapture.capture.grab import CaptureSession
from kurocapture.geometry import LogicalRect, PixelRect
from kurocapture.platform.x11 import qt_display_layout


class PatternWindow(QWidget):
    def __init__(self, scale):
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.X11BypassWindowManagerHint
        super().__init__(None, flags)
        height, width = round(192 * scale), round(320 * scale)
        y, x = np.indices((height, width))
        self.pattern = np.stack(((7 * x + 3 * y) % 251, (x + 11 * y) % 253,
                                 (13 * x + y) % 255), -1).astype(np.uint8)
        self.image = QImage(self.pattern.data, width, height, 3 * width, QImage.Format.Format_BGR888)
        self.image.setDevicePixelRatio(scale)
        self.resize(320, 192)
        marker = QPixmap(32, 32)
        marker.fill(QColor("#ff00ff"))
        self.setCursor(QCursor(marker, 16, 16))

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.drawImage(0, 0, self.image)


def _native_window_bounds(window):
    info = subprocess.check_output(["xwininfo", "-id", hex(window.winId())], text=True, timeout=4)
    keys = ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height")
    x, y, w, h = [int(re.search(fr"{key}:\s+(-?\d+)", info)[1]) for key in keys]
    return PixelRect(x, y, x + w, y + h)


def _rss_kib():
    return int(re.search(r"^VmRSS:\s+(\d+)", Path("/proc/self/status").read_text(), re.M)[1])


def _compare_cursor(app, window, session, region, expected):
    target = window.mapToGlobal(window.rect().center())
    with MSS(with_cursor=True) as positive_control:
        assert positive_control.with_cursor
        # Keep the positive and negative captures adjacent on the shared desktop.
        for _ in range(8):
            QCursor.setPos(target)
            app.sync()
            QTest.qWait(20)
            shot = np.asarray(positive_control.grab((region.left, region.top, region.right, region.bottom)))
            marker = np.all(shot[:, :, :3] == (255, 0, 255), axis=2)
            if np.count_nonzero(marker) == 1024:
                np.testing.assert_array_equal(session.grab_region(region).pixels, expected)
                return int(np.count_nonzero(np.any(shot[:, :, :3] != expected, axis=2)))
    raise AssertionError(f"Could not capture the test cursor at {target}; pointer is at {QCursor.pos()}")


def _measure(session):
    root = session.topology().root
    sizes = dict.fromkeys([(min(320, root.width), min(240, root.height)),
                           (min(1280, root.width), min(720, root.height)), (root.width, root.height)])
    timings = []
    for w, h in sizes:
        rect = PixelRect(root.left, root.top, root.left + w, root.top + h)
        for _ in range(10):
            session.grab_region(rect)
        durations = []
        for _ in range(60):
            start = perf_counter()
            session.grab_region(rect)
            durations.append((perf_counter() - start) * 1000)
        timings.append({"size": [w, h], "mean_ms": round(mean(durations), 3),
                        "p95_ms": round(sorted(durations)[56], 3)})
    rss = [[0, _rss_kib()]]
    for frame_index in range(1, 301):
        session.grab_region(root)
        if frame_index % 50 == 0:
            rss.append([frame_index, _rss_kib()])
    return {"root_px": [root.width, root.height], "timings": timings, "rss_kib": rss,
            "mss_backend_notes": session.backend_notes}


def probe():
    app = QApplication(["kurocapture-capture-probe", "-platform", "xcb"])
    screen = app.primaryScreen()
    scale = screen.devicePixelRatio()
    previous_cursor = QCursor.pos()
    window = PatternWindow(scale)
    window.move(screen.geometry().x() + 64, screen.geometry().y() + 64)
    window.show()
    app.sync()
    QTest.qWait(120)
    try:
        native = _native_window_bounds(window)
        assert (native.height, native.width) == window.pattern.shape[:2]
        with CaptureSession() as session:
            frozen = session.grab_desktop()
            layout = qt_display_layout(app, frozen.topology)
            assert layout.to_root_pixels(
                LogicalRect(0, 0, window.width(), window.height()).translated(
                    *window.mapToGlobal(QPointF(0, 0)).toTuple()
                )
            ) == native
            expected = PixelRect(native.left + 13, native.top + 17, native.right - 19, native.bottom - 23)
            top_left = window.mapToGlobal(QPointF(13 / scale, 17 / scale))
            bottom_right = window.mapToGlobal(QPointF((native.width - 19) / scale, (native.height - 23) / scale))
            region = layout.to_root_pixels(LogicalRect(*top_left.toTuple(), *bottom_right.toTuple()))
            assert region == expected
            pixels = window.pattern[17:-23, 13:-19]
            np.testing.assert_array_equal(session.grab_region(region, expected=frozen.topology).pixels, pixels)
            np.testing.assert_array_equal(frozen.crop(region), pixels)
            monitor_index = next(i for i, m in enumerate(frozen.topology.monitors) if m.bounds.contains(native))
            np.testing.assert_array_equal(session.grab_monitor(monitor_index).crop(region), pixels)
            cursor_pixels = _compare_cursor(app, window, session, region, pixels)
            return {"qt_dpr": scale, "root_px": [frozen.bounds.width, frozen.bounds.height],
                    "monitor_count": len(frozen.topology.monitors), "region_px": [region.width, region.height],
                    "cursor_control_diff_pixels": cursor_pixels, "offset_error_px": 0, "size_error_px": 0,
                    "mss_backend_notes": session.backend_notes}
    finally:
        QCursor.setPos(previous_cursor)
        window.close()
        app.sync()


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires an X11 desktop")
@pytest.mark.parametrize("scale", ["1", "1.25"])
def test_real_x11_native_pixels_and_cursor(scale):
    result = subprocess.run([sys.executable, __file__], env={**os.environ, "QT_SCALE_FACTOR": scale},
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    print(result.stdout.strip())


if __name__ == "__main__":
    if "--benchmark" in sys.argv:
        with CaptureSession() as session:
            metrics = _measure(session)
    else:
        metrics = probe()
    print(json.dumps(metrics, ensure_ascii=False))
