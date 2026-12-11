"""Exercise maximum-size synthetic long captures through the real Qt result window."""

import json
import os
from pathlib import Path
import resource
import subprocess
import sys
from time import perf_counter

import numpy as np
from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea

from kurocapture.annotation.document import Annotation, AnnotationDocument, Style
from kurocapture.capture import controller as capture
from kurocapture.capture.grab import CaptureTopology
from kurocapture.capture.recent import CaptureRegion, RecentCapture
from kurocapture.geometry import DisplayLayout, DisplayMapping, LogicalRect, PixelRect


def probe(path, platform):
    app = QApplication(["kurocapture-long-output-test", "-platform", platform])
    app.setQuitOnLastWindowClosed(False)
    height, width = 60_000, 1066
    dimensions = QSize(width, height)
    pixels = np.empty((height, width, 3), dtype=np.uint8)
    pixels[:] = (41, 77, 121)
    pixels[::97, :, 0] = 201
    pixels[-200:] = (51, 99, 151)
    pixels.setflags(write=False)
    screen = app.primaryScreen()
    w, h = screen.geometry().width(), screen.geometry().height()
    dpr = screen.devicePixelRatio()
    physical = PixelRect(0, 0, round(w*dpr), round(h*dpr))
    rect = PixelRect(0, 0, min(width, physical.width), 250)
    display = DisplayMapping(LogicalRect(0, 0, w, h), physical, dpr)
    area = CaptureRegion(rect, CaptureTopology(physical, ()), DisplayLayout((display,)))
    document = AnnotationDocument()
    document.add(Annotation("solid", ((10, height-40), (30, height-20)), Style(color="#000000")))
    snapshot = RecentCapture(area, PixelRect(0, 0, width, height), pixels, document, True)
    controller = capture.CaptureController(app)
    original_destination = capture.choose_destination
    metrics = {"platform": platform, "size": [width, height]}

    def check_pixels(image):
        assert image.size() == dimensions and image.depth() == 32
        data = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(height, image.bytesPerLine())
        data = data[:, :width*4].reshape(height, width, 4)[:, :, :3]
        for start in range(0, height, 240):
            expected = pixels[start:start+240].copy()
            if start+240 == height:
                expected[-40:-20, 10:30] = 0
            np.testing.assert_array_equal(data[start:start+240], expected)

    def editor():
        controller._show_result(snapshot)
        assert controller.result.editor.snapshot.partial
        QTest.qWait(20)
        return controller.result.editor

    def record(name, begin):
        metrics[f"{name}_ms"] = round((perf_counter()-begin)*1000, 2)

    try:
        begin = perf_counter()
        view = editor()
        scroll = controller.result.findChild(QScrollArea, "resultViewport")
        scrollbar = scroll.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        QTest.qWait(40)
        y = round((height-32)/dpr) - scrollbar.value()
        sample = scroll.viewport().grab(QRect(0, y, 80, 8)).toImage()
        assert sample.pixelColor(15, 2).name() == "#000000"
        assert sample.pixelColor(50, 2).name() == "#976333"
        record("preview", begin)

        capture.choose_destination = lambda _overlay: path
        begin = perf_counter()
        controller._output(view, "save")
        record("save_png", begin)
        assert path.is_file() and controller.result is None
        QTest.qWait(20)
        check_pixels(QImage(str(path)))

        view = editor()
        begin = perf_counter()
        controller._output(view, "copy")
        assert controller.result is None
        record("copy", begin)
        check_pixels(app.clipboard().image())
        if platform == "xcb":
            begin = perf_counter()
            check_external_clipboard()
            record("paste_external", begin)
        app.clipboard().clear()
        QTest.qWait(20)

        view = editor()
        begin = perf_counter()
        controller._output(view, "pin")
        assert controller.result is None
        pin, = controller.pins.windows
        QTest.qWait(20)
        assert pin.isVisible() and 1 <= pin.height() <= screen.availableGeometry().height()
        record("pin", begin)
        check_pixels(pin.image())
        begin = perf_counter()
        jpeg = pin.save(path.with_suffix(".jpg"))
        assert QImageReader(str(jpeg)).size() == dimensions
        record("save_jpeg", begin)
        metrics["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return metrics
    finally:
        capture.choose_destination = original_destination
        app.clipboard().clear()
        controller.close(wait=True)


def check_external_clipboard():
    with subprocess.Popen([sys.executable, __file__, "--read-x11-clipboard"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as reader:
        deadline = perf_counter() + 15
        while reader.poll() is None and perf_counter() < deadline:
            QTest.qWait(20)
        if reader.poll() is None:
            reader.kill()
        stdout, stderr = reader.communicate()
        assert reader.returncode == 0, stdout + stderr


def test_long_result_preview_save_copy_and_pin(tmp_path):
    platform = "xcb" if os.environ.get("KUROCAPTURE_TEST_X11") == "1" else "offscreen"
    result = subprocess.run([sys.executable, __file__, str(tmp_path / "synthetic-long.png"), platform],
                            capture_output=True, text=True, timeout=50)
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout.strip())


if __name__ == "__main__":
    if sys.argv[1] == "--read-x11-clipboard":
        app = QApplication(["kurocapture-long-clipboard-reader", "-platform", "xcb"])
        image = app.clipboard().image()
        assert image.size() == QSize(1066, 60_000)
        assert image.pixelColor(15, 59_970).name() == "#000000"
        assert image.pixelColor(50, 59_970).name() == "#976333"
    else:
        print(json.dumps(probe(Path(sys.argv[1]), sys.argv[2])))
