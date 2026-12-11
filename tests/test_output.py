from concurrent.futures import Future
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu

from kurocapture.annotation.document import Annotation, Style
from kurocapture.annotation.render import RenderError, render
from kurocapture.capture import controller as capture_module
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
from kurocapture.i18n import set_language
from kurocapture.services import output
from kurocapture.services.ocr import OcrResult
from kurocapture.ui.images import bgr_from_image, image_from_bgr
from kurocapture.ui import ocr_dialog
from kurocapture.ui.pin import PinManager


def redacted(qt_app, mode="rectangle"):
    rect = PixelRect(0, 0, 76, 52)
    source = np.full((52, 76, 3), 255, np.uint8)
    source.setflags(write=False)
    controller = capture_module.CaptureController(qt_app)
    controller.state = capture_module.State.EDITING
    controller.frame = FrozenFrame(rect, source, CaptureTopology(rect, ()))
    view = controller.make_overlay(DisplayMapping(LogicalRect(0, 0, 76, 52), rect, 1), ())
    controller.overlays.append(view)
    view.selection.pick(rect)
    points = ((17, 17),) if mode == "brush" else ((8, 8), (32, 32))
    view.document.add(Annotation("solid", points, Style(color="#000000", mode=mode, diameter=26)))
    return controller, view


def test_png_jpeg_and_collision_never_overwrite(qt_app, tmp_path, monkeypatch):
    image = image_from_bgr(np.full((20, 32, 3), 15, np.uint8))
    monkeypatch.setattr(output, "suggest_name", lambda: "fixed")
    a = output.quick_save(image, tmp_path)
    b = output.quick_save(image, tmp_path)
    assert a.name == "fixed.png" and b.name == "fixed_1.png"
    np.testing.assert_array_equal(bgr_from_image(QImage(str(a))), bgr_from_image(image))
    with pytest.raises(FileExistsError):
        output.save_image(image, a)
    with pytest.raises(OSError):
        output.save_image(image, tmp_path / "missing/f.png")
    with pytest.raises(OSError):
        output.save_image(QImage(), tmp_path / "invalid.png")
    assert not (tmp_path / "invalid.png").exists()
    jpg = output.save_image(image, tmp_path / "one.jpg")
    assert QImage(str(jpg)).size() == image.size()


@pytest.mark.parametrize("operation", ["copy", "save", "quick", "pin", "ocr", "qr"])
@pytest.mark.parametrize("mode", ["rectangle", "brush"])
@pytest.mark.parametrize("language", ["zh_CN", "en"])
def test_all_outputs_receive_identical_composed_pixels(qt_app, tmp_path, monkeypatch, operation, mode, language):
    set_language(language, qt_app)
    controller, view = redacted(qt_app, mode)
    expected = view.composed(preview=True)
    path = tmp_path / "capture.png"
    monkeypatch.setattr(capture_module, "choose_destination", lambda _: path)
    monkeypatch.setattr(capture_module, "quick_save", lambda image, **_: output.save_image(image, path))
    ocr_images = []
    monkeypatch.setattr(controller, "_open_ocr", ocr_images.append)
    monkeypatch.setattr(controller, "_open_qr", ocr_images.append)
    try:
        controller._output(view, operation)
        if operation == "pin":
            actual = next(iter(controller.pins.windows)).image()
        elif operation == "copy":
            actual = qt_app.clipboard().image()
        elif operation in ("ocr", "qr"):
            actual = ocr_images[0]
        else:
            actual = QImage(str(path))
        assert actual.pixelColor(10, 10) == QColor("#000000")
        assert actual.pixelColor(50, 45) == QColor("#ffffff")
        np.testing.assert_array_equal(bgr_from_image(actual), bgr_from_image(expected))
        assert controller.state == capture_module.State.IDLE
    finally:
        controller.close()
        set_language("zh_CN", qt_app)


@pytest.mark.parametrize("operation", ["copy", "save", "pin"])
@pytest.mark.parametrize("scale", [75, 200])
def test_arrow_preview_and_outputs_keep_physical_pixels(qt_app, tmp_path, monkeypatch, operation, scale):
    controller, view = redacted(qt_app)
    view.preferences = replace(view.preferences, toolbar_scale=scale)
    arrow = Annotation("arrow", ((9, 20), (67, 38)), Style(color="#da528b", width=8))
    view.document.clear()
    view.set_tool("arrow")
    view._draft = arrow
    expected = render(view.base, view.selection.rect, (arrow,))
    np.testing.assert_array_equal(bgr_from_image(view.composed(preview=True)), bgr_from_image(expected))
    view._draft = None
    view.document.add(arrow)
    path = tmp_path / "arrow.png"
    monkeypatch.setattr(capture_module, "choose_destination", lambda _: path)
    try:
        controller._output(view, operation)
        if operation == "copy":
            actual = qt_app.clipboard().image()
        elif operation == "pin":
            actual = next(iter(controller.pins.windows)).image()
        else:
            actual = QImage(str(path))
        np.testing.assert_array_equal(bgr_from_image(actual), bgr_from_image(expected))
    finally:
        controller.close()


@pytest.mark.parametrize("operation", ["copy", "save", "quick", "pin", "ocr", "qr"])
def test_failed_composition_cannot_publish_original(qt_app, tmp_path, monkeypatch, operation):
    controller, view = redacted(qt_app)
    view.document.add(replace(view.document.items[0], kind="bad"))
    qt_app.clipboard().setText("sentinel")
    monkeypatch.setattr(capture_module, "choose_destination", lambda _: tmp_path / "forbidden.png")
    errors = []

    def fail(error):
        errors.append(error)
        controller.cancel()

    monkeypatch.setattr(controller, "_error", fail)
    controller._output(view, operation)
    assert errors and isinstance(errors[0], RenderError)
    assert list(tmp_path.iterdir()) == []
    assert not controller.pins.windows and not controller.ocr_windows
    assert qt_app.clipboard().text() == "sentinel"
    controller.close()


def test_save_cancel_or_failure_leaves_clipboard(qt_app, tmp_path, monkeypatch):
    controller, view = redacted(qt_app)
    qt_app.clipboard().setText("sentinel")
    monkeypatch.setattr(capture_module, "choose_destination", lambda _: None)
    controller._output(view, "save")
    assert controller.state == capture_module.State.EDITING
    monkeypatch.setattr(capture_module, "choose_destination", lambda _: tmp_path / "missing/file.png")
    errors = []
    monkeypatch.setattr(controller, "_warn", errors.append)
    controller._output(view, "save")
    assert errors and isinstance(errors[0], OSError)
    assert controller.state == capture_module.State.EDITING
    assert qt_app.clipboard().text() == "sentinel"
    controller.close()


def test_pins_zoom_close_and_clipboard_keep_owned_original(qt_app, tmp_path):
    source = image_from_bgr(np.full((33, 56, 3), 120, np.uint8))
    qt_app.clipboard().setImage(source)
    pins = PinManager()
    a, b = pins.from_clipboard(), pins.add(source)
    menu = QMenu()
    pins.populate_input_menu(menu)
    first = menu.actions()[0]
    first.trigger()
    assert sum(pin.passthrough for pin in (a, b)) == 1
    first.trigger()
    assert not any(pin.passthrough for pin in (a, b))
    event = QWheelEvent(QPointF(5, 5), QPointF(20, 20), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.ScrollUpdate, False)
    qt_app.sendEvent(a, event)
    assert a.width() > b.width()
    assert a.image().size() == source.size()
    a.copy()
    assert qt_app.clipboard().image().size() == source.size()
    a.save(tmp_path / "pin.png")
    np.testing.assert_array_equal(bgr_from_image(QImage(str(tmp_path / "pin.png"))), bgr_from_image(source))
    QTest.mouseDClick(a, Qt.MouseButton.LeftButton)
    QTest.qWait(20)
    assert pins.windows == {b}
    pins.close()
    QTest.qWait(20)
    assert not pins.windows


def test_ocr_dialog_result_selection_edit_and_close(qt_app, monkeypatch):
    class Engine:
        def __init__(self):
            self.future = Future()
            self.closed = False
            self.cancelled = False

        def available_languages(self):
            languages = Future()
            languages.set_result({"eng"})
            return languages

        def recognize(self, image, *, languages, mode):
            assert mode == "fast" and languages == ("eng",)
            return self.future

        def cancel(self):
            self.cancelled = True

        def close(self, *, wait):
            assert not wait
            self.closed = True

    monkeypatch.setattr(ocr_dialog, "TesseractEngine", Engine)
    dialog = ocr_dialog.OcrDialog(qt_app, image_from_bgr(np.full((50, 80, 3), 255, np.uint8)))
    engine = dialog._engine
    dialog.show()
    QTest.qWait(20)
    assert dialog._pending
    engine.future.set_result(OcrResult("One.\n\nTwo!", (), None, 100))
    QTest.qWait(20)
    assert dialog.text.toPlainText() == "One.\n\nTwo!"
    dialog.text.setPlainText("修改后的文字")
    dialog.copy_text.click()
    assert qt_app.clipboard().text() == "修改后的文字"
    dialog.close()
    assert engine.closed
