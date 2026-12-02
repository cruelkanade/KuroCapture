"""StatusNotifier/XEmbed tray and actions on the already running instance."""

from PySide6.QtDBus import QDBusConnection
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QInputDialog, QMenu, QSystemTrayIcon

from ..identity import APP_NAME, ICON_PATH, TRAY_ICON_PATH
from ..i18n import tr
from .theme import style_widget

def app_icon():
    return QIcon(str(ICON_PATH))


def tray_status():
    interface = QDBusConnection.sessionBus().interface()
    watcher = interface.isServiceRegistered("org.kde.StatusNotifierWatcher") if interface else None
    status_notifier = bool(watcher and watcher.isValid() and watcher.value())
    available = QSystemTrayIcon.isSystemTrayAvailable()
    if available:
        return tr("可用 · StatusNotifier / AppIndicator" if status_notifier else "可用 · Qt 系统托盘")
    if status_notifier:
        return tr("检测到 AppIndicator 服务，Qt 暂未接入")
    return tr("未检测到可用托盘，可使用命令行或应用入口")


class AppTray:
    def __init__(self, app, dispatch, shortcuts=None, pins=None, *, capture=None):
        self.icon = QSystemTrayIcon(QIcon(str(TRAY_ICON_PATH)), app)
        self.icon.setToolTip(APP_NAME)
        self.menu = QMenu()
        self.menu.setProperty("captureVisibleContent", True)
        style_widget(self.menu)
        self.menu.aboutToShow.connect(lambda: style_widget(self.menu))
        labels = []

        def add(menu, action, label, **fields):
            entry = menu.addAction(tr(label, **fields))
            labels.append((entry, label, fields))
            entry.setObjectName(action)
            entry.triggered.connect(lambda _checked=False: dispatch(action))
            return entry

        shot = add(self.menu, "capture", "截图")
        restore = add(self.menu, "restore-last", "恢复截图")
        def group(menu, label):
            child = menu.addMenu(tr(label))
            child.setProperty("captureVisibleContent", True)
            labels.append((child.menuAction(), label, {}))
            return child

        delay = group(self.menu, "延时截图")
        presets = [add(delay, f"delay:{seconds}", "{v0} 秒", v0=seconds) for seconds in (3, 5, 10)]
        custom = delay.addAction(tr("自定义…"))
        labels.append((custom, "自定义…", {}))

        def custom_delay():
            initial = capture.preferences.delay_seconds if capture is not None else 5
            dialog = QInputDialog()
            dialog.setWindowTitle(APP_NAME)
            dialog.setLabelText(tr("延时（秒）"))
            dialog.setInputMode(QInputDialog.InputMode.IntInput)
            dialog.setIntRange(1, 120)
            dialog.setIntValue(initial)
            style_widget(dialog)
            if dialog.exec():
                dispatch(f"delay:{dialog.intValue()}")

        custom.triggered.connect(custom_delay)
        cancel_delay = add(delay, "cancel-delay", "取消计时")
        more = group(self.menu, "更多功能")
        add(more, "recapture-last", "重截上一次区域")
        add(more, "pin-clipboard", "贴剪贴板图片")
        restore_pin = add(more, "restore-pin", "恢复贴图")
        release = add(more, "enable-pin-input", "解除贴图穿透")
        if pins is not None:
            submenu = group(more, "单张贴图穿透")
            submenu.aboutToShow.connect(lambda: pins.populate_input_menu(submenu))
        toggle = add(more, "toggle-hotkeys", "启用全局快捷键")
        add(self.menu, "show", "设置")
        add(self.menu, "restart", "重启 KuroCapture")
        add(self.menu, "quit", "退出")

        def refresh():
            for entry, action, label in ((shot, "capture", "截图"), (restore, "restore-last", "恢复截图")):
                key = shortcuts.active.get(action) if shortcuts else None
                label = tr(label)
                entry.setText(f"{label} ({key})" if key else label)
            pending = capture.delay_pending if capture is not None else False
            idle = not capture.busy if capture is not None else True
            if capture is not None:
                shot.setEnabled(idle)
                restore.setEnabled(idle and capture.recent is not None and capture.recent.pixels is not None)
            for entry in (*presets, custom):
                entry.setEnabled(idle)
            cancel_delay.setVisible(pending)
            if pins is not None:
                restore_pin.setEnabled(idle and bool(pins.closed))
                release.setEnabled(any(window.passthrough for window in pins.windows))
                submenu.menuAction().setVisible(bool(pins.windows))
            if shortcuts is not None:
                toggle.setText(tr("禁用全局快捷键" if shortcuts.enabled else "启用全局快捷键"))
                toggle.setEnabled(shortcuts.supported and not shortcuts.pending)

        self.menu.aboutToShow.connect(refresh)
        more.aboutToShow.connect(refresh)
        delay.aboutToShow.connect(refresh)
        if capture is not None:
            capture.delay_changed.connect(refresh)
        if shortcuts is not None:
            shortcuts.changed.connect(refresh)
        def retranslate():
            for entry, label, fields in labels:
                entry.setText(tr(label, **fields))
            refresh()
        self.retranslate = retranslate
        retranslate()
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(lambda reason: dispatch("show")
                                    if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.icon.show()

    def close(self):
        self.icon.hide()
        self.icon.setContextMenu(None)
        self.menu.close()
        self.menu.deleteLater()
        self.icon.deleteLater()
