"""Render real V0.1.4 widgets against synthetic graphical samples."""

from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from kurocapture.annotation.document import Annotation, AnnotationDocument, Style
from kurocapture.capture.grab import CaptureTopology, Monitor
from kurocapture.capture.recent import CaptureRegion, RecentCapture
from kurocapture.capture.scroll_job import ScrollJob
from kurocapture.capture.stitch import ScrollState, VerticalStitcher
from kurocapture.geometry import DisplayLayout, DisplayMapping, LogicalRect, PixelRect
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.services.hotkeys import DesktopShortcuts
from kurocapture.ui.images import bgr_from_image
from kurocapture.ui.result import ResultWindow
from kurocapture.ui.scroll import ScrollPanel
from kurocapture.ui.settings import SettingsWindow
from kurocapture.ui.tray import AppTray
from scroll_probe import document

IMAGES = Path(__file__).resolve().parents[1] / "docs" / "images"


class FixtureShortcuts(QObject):
    changed = Signal()
    enabled, pending, supported = True, False, True
    message = "已写入 GNOME，请按键验证"
    conflict = None
    active = {"capture": "F1", "restore-last": "F2"}
    triggered = {"capture"}
    desired = staticmethod(DesktopShortcuts.desired)


def main():
    app = QApplication(["kurocapture-ui-fixtures", "-platform", "offscreen"])
    app.setQuitOnLastWindowClosed(False)
    IMAGES.mkdir(exist_ok=True)
    prefs = Preferences()
    screen = app.primaryScreen().availableGeometry()
    bounds = PixelRect(0, 0, screen.width(), screen.height())
    display = DisplayMapping(LogicalRect(0, 0, bounds.width, bounds.height), bounds, 1)
    rect = PixelRect(37, 76, 459, 335)
    origin = CaptureRegion(rect, CaptureTopology(bounds, (Monitor("fixture", bounds),)), DisplayLayout((display,)))
    guide = document(rect.width, 760)
    raw = bgr_from_image(guide)
    base = raw[:rect.height]
    job = ScrollJob()
    job._publish(ScrollState.WAITING, rect.width, rect.height, added=base)
    stitcher = VerticalStitcher(base)
    for shift in (75, 120, 185):
        update = stitcher.feed(raw[shift:shift+rect.height])
        job._publish(update.state, rect.width, update.height, update.match.reason, update.added)
    panel = ScrollPanel(origin, job)
    panel.show()
    panel.refresh()
    app.processEvents()
    canvas = QImage(732, 460, QImage.Format.Format_RGB32)
    canvas.fill(QColor("#263540"))
    with QPainter(canvas) as painter:
        bar = QRect(rect.left-1, rect.top-34, rect.width+2, 32)
        painter.fillRect(bar, QColor("#e6f4f3"))
        painter.setPen(QColor("#182f3a"))
        painter.drawText(bar.adjusted(11, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, "Synthetic scrollable document")
        painter.drawImage(QPoint(rect.left, rect.top),
                          guide.copy(0, 185, rect.width, rect.height))
        painter.setPen(QColor("#62e2c6"))
        painter.drawRect(rect.left-2, rect.top-2, rect.width+3, rect.height+3)
        painter.drawPixmap(panel.pos(), panel.grab())
    assert canvas.save(str(IMAGES / "v0.1.4-scroll-capture.png"))
    panel.dispose()
    result = stitcher.finish()
    document_state = AnnotationDocument()
    document_state.add(Annotation("solid", ((rect.left+50, rect.top+139), (rect.left+205, rect.top+158)),
                                  Style(color="#273945")))
    image_rect = PixelRect(rect.left, rect.top, rect.right, rect.top+result.shape[0])
    editor = ResultWindow(RecentCapture(origin, image_rect, result, document_state), ("save", "pin", "ocr", "qr"), prefs)
    editor.show()
    editor.editor.set_tool("mosaic")
    app.processEvents()
    assert editor.grab().save(str(IMAGES / "v0.1.4-scroll-result.png"))
    editor.close()
    with TemporaryDirectory(prefix="sc-v014-review-") as work:
        settings = SettingsWindow(PreferencesStore(Path(work) / "settings.json"))
        settings.attach_shortcuts(FixtureShortcuts(settings))
        settings.resize(920, 700)
        settings.nav.setCurrentRow(1)
        settings.present()
        app.processEvents()
        assert settings.grab().save(str(IMAGES / "v0.1.4-shortcuts.png"))
        settings.shutdown()
    tray = AppTray(app, lambda _command: None, FixtureShortcuts(app))
    tray.menu.show()
    app.processEvents()
    assert tray.menu.grab().save(str(IMAGES / "v0.1.4-tray-actions.png"))
    tray.close()


if __name__ == "__main__":
    main()
