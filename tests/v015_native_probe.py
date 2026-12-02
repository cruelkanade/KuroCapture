"""Drive actual X11 pixels and input on the private Xephyr server."""

import argparse
import os
import shutil
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QMenu

from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.grab import CaptureSession
from kurocapture.geometry import PixelRect
from kurocapture.i18n import set_language
from kurocapture.platform.input_method import input_method_environment
from kurocapture.platform.windows import WindowQuery
from kurocapture.services.storage import Storage
from kurocapture.ui.images import bgr_from_image
from gnome_probe import Keys
from scroll_probe import open_view, wait_for
from selection_probe import _stats


def fixture(app, popup):
    window = QFrame(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.X11BypassWindowManagerHint)
    window.setGeometry(90, 110, 510, 360)
    window.setStyleSheet("background: #3172cc")
    window.show()
    menu = QMenu(window)
    menu.setStyleSheet("background: #d84566; color: white; padding: 8px")
    menu.addAction("Sample controlled menu")
    menu.addAction("Menu item 2")
    menu.hide()
    flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.X11BypassWindowManagerHint
             | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
    tip = QLabel("Controlled tooltip", None, flags)
    tip.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    tip.setAttribute(Qt.WidgetAttribute.WA_X11NetWmWindowTypeToolTip)
    tip.setStyleSheet("background: #f3cb74; color: #24252b; padding: 5px 8px")
    tip.adjustSize()
    tip.move(135, 165)
    app.sync()
    print(int(window.winId()), flush=True)
    if popup:
        from PySide6.QtCore import QSocketNotifier

        def on_command():
            data = sys.stdin.readline().strip()
            if data == "show":
                menu.popup(QPoint(135, 165))
                app.sync()
                print(int(menu.winId()), flush=True)
            elif data == "tooltip":
                tip.show()
                tip.raise_()
                app.sync()
                print(int(tip.winId()), flush=True)
            elif data == "hide":
                menu.hide()
                tip.hide()
                app.sync()
                print("hidden", flush=True)
            else:
                app.quit()

        notifier = QSocketNotifier(sys.stdin.fileno(), QSocketNotifier.Type.Read)
        notifier.activated.connect(on_command)
    return app.exec()


def popup_command(child, command):
    child.stdin.write(command + "\n")
    child.stdin.flush()
    return child.stdout.readline().strip()


def delay(controller, child, sampler, keys, query, target):
    assert controller.schedule_delay(1)
    assert not controller.schedule_delay(1)
    xid = int(popup_command(child, target))
    wait_for(lambda: query.is_viewable(xid))
    rect = query.owned_bounds(xid)
    assert rect.width > 40 and rect.height > 12
    before = sampler.grab_region(rect).pixels
    if target == "show":
        assert np.count_nonzero(np.all(before == [102, 69, 216], axis=2)) > 200
    else:
        assert len(np.unique(before.reshape(-1, 3), axis=0)) > 5
    wait_for(lambda: controller.frame is not None, seconds=4)
    assert np.array_equal(controller.frame.crop(rect), before)
    # The popup may close naturally when Qt activates the overlay. Its frozen pixels must survive.
    if target == "show" and query.is_viewable(xid):
        keys.press("Escape")
    assert popup_command(child, "hide") == "hidden"
    assert np.array_equal(controller.frame.crop(rect), before)
    controller.cancel()
    wait_for(lambda: not controller.busy)
    print(f"{target}: {rect.width}x{rect.height} pixels identical after dismissal")


def gnome_menu(controller, sampler, keys, qt_app, *, desktop=False):
    assert os.environ.get("KUROCAPTURE_TEST_GNOME") == "1"
    size = qt_app.primaryScreen().geometry()
    center = size.center().x()
    if desktop:
        x, y = center+70, size.center().y()
        rect, button = PixelRect(x+8, y+8, x+180, y+150), 3
    else:
        x, y = center, 12
        rect, button = PixelRect(center-210, 45, center+210, 300), 1
    old = sampler.grab_region(rect).pixels
    assert controller.schedule_delay(2)
    QCursor.setPos(x, y)
    keys.xtst.XTestFakeButtonEvent(keys.conn, button, 1, 0)
    keys.xtst.XTestFakeButtonEvent(keys.conn, button, 0, 0)
    keys.x11.XFlush(keys.conn)
    QTest.qWait(550)
    opened = sampler.grab_region(rect).pixels
    assert np.count_nonzero(opened != old) > 5000
    wait_for(lambda: controller.frame is not None, seconds=4)
    captured = controller.frame.crop(rect)
    assert np.array_equal(captured, opened)
    keys.press("Escape")
    assert np.array_equal(controller.frame.crop(rect), opened)
    controller.cancel()
    name = "desktop context" if desktop else "Shell calendar"
    print(f"GNOME {name} menu: {rect.width}x{rect.height} frozen crop identical")


def text_edit(controller, keys, qt_app, language):
    if language:
        keys.press("Escape")
        QTest.qWait(180)
    view = open_view(controller)
    scale = view.mapping.dpr
    bounds = PixelRect(130, 180, 790, 580)
    view.selection.pick(bounds)
    view.sync_selection()
    view.set_tool("text")
    view.activateWindow()
    view.raise_()
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(round(250/scale), round(245/scale)))
    edit = view._dialog.edit
    keys.focus(view)
    wait_for(edit.hasFocus)
    samples = []
    for key in "Screen":
        start = perf_counter()
        keys.press(key.lower())
        QTest.qWait(8)
        samples.append((perf_counter()-start)*1000)
    keys.press("Return")
    if language:
        wait_for(lambda: edit.toPlainText() == "screen\n")
        switch = ["fcitx5-remote", "-s", language]
        subprocess.run(switch, check=True, timeout=3)
        subprocess.run(["fcitx5-remote", "-o"], check=True, timeout=3)
        QTest.qWait(350)
        active = subprocess.check_output(["fcitx5-remote"], timeout=3, text=True).strip()
        assert active == "2", f"Fcitx5 activation failed while testing {language}: {active}"
        expected = "你好" if language == "pinyin" else "日本"
        for key in ("nihao" if language == "pinyin" else "nihon"):
            keys.press(key)
        assert "\nnihao" not in edit.toPlainText(), "Pinyin keys bypassed Fcitx5"
        if language != "pinyin":
            wait_for(lambda: bool(edit.preedit), seconds=3)
        keys.press("space")
        if language != "pinyin":
            keys.press("Return")
        wait_for(lambda: expected in edit.toPlainText(), seconds=3)
        assert not view.document.items
        subprocess.run(["fcitx5-remote", "-c"], check=True, timeout=3)
    else:
        for key in "test":
            keys.press(key)
    QTest.qWait(100)
    origin = view._dialog.pixel_origin()
    keys.press("Control_L", "Return")
    wait_for(lambda: len(view.document.items) == 1)
    item = view.document.items[0]
    assert item.points == (origin,) and item.text.startswith("screen\n")
    assert view.composed().width() == bounds.width
    assert view.composed().height() == bounds.height
    assert view.composed().pixelColor(0, 0) == view.base.pixelColor(bounds.left, bounds.top)
    print(f"text: DPR {scale}, actual X11 keys, {language or 'English'}, XTest durations {_stats(samples)}")
    prop = []
    view.set_tool("pen")
    view.toolbar.place()
    for _ in range(15):
        for color in ("#ffae42", "#24b880"):
            start = perf_counter()
            view.toolbar.swatches[color].click()
            assert view.toolbar.style().color == color
            qt_app.processEvents()
            prop.append((perf_counter()-start)*1000)
    print(f"properties: DPR {scale}, swatch click through Qt paint {_stats(prop)}")
    controller.cancel()


def record(controller, sampler, panel_xid, query):
    view = open_view(controller)
    whole = query.owned_bounds(panel_xid)
    part = PixelRect(whole.left+29, whole.top+38, whole.left+309, whole.top+248)
    view.selection.pick(part)
    view.sync_selection()
    before = controller.frame.crop(part)
    controller._output(view, "gif")
    wait_for(lambda: controller.state == State.GIF_RECORDING)
    panel = controller.gif_panel
    QTest.mouseClick(panel.buttons["start"], Qt.MouseButton.LeftButton)
    QTest.qWait(220)
    QTest.mouseClick(panel.buttons["pause"], Qt.MouseButton.LeftButton)
    wait_for(lambda: panel.buttons["resume"].isVisible())
    elapsed = controller.gif_job.status().seconds
    point = view.mapping.logical_origin(part.left+20, part.top+20)
    QCursor.setPos(round(point[0]), round(point[1]))
    QTest.qWait(190)
    assert controller.gif_job.status().seconds == elapsed
    QTest.mouseClick(panel.buttons["resume"], Qt.MouseButton.LeftButton)
    QTest.qWait(220)
    QTest.mouseClick(panel.buttons["finish"], Qt.MouseButton.LeftButton)
    wait_for(lambda: controller.state == State.GIF_PREVIEW, seconds=12)
    result = controller.gif_result
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-threads", "1", "-i", str(result.path),
                                   "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-threads", "1", "-"])
    assert np.array_equal(np.frombuffer(raw, np.uint8).reshape(before.shape), before)
    assert np.array_equal(before, sampler.grab_region(part).pixels)
    native = bgr_from_image(controller.gif_preview.movie.currentImage())
    assert np.array_equal(native, before)
    assert .35 < result.seconds < .60
    assert controller.storage.usage("cache", controller.preferences).bytes >= result.cache_bytes
    if view.mapping.dpr == 1:
        target = result.path.parent.parent / "GIF 测试.gif"
        data = result.path.read_bytes()
        try:
            with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(target), "")):
                controller.gif_preview.save_requested.emit()
            assert target.read_bytes() == data
        finally:
            target.unlink(missing_ok=True)
    else:
        controller.gif_preview.reject()
    assert not controller.busy
    assert not controller.storage.usage("cache", controller.preferences).bytes
    print(f"GIF: {part.width}x{part.height} exact native pixels, {result.frames} frames, {result.seconds} s")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument("--gnome-menu", action="store_true")
    parser.add_argument("--desktop-menu", action="store_true")
    parser.add_argument("--language", choices=["pinyin", "mozc"])
    args = parser.parse_args()
    assert os.environ.get("KUROCAPTURE_TEST_X11") == "1"
    with input_method_environment("xcb") as backend:
        app = QApplication(["kc-native-fixture", "-platform", "xcb"])
    set_language(os.environ.get("KUROCAPTURE_TEST_UI_LANGUAGE", "zh_CN"), app)
    if args.language:
        assert backend.startswith("Fcitx5") and "缺少" not in backend, backend
        print(backend, flush=True)
    app.setQuitOnLastWindowClosed(False)
    if args.fixture:
        return fixture(app, popup=True)
    child = subprocess.Popen([sys.executable, __file__, "--fixture"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True)
    controller = CaptureController(app)
    controller.storage = Storage()
    keys = Keys()
    query = WindowQuery()
    try:
        fixture_xid = int(child.stdout.readline().strip())
        with CaptureSession() as sampler:
            if args.gnome_menu or args.desktop_menu:
                gnome_menu(controller, sampler, keys, app, desktop=args.desktop_menu)
                return 0
            if not args.language:
                for target in ("show", "tooltip"):
                    delay(controller, child, sampler, keys, query, target)
            text_edit(controller, keys, app, args.language)
            if not args.language and shutil.which("ffmpeg"):
                record(controller, sampler, fixture_xid, query)
    finally:
        controller.close(wait=True)
        query.close()
        keys.close()
        child.terminate()
        child.wait(timeout=4)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
