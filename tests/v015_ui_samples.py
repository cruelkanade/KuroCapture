"""Generate KuroCapture review images from actual widgets and synthetic content."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from kurocapture.capture.gif_job import GifJob, ffmpeg_path
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
from kurocapture.identity import APP_NAME, ICON_PATH, TRAY_ICON_PATH
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.services.storage import Storage
from kurocapture.ui.editor import EditorOverlay
from kurocapture.ui.gif import GifPreview
from kurocapture.ui.images import bgr_from_image
from kurocapture.ui.settings import PAGES, SettingsWindow
from kurocapture.ui.tray import AppTray
from experience_ui_samples import save
from ui_samples import backdrop

OUT = Path("docs/images")


def icons():
    window = QWidget()
    stack = QVBoxLayout(window)
    for paper, ink in (("#f7f4f8", "#242034"), ("#191721", "#f7eaf1")):
        panel = QWidget()
        panel.setStyleSheet(f"QWidget {{ background: {paper}; color: {ink}; }}")
        row = QHBoxLayout(panel)
        row.setContentsMargins(16, 10, 16, 10)
        for path, sizes in ((ICON_PATH, (16, 24, 32, 48, 64, 128)), (TRAY_ICON_PATH, (16, 24, 32))):
            for size in sizes:
                column = QVBoxLayout()
                column.setAlignment(Qt.AlignmentFlag.AlignBottom)
                image = QLabel()
                image.setAlignment(Qt.AlignmentFlag.AlignCenter)
                image.setPixmap(QPixmap(str(path.with_name(f"{path.stem}-{size}.png"))))
                column.addWidget(image)
                label = QLabel(f"{size} px" if path == ICON_PATH else f"托盘 {size}")
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                column.addWidget(label)
                row.addLayout(column)
        stack.addWidget(panel)
    window.show()
    save(window, OUT/"v0.1.5-brand.png")
    window.close()


def settings():
    with TemporaryDirectory(prefix="kc-ui-") as directory:
        root = Path(directory)
        storage = Storage(env={"HOME": directory, "XDG_RUNTIME_DIR": directory})
        window = SettingsWindow(PreferencesStore(root/"settings.json"))
        for mode, page in (("light", "常规"), ("dark", "存储")):
            window.attach_storage(storage)
            window.fill(replace(Preferences(), theme=mode, save_directory="/home/demo/Pictures/KuroCapture",
                                cache_directory="/home/demo/.cache", backup_directory="/media/Archive/备份"))
            window.nav.setCurrentRow(PAGES.index(page))
            window.resize(900, 620)
            window.show()
            save(window, OUT/f"v0.1.5-settings-{mode}.png")
        window.shutdown()


def editor():
    os.environ["KUROCAPTURE_THEME"] = "dark"
    w, h = 1180, 720
    bounds = PixelRect(0, 0, w, h)
    pixels = bgr_from_image(backdrop(w, h, True))
    pixels.setflags(write=False)
    mapping = DisplayMapping(LogicalRect(0, 0, w, h), bounds, 1)
    view = EditorOverlay(FrozenFrame(bounds, pixels, CaptureTopology(bounds, ())), mapping, (),
                         ("save", "quick", "pin", "ocr", "qr", "scroll", "gif"),
                         replace(Preferences(), theme="dark"))
    view.selection.pick(PixelRect(170, 140, 1050, 531))
    view.show()
    view.sync_selection()
    view.set_tool("pen")
    view.toolbar.line_width.setValue(8)
    for color, shift in (("#f182bc", 0), ("#24b880", 45)):
        start = QPoint(330, 290+shift)
        view.toolbar.swatches[color].click()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
        for x in range(0, 200, 8):
            QTest.mouseMove(view, start+QPoint(x, x % 50 - 20))
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=start+QPoint(200, 7))
    save(view, OUT/"v0.1.5-palette.png")
    view.set_tool("text")
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(640, 320))
    view.toolbar.font_size.setValue(28)
    view.toolbar.bold.setChecked(True)
    view.toolbar.swatches["#ffdd42"].click()
    view._dialog.edit.insertPlainText("KuroCapture\n中文・日本語")
    view._dialog.focus_input()
    save(view, OUT/"v0.1.5-inline-text.png")
    view.dispose()


def gif_preview():
    encoder = ffmpeg_path()
    if not encoder:
        return
    with TemporaryDirectory(prefix="kc-ui-") as directory:
        store = Storage(env={"HOME": directory, "XDG_RUNTIME_DIR": directory})
        pixels = bgr_from_image(backdrop(520, 285, True))
        job = GifJob(store, Preferences(), ffmpeg=encoder)

        def frame():
            output = pixels.copy()
            left = round(job.status().seconds*120) % 440
            output[186:200, left:left+60] = (195, 141, 238)
            return output

        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(job.run, frame)
            job.request("start")
            sleep(.85)
            job.request("finish")
            result = future.result(timeout=15)
        try:
            widget = GifPreview(result)
            widget.show()
            save(widget, OUT/"v0.1.5-gif-preview.png")
            widget.movie.stop()
            widget.close()
        finally:
            result.close()


def main():
    app = QApplication(["kc-review", "-platform", "offscreen"])
    app.setApplicationDisplayName(APP_NAME)
    icons()
    settings()
    editor()
    tray = AppTray(app, lambda _name: None)
    tray.menu.show()
    save(tray.menu, OUT/"v0.1.5-tray-menu.png")
    tray.close()
    gif_preview()


if __name__ == "__main__":
    main()
