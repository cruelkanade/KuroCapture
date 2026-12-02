"""Verify the real Qt dialogs and Fcitx5 input context on a controlled X11 surface."""

import argparse
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QCursor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QFileDialog, QLineEdit, QMessageBox

from kurocapture.annotation.document import Annotation, Style
from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.grab import CaptureSession, FrozenFrame
from kurocapture.geometry import PixelRect
from kurocapture.i18n import set_language
from kurocapture.platform.input_method import input_method_environment
from kurocapture.platform.windows import WindowQuery
from kurocapture.platform.x11 import qt_display_layout
from kurocapture.preferences import Preferences
from kurocapture.services.storage import Storage
from kurocapture.ui.images import bgr_from_image
from gnome_probe import Keys
from scroll_probe import wait_for


def keys_now(keys, *names):
    codes = [keys.x11.XKeysymToKeycode(keys.conn, keys.x11.XStringToKeysym(name.encode())) for name in names]
    assert all(codes)
    for code in codes:
        keys.xtst.XTestFakeKeyEvent(keys.conn, code, 1, 0)
    for code in reversed(codes):
        keys.xtst.XTestFakeKeyEvent(keys.conn, code, 0, 0)
    keys.x11.XFlush(keys.conn)


def click(keys, widget, x=None, y=None):
    point = widget.rect().center()
    if x is not None:
        point.setX(x)
        point.setY(y)
    QCursor.setPos(widget.mapToGlobal(point))
    QApplication.sync()
    for pressed in (1, 0):
        keys.xtst.XTestFakeButtonEvent(keys.conn, 1, pressed, 0)
    keys.x11.XFlush(keys.conn)


def synthetic_view(controller, sampler, preferences):
    topology = sampler.topology()
    root = topology.root
    pixels = np.full((root.height, root.width, 3), (150, 41, 143), np.uint8)
    pixels.setflags(write=False)
    controller._session_preferences = preferences
    controller.frame = FrozenFrame(root, pixels, topology)
    controller.layout = qt_display_layout(controller.app, topology)
    view = controller.make_overlay(controller.layout.displays[0], ())
    controller._connect_editor(view)
    area = view.mapping.physical
    region = PixelRect(area.left+90, area.top+110, area.left+630, area.top+390)
    assert area.contains(region)
    view.show()
    view.raise_()
    view.activateWindow()
    view.setFocus()
    view.selection.pick(region)
    view.sync_selection()
    controller.app.sync()
    controller.state = State.EDITING
    wait_for(view.isActiveWindow)
    return view


def drive_dialog(controller, trigger, steps):
    """Drive the actual visible dialog from timers while its modal loop is active."""
    timer = QTimer()
    pending = iter(steps)
    expected, handle = next(pending)
    results = []

    def advance():
        nonlocal expected, handle
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, expected) or not dialog.isActiveWindow():
            return
        timer.stop()
        try:
            handle(dialog)
            upcoming = next(pending, None)
            if upcoming is not None:
                expected, handle = upcoming
                timer.start()
                return
            results.append(None)
        except Exception as error:
            results.append(error)
            dialog.reject()

    def timeout():
        if not results or controller.state == State.OUTPUT:
            modal = QApplication.activeModalWidget()
            results[:] = [AssertionError(f"{expected.__name__} interaction timed out "
                                         f"(state {controller.state.name}, modal {type(modal).__name__})")]
            timer.stop()
            controller.cancel()

    timer.timeout.connect(advance)
    timer.start(20)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(timeout)
    deadline.start(4500)
    try:
        trigger()
        wait_for(lambda: bool(results) and controller.state != State.OUTPUT, seconds=6)
        if results[0]:
            raise results[0]
    finally:
        deadline.stop()
        timer.stop()


def save_probe(controller, sampler, keys, query, root):
    quick = root/"快存"
    quick.mkdir()
    folder = root/"另存"
    folder.mkdir()
    prefs = Preferences(save_directory=str(quick))
    view = synthetic_view(controller, sampler, prefs)
    point = view.selection.rect
    view.document.add(Annotation("solid", ((point.left+18, point.top+20), (point.left+75, point.top+80)),
                                 Style(color="#000000")))
    view._change()
    view.set_tool("text")
    point_in_view = (view.local_rect(point).center() / view.mapping.dpr).toPoint()
    if os.environ.get("KUROCAPTURE_TEST_GNOME") == "1":
        # Set up the document even if the nested Shell intercepted the first pointer event.
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=point_in_view)
    else:
        click(keys, view, point_in_view.x(), point_in_view.y())
    wait_for(lambda: view._dialog is not None and view._dialog.edit.hasFocus())
    view._dialog.edit.insertPlainText("Synthetic text")
    assert len(view.document.items) == 1

    def observe(dialog):
        assert dialog.windowModality() and dialog.isVisible() and query.is_viewable(dialog.winId())
        assert not view.isVisible() and not query.is_viewable(view.winId())

    def cancel(dialog):
        observe(dialog)
        keys_now(keys, "Escape")

    def save_button():
        button = view.toolbar.buttons["save"]
        if os.environ.get("KUROCAPTURE_TEST_GNOME") == "1":
            # The nested Shell can intercept XTest pointer events. Validate the real dialog and its keyboard path.
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        else:
            click(keys, button)

    drive_dialog(controller, save_button, [(QFileDialog, cancel)])
    assert view.isVisible() and view.selection.rect == point and len(view.document.items) == 2
    assert view._dialog is None and view.document.items[1].text == "Synthetic text"
    assert controller.state == State.EDITING and not list(folder.iterdir()) and not list(quick.iterdir())
    expected = bgr_from_image(view.composed())
    QTest.qWait(120)
    wait_for(view.isActiveWindow)

    def choose_png(dialog):
        observe(dialog)
        field = dialog.findChild(QLineEdit, "fileNameEdit")
        assert field is not None
        field.setText(str(folder/"实际导出.png"))
        field.setFocus()
        keys_now(keys, "Return")

    drive_dialog(controller, lambda: keys_now(keys, "Control_L", "s"), [(QFileDialog, choose_png)])
    png = folder/"实际导出.png"
    assert np.array_equal(bgr_from_image(QImage(str(png))), expected)
    assert controller.state == State.IDLE and controller.storage.last_save(prefs) == folder
    assert not list(quick.iterdir())

    view = synthetic_view(controller, sampler, prefs)

    def choose_jpeg(dialog):
        observe(dialog)
        combo = dialog.findChild(QComboBox, "fileTypeCombo")
        assert combo is not None
        combo.setFocus()
        keys_now(keys, "End")
        QTest.qWait(70)
        assert dialog.selectedNameFilter().startswith("JPEG")
        field = dialog.findChild(QLineEdit, "fileNameEdit")
        field.setText(str(folder/"format-proof"))
        field.setFocus()
        keys_now(keys, "Return")

    drive_dialog(controller, save_button, [(QFileDialog, choose_jpeg)])
    jpg = folder/"format-proof.jpg"
    assert jpg.read_bytes().startswith(b"\xff\xd8")
    assert QImage(str(jpg)).size() == QImage(str(png)).size()

    missing = Preferences(save_directory=str(root/"disconnected"), remember_save_directory=False)
    view = synthetic_view(controller, sampler, missing)

    def recover(warning):
        observe(warning)
        yes = warning.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Yes)
        click(keys, yes)

    drive_dialog(controller, lambda: keys_now(keys, "Control_L", "s"),
                 [(QMessageBox, recover), (QFileDialog, cancel)])
    assert not Path(missing.save_directory).exists()
    assert view.isVisible() and controller.state == State.EDITING
    print("X11 save: toolbar with inline text + Ctrl+S, native visibility/focus, Escape restore, exact PNG, real JPEG "
          "format selection, unavailable-directory warning", flush=True)


def remote_state():
    return subprocess.check_output(["fcitx5-remote"], text=True, timeout=3).strip()


def current_engine():
    reply = subprocess.check_output(
        ["gdbus", "call", "--session", "--dest", "org.fcitx.Fcitx5", "--object-path", "/controller",
         "--method", "org.fcitx.Fcitx.Controller1.CurrentInputMethod"], text=True, timeout=3)
    return re.search(r"'([^']+)'", reply)[1]


def candidate_changes(sampler, view, sample, previous, prior_bounds):
    """Measure pixel changes outside the inline widget, where the candidate popup appears."""
    fresh = sampler.grab_region(sample).pixels
    dirty = np.any(previous != fresh, axis=2)
    inline = prior_bounds.united(view._dialog.geometry()).adjusted(-4, -4, 4, 4)
    l, t = view.pixel_point(QPointF(inline.topLeft()))
    r, b = view.pixel_point(QPointF(inline.bottomRight()))
    dirty[max(0, t-sample.top):max(0, b-sample.top+1),
          max(0, l-sample.left):max(0, r-sample.left+1)] = False
    return int(np.count_nonzero(dirty))


def select_engine(keys, target):
    for _ in range(3):
        if current_engine() == target:
            return
        keys.press("Super_L", "space")
        QTest.qWait(250)
    assert current_engine() == target, f"Native Super+Space did not select {target}"


def ime_probe(controller, sampler, keys):
    view = synthetic_view(controller, sampler, Preferences())
    view.set_tool("text")
    point = (view.local_rect(view.selection.rect).center() / view.mapping.dpr).toPoint()
    click(keys, view, point.x(), point.y())
    wait_for(lambda: view._dialog is not None and view._dialog.edit.hasFocus())
    edit = view._dialog.edit
    area = view.mapping.physical
    sample = PixelRect(area.left+170, area.top+160, min(area.left+920, area.right),
                       min(area.top+465, area.bottom))
    start_active = remote_state()
    assert start_active in ("1", "2"), f"No focused Fcitx5 input context: {start_active}"
    original = None
    results = []
    try:
        if start_active == "2":
            keys.press("Control_L", "space")
            wait_for(lambda: remote_state() == "1")
        QTest.qWait(120)
        edit.clear()
        for letter in "screen":
            keys.press(letter)
        keys.press("Return")
        QTest.qWait(170)
        assert edit.toPlainText() == "screen\n", "Native English input failed after switching Fcitx5 off"
        keys.press("Control_L", "space")
        wait_for(lambda: remote_state() == "2")
        original = current_engine()
        first = ("pinyin", "mozc") if original == "pinyin" else ("mozc", "pinyin")
        assert original in first
        for index, language in enumerate(first):
            if index:
                select_engine(keys, language)
            previous = edit.toPlainText()
            raw, expected = ("nihao", "你好") if language == "pinyin" else ("nihon", "日本")
            before = sampler.grab_region(sample).pixels
            previous_bounds = view._dialog.geometry()
            for letter in raw:
                keys.press(letter)
            QTest.qWait(350)
            assert raw not in edit.toPlainText()
            if language == "mozc":
                assert edit.preedit
            outside_preedit = candidate_changes(sampler, view, sample, before, previous_bounds)
            keys.press("space")
            QTest.qWait(220)
            outside_selection = candidate_changes(sampler, view, sample, before, previous_bounds)
            if language == "mozc":
                keys.press("Return")
            wait_for(lambda: edit.toPlainText() == previous+expected)
            assert not view.document.items and view._dialog.edit.hasFocus()
            changes = max(outside_preedit, outside_selection)
            results.append((language, changes))
            print(f"Committed {language}; candidate area changed pixels: {changes}", flush=True)
    finally:
        if original is not None and current_engine() != original:
            select_engine(keys, original)
        if remote_state() != start_active and start_active in ("1", "2"):
            keys.press("Control_L", "space")
            wait_for(lambda: remote_state() == start_active)
    keys.press("Control_L", "Return")
    wait_for(lambda: len(view.document.items) == 1)
    assert view.document.items[0].text == "screen\n" + "".join("你好" if lang == "pinyin" else "日本" for lang in first)
    assert all(changes > 80 for _, changes in results), f"Candidate panel not visible over the capture surface: {results}"
    print("Physical GNOME/X11 IME: English, Ctrl+Space, Super+Space, Pinyin and Mozc committed; "
          f"candidate areas {results}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ime", action="store_true")
    args = parser.parse_args()
    with input_method_environment("xcb") as method:
        app = QApplication(["kc-controlled-desktop-test", "-platform", "xcb"])
    set_language(os.environ.get("KUROCAPTURE_TEST_UI_LANGUAGE", "zh_CN"), app)
    if args.ime:
        assert method.startswith("Fcitx5") and "缺少" not in method, method
        print("selected", method, flush=True)
    app.setQuitOnLastWindowClosed(False)
    old = QCursor.pos()
    controller = CaptureController(app)
    query = WindowQuery()
    keys = Keys()
    try:
        app.sync()
        QTest.qWait(250)
        if os.environ.get("KUROCAPTURE_TEST_GNOME") == "1":
            keys.press("Escape")
            QTest.qWait(180)
        with TemporaryDirectory(prefix="kc-0151-proof-") as work, CaptureSession() as sampler:
            root = Path(work)
            controller.storage = Storage(env={"HOME": work, "XDG_RUNTIME_DIR": work})
            if args.ime:
                ime_probe(controller, sampler, keys)
            else:
                save_probe(controller, sampler, keys, query, root)
    finally:
        controller.close(wait=True)
        query.close()
        keys.close()
        QCursor.setPos(old)


if __name__ == "__main__":
    main()
