"""Render real bilingual widgets and scaled controls over synthetic content."""

import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QPointF
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication

from kurocapture.annotation.document import Annotation, Style
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
from kurocapture.i18n import set_language
from kurocapture.identity import APP_NAME
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.services.hotkeys import DesktopShortcuts
from kurocapture.ui.editor import EditorOverlay
from kurocapture.ui.images import bgr_from_image
from kurocapture.ui.settings import PAGES, SettingsWindow
from experience_ui_samples import save
from ui_samples import backdrop

OUT = Path("docs/images")


def show_settings(app, directory):
    for language in ("zh_CN", "en"):
        set_language(language, app)
        for theme in ("light", "dark"):
            store = PreferencesStore(directory/"settings.json")
            window = SettingsWindow(store)
            shortcuts = DesktopShortcuts(directory/"shortcuts.json", app, supported=False)
            window.attach_shortcuts(shortcuts)
            window.fill(replace(Preferences(), language=language, theme=theme))
            window.nav.setCurrentRow(PAGES.index("外观"))
            window.resize(970, 690)
            window.show()
            label = "zh" if language == "zh_CN" else "en"
            save(window, OUT/f"v0.1.6a-settings-{label}-{theme}.png")
            if language == "en" and theme == "dark":
                combo = window.controls["theme"]
                combo.showPopup()
                app.processEvents()
                popup = combo.view().window()
                content = window.grab().toImage()
                origin = popup.mapToGlobal(popup.rect().topLeft()) - window.mapToGlobal(window.rect().topLeft())
                with QPainter(content) as painter:
                    painter.drawImage(QPointF(origin), popup.grab().toImage())
                assert content.save(str(OUT/"v0.1.6a-dark-combo.png"))
                combo.hidePopup()
                window.nav.setCurrentRow(PAGES.index("快捷键"))
                save(window, OUT/"v0.1.6a-shortcuts.png")
            shortcuts.shutdown()
            window.shutdown()
            window.deleteLater()
            app.processEvents()


def show_toolbars(app):
    set_language("en", app)
    os.environ["KUROCAPTURE_THEME"] = "dark"
    w, h = 1460, 900
    area = PixelRect(0, 0, w, h)
    pixels = bgr_from_image(backdrop(w, h, True))
    pixels.setflags(write=False)
    mapping = DisplayMapping(LogicalRect(0, 0, w, h), area, 1)
    frame = FrozenFrame(area, pixels, CaptureTopology(area, ()))
    outputs = ("save", "quick", "pin", "ocr", "qr", "scroll", "gif")
    for scale in (100, 125, 150, 200):
        view = EditorOverlay(frame, mapping, (), outputs,
                             replace(Preferences(), theme="dark", toolbar_scale=scale))
        view.show()
        view.selection.pick(PixelRect(196, 160, 1380, 550))
        view.sync_selection()
        view.set_tool("pen")
        view.document.add(Annotation("pen", ((338, 303), (375, 351), (410, 303), (445, 351), (477, 303)),
                                     Style(color="#f182bc", width=6)))
        view._change()
        save(view.toolbar, OUT/f"v0.1.6a-toolbar-{scale}.png")
        view.dispose()
        app.processEvents()


def main():
    app = QApplication(["kc-review", "-platform", "offscreen"])
    app.setApplicationDisplayName(APP_NAME)
    with TemporaryDirectory() as work:
        show_settings(app, Path(work))
    show_toolbars(app)


if __name__ == "__main__":
    main()
