"""Render settings, tray menu and privacy toolbar over synthetic data only."""

import argparse
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from kurocapture.annotation.document import Annotation, Style
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.ui.editor import EditorOverlay
from kurocapture.ui.images import bgr_from_image
from kurocapture.ui.settings import SettingsWindow
from kurocapture.ui.theme import current_theme
from kurocapture.ui.tray import AppTray, app_icon
from ui_samples import backdrop


def save(widget, path):
    QApplication.processEvents()
    if not widget.grab().save(str(path)):
        raise OSError(f"Could not save synthetic UI image: {path}")


def settings_samples(folder):
    with TemporaryDirectory(prefix="sc-ui-settings-") as directory:
        store = PreferencesStore(Path(directory) / "settings.json")
        for mode, accent in (("light", "#006f85"), ("dark", "#65dfc4")):
            window = SettingsWindow(store)
            window.fill(replace(Preferences(), theme=mode, border_color=accent, border_width=2))
            window.nav.setCurrentRow(2)
            window.resize(890, 610)
            window.show()
            save(window, folder / f"v0.1.3.1-settings-{mode}.png")
            window.shutdown()
            window.deleteLater()


def tray_sample(app, folder):
    os.environ["KUROCAPTURE_THEME"] = "dark"
    theme = current_theme()
    tray = AppTray(app, lambda _command: None)
    tray.menu.show()
    QApplication.processEvents()
    menu = tray.menu.grab()
    shell = QWidget()
    shell.setStyleSheet(f"QWidget {{ background: {theme.panel}; color: {theme.ink}; }}")
    layout = QVBoxLayout(shell)
    layout.setContentsMargins(15, 13, 15, 13)
    bar = QHBoxLayout()
    badge = QLabel()
    badge.setPixmap(app_icon().pixmap(24, 24))
    bar.addWidget(badge)
    bar.addWidget(QLabel("KuroCapture"))
    bar.addStretch()
    layout.addLayout(bar)
    menu_label = QLabel()
    menu_label.setPixmap(menu)
    layout.addWidget(menu_label)
    shell.show()
    save(shell, folder / "v0.1.3.1-tray-menu.png")
    shell.close()
    tray.close()


def mosaic_sample(folder):
    os.environ["KUROCAPTURE_THEME"] = "dark"
    w, h = 1180, 720
    bounds = PixelRect(0, 0, w, h)
    pixels = bgr_from_image(backdrop(w, h, True))
    pixels.setflags(write=False)
    mapping = DisplayMapping(LogicalRect(0, 0, w, h), bounds, 1)
    view = EditorOverlay(FrozenFrame(bounds, pixels, CaptureTopology(bounds, ())), mapping, (),
                         ("save", "quick", "pin", "ocr"),
                         replace(Preferences(), mosaic_mode="brush", theme="dark"))
    view.selection.pick(PixelRect(210, 170, 1040, 588))
    view.show()
    view.sync_selection()
    view.set_tool("mosaic")
    view.document.add(Annotation("mosaic", ((760, 420), (815, 416), (865, 425), (941, 417)),
                                 Style(mode="brush", block=10, diameter=46)))
    view._change()
    view._brush_point = (944, 419)
    save(view, folder / "v0.1.3.1-mosaic-brush.png")
    view.dispose()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("docs/images"))
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    app = QApplication(["kurocapture-ui-fixtures", "-platform", "offscreen"])
    settings_samples(options.out)
    tray_sample(app, options.out)
    mosaic_sample(options.out)
    app.processEvents()


if __name__ == "__main__":
    main()
