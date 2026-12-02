"""Run the elected Qt application, tray, and lazily created settings window."""

import os
from collections.abc import Callable
from pathlib import Path
import sys
from threading import Thread
from time import monotonic

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from .capture.controller import CaptureController
from .config import AppPaths
from .identity import APP_ID, APP_NAME, RESTART_EXIT, RESTARTED
from .i18n import set_language, tr
from .services.ocr_config import OcrConfigStore
from .services.ocr_providers import SecretVault
from .ipc import CommandRejected, CommandServer
from .platform.input_method import input_method_environment
from .platform.screen_lock import ScreenLock
from .preferences import PreferencesStore
from .services.hotkeys import DesktopShortcuts
from .services.storage import Storage
from .ui.notices import Notices
from .ui.settings import SettingsWindow as MainWindow
from .ui.tray import AppTray, app_icon


def _run_application(endpoint: Path, qt_platform: str, initial_command: str, *, restart=None) -> int:
    with input_method_environment(qt_platform) as input_method:
        app = QApplication([APP_ID, "-platform", qt_platform])
    app.setProperty("screenCaptureInputMethod", input_method)
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    window = None
    closing = False
    restarting = False
    started_again = os.environ.pop(RESTARTED, "") == "1"
    restart_guard = monotonic() + 1 if started_again else 0
    paths = AppPaths.from_environment(os.environ)
    store = PreferencesStore(paths.config / "settings.json")
    set_language(store.current.language, app)
    capture = CaptureController(app)
    capture.ocr_config = OcrConfigStore(paths.config / "ocr.json")
    capture.ocr_vault = SecretVault()
    storage = Storage(paths)
    capture.storage = storage
    screen_lock = ScreenLock(app)
    capture.lock_check = screen_lock.is_locked
    screen_lock.locked.connect(capture.cancel)
    hotkeys = DesktopShortcuts(paths.state / "shortcuts.json", app, **({} if qt_platform == "xcb"
                                                                      else {"supported": False}))
    notices = None
    tray = None
    language_refresh_pending = False

    def build_settings():
        settings = MainWindow(store)
        settings.ocr_store = settings.ocr_settings.store = capture.ocr_config
        settings.ocr_vault = settings.ocr_settings.vault = capture.ocr_vault
        settings._ocr_visibility()
        settings.attach_window_state(paths.state / "settings-window.json")
        settings.applied.connect(apply)
        settings.attach_shortcuts(hotkeys)
        settings.attach_pins(capture.pins)
        settings.attach_storage(storage)
        settings.maintenance.connect(tray_action)
        return settings

    def refresh_language_widgets():
        nonlocal window, language_refresh_pending
        if closing:
            return
        if capture.busy:
            QTimer.singleShot(100, app, refresh_language_widgets)
            return
        language_refresh_pending = False
        if tray is not None:
            tray.retranslate()
        if window is None:
            return
        old = window
        visible, maximized = old.isVisible(), old.isMaximized()
        geometry, page = old.geometry(), old.nav.currentRow()
        old.shutdown()
        old.deleteLater()
        window = build_settings() if visible else None
        if window is not None:
            window.setGeometry(geometry)
            window.nav.setCurrentRow(page)
            window.show_saved()
            window.present()
            if maximized:
                window.showMaximized()

    def cleanup(preferences, *, exiting=False):
        for kind in ("cache", "backup"):
            try:
                storage.prune(kind, preferences, clear=exiting and kind == "cache")
            except OSError:
                # The settings page reports missing or inaccessible storage.
                pass

    def apply(preferences):
        nonlocal language_refresh_pending
        if set_language(preferences.language, app) and not language_refresh_pending:
            language_refresh_pending = True
            QTimer.singleShot(0, app, refresh_language_widgets)
        app.setProperty("screenCaptureTheme", preferences.theme)
        app.setProperty("screenCaptureAccent", preferences.accent_color)
        capture.apply_preferences(preferences)
        if notices is not None:
            notices.level = preferences.notifications

    apply(store.current)

    def handle(command: str) -> Callable[[], None] | None:
        nonlocal window, closing, restarting
        if closing:
            if restarting:
                if command == "restart":
                    return None
                raise CommandRejected("restarting")
            if command in ("status", "quit"):
                return None
            raise CommandRejected
        if command == "status" and started_again and hotkeys.pending:
            raise CommandRejected("restarting")
        if command == "restart":
            if monotonic() < restart_guard or started_again and hotkeys.pending:
                return None
            if capture.busy or any(dialog.isVisible() for dialog in capture.ocr_windows):
                raise CommandRejected("busy")
            if window is not None and not window.flush_for_restart():
                raise CommandRejected("settings-pending")
            restarting = closing = True
            return lambda: app.exit(RESTART_EXIT)
        is_hotkey = command.startswith("hotkey-")
        if is_hotkey:
            command = command.removeprefix("hotkey-")
            if not hotkeys.accepts(command):
                return None
        delay_action, _, delay_value = command.partition(":")
        if (delay_action in ("capture", "long-capture", "restore-last", "recapture-last", "restore-pin",
                             "pin-clipboard", "delay")
                and screen_lock.is_locked()):
            raise CommandRejected("screen-locked")
        if is_hotkey:
            hotkeys.received(command)
        if command in ("show", "about") and not capture.busy:
            if window is None:
                window = build_settings()
            if command == "show":
                window.present()
            else:
                window.present(about=True)
        if command == "quit":
            closing = True
            return app.quit
        if command == "capture":
            if capture.delay_pending:
                raise CommandRejected("busy")
            capture.start()
        if delay_action == "delay":
            seconds = int(delay_value) if delay_value else store.current.delay_seconds
            if not capture.schedule_delay(seconds):
                raise CommandRejected("busy")
        if command == "cancel-delay":
            capture.cancel_delay()
        if command == "long-capture":
            capture.start_long()
        if command == "restore-last":
            capture.restore_last()
        if command == "recapture-last":
            capture.recapture_last()
        if command == "clear-last":
            capture.clear_recent()
        if command == "pin-clipboard":
            capture.pin_clipboard()
        if command == "restore-pin":
            capture.restore_pin()
        if command == "clear-pins":
            capture.pins.clear_history()
        if command == "enable-pin-input":
            capture.pins.set_passthrough(False)
        if command == "toggle-pin-input":
            capture.pins.toggle_passthrough()
        if command == "toggle-hotkeys":
            if hotkeys.enabled:
                hotkeys.disable()
            else:
                hotkeys.apply(store.current)
        return None

    def tray_action(command):
        if not closing:
            try:
                after = handle(command)
            except CommandRejected as error:
                if command == "restart":
                    capture._warn(tr("请先完成或取消当前任务，再重启 KuroCapture") if str(error) == "busy"
                                  else tr("请先完成待确认的设置修改，再重启 KuroCapture"))
                return
            if after is not None:
                after()

    server = CommandServer(handle)
    tray = AppTray(app, tray_action, hotkeys, capture.pins, capture=capture)
    notices = Notices(tray.icon.showMessage)
    capture.notices = notices
    capture.feedback.connect(notices.publish)
    apply(store.current)
    prune = Thread(target=cleanup, args=(store.current,), name="storage-prune", daemon=True)
    prune.start()
    try:
        server.listen(endpoint)
        handle(initial_command)
        code = app.exec()
    finally:
        server.close()
        tray.close()
        if window is not None:
            window.shutdown(wait=True)
        screen_lock.shutdown()
        capture.close(wait=True)
        prune.join()
        cleanup(store.current, exiting=True)
        hotkeys.shutdown()
    if code == RESTART_EXIT and restart is not None:
        try:
            restart()
        except OSError as error:
            message = tr("重启失败：{v0}", v0=error)
            print(message, file=sys.stderr)
            if qt_platform == "xcb":
                QMessageBox.critical(None, APP_NAME, message)
            return 1
    return code
