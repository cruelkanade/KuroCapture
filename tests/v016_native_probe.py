"""Verify what the native X11 capture includes and how owned windows return."""

import argparse
from dataclasses import asdict, replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PySide6.QtCore import QPoint, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kurocapture.capture.controller import CaptureController
from kurocapture.capture.grab import CaptureSession
from kurocapture.config import AppPaths
from kurocapture.geometry import PixelRect
from kurocapture.i18n import set_language
from kurocapture.platform.windows import WindowQuery
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.ui.images import bgr_from_image
from kurocapture.ui.settings import PAGES, SettingsWindow
from kurocapture.ui.tray import AppTray
from scroll_probe import wait_for
from test_capture_x11 import _native_window_bounds


def own_window_probe():
    assert os.environ.get("KUROCAPTURE_TEST_X11") == "1"
    app = QApplication(["kc-owned-window", "-platform", "xcb"])
    app.setQuitOnLastWindowClosed(False)
    capture = CaptureController(app)
    query = WindowQuery()
    try:
        with TemporaryDirectory() as work, CaptureSession() as sampler:
            settings = SettingsWindow(PreferencesStore(Path(work)/"settings.json"))
            tray = AppTray(app, lambda _name: None, capture=capture)
            try:
                assert capture.start()
                wait_for(lambda: bool(capture.overlays))
                assert not settings.isVisible()
                capture.cancel()
                assert not settings.isVisible()

                for language in ("zh_CN", "en"):
                    set_language(language, app)
                    settings.shutdown()
                    settings = SettingsWindow(PreferencesStore(Path(work)/"settings.json"))
                    settings.fill(replace(Preferences(), language=language, settings_scale=125, toolbar_scale=150))
                    settings.setGeometry(72, 81, 730, 510)
                    settings.show()
                    settings.raise_()
                    app.sync()
                    wait_for(lambda: query.is_viewable(settings.winId()))
                    outer = _native_window_bounds(settings)
                    part = PixelRect(outer.left+36, outer.top+27, outer.left+390, outer.top+300)
                    before = sampler.grab_region(part).pixels.copy()
                    assert len(np.unique(before.reshape(-1, 3), axis=0)) > 20

                    assert capture.start()
                    wait_for(lambda: bool(capture.overlays))
                    assert not settings.isVisible()
                    np.testing.assert_array_equal(capture.frame.crop(part), before)
                    if language == "en":
                        overlay = capture.overlays[0]
                        overlay.selection.pick(part)
                        overlay.sync_selection()
                        app.processEvents()
                        np.testing.assert_array_equal(bgr_from_image(overlay.composed()), before)
                        capture._output(overlay, "copy")
                        np.testing.assert_array_equal(bgr_from_image(app.clipboard().image()), before)
                    else:
                        capture.cancel()
                    assert settings.isVisible()
                    assert _native_window_bounds(settings) == outer

                settings.hide()
                tray.retranslate()
                assert capture.schedule_delay(1)
                tray.menu.popup(QPoint(260, 100))
                wait_for(lambda: query.is_viewable(tray.menu.winId()))
                QTest.qWait(120)
                bounds = _native_window_bounds(tray.menu)
                part = PixelRect(bounds.left+5, bounds.top+5, bounds.right-5, bounds.bottom-5)
                before = sampler.grab_region(part).pixels.copy()
                assert len(np.unique(before.reshape(-1, 3), axis=0)) > 8
                wait_for(lambda: bool(capture.overlays))
                assert not tray.menu.isVisible()
                np.testing.assert_array_equal(capture.frame.crop(part), before)
                capture.cancel()
                assert not settings.isVisible()
                print(f"DPR {app.primaryScreen().devicePixelRatio()}: own settings, copy, background, delayed tray "
                      "and window restoration, exact native pixels", flush=True)
            finally:
                tray.close()
                settings.shutdown()
    finally:
        query.close()
        capture.close(wait=True)


def language_switch():
    assert os.environ.get("KUROCAPTURE_TEST_X11") == "1"
    from kurocapture import app as application

    paths = AppPaths.from_environment(os.environ)
    paths.prepare_storage()
    paths.check_runtime(create=True)
    file = paths.config/"settings.json"
    initial = PreferencesStore(file)
    initial.save(asdict(replace(Preferences(), language="en")))
    notes = []

    class Observed(SettingsWindow):
        def present(self, about=False):
            super().present(about)
            QTimer.singleShot(0, self, self.observe)

        def observe(self):
            try:
                if not notes:
                    assert self.nav.item(0).text() == "General"
                    self.nav.setCurrentRow(PAGES.index("外观"))
                    self.resize(744, 502)
                    notes.append(self.size())
                    item = self.controls["language"]
                    item.setCurrentIndex(item.findData("zh_CN"))
                    self.save()
                    return
                assert len(notes) == 1
                assert self.nav.item(0).text() == "常规"
                assert self.nav.currentRow() == PAGES.index("外观")
                assert self.size() == notes[0]
                assert self.windowTitle() == "KuroCapture"
                assert PreferencesStore(file).current.language == "zh_CN"
                notes.append("saved")
                QApplication.instance().exit(0)
            except Exception:
                import traceback
                traceback.print_exc()
                QApplication.instance().exit(2)

    original = application.MainWindow
    application.MainWindow = Observed
    try:
        result = application._run_application(paths.runtime/"language-probe.sock", "xcb", "show")
        assert result == 0 and notes[-1:] == ["saved"]
        print("Language switched in the running process, preserving size and settings page", flush=True)
    finally:
        application.MainWindow = original


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--switch", action="store_true")
    args = parser.parse_args()
    (language_switch if args.switch else own_window_probe)()
