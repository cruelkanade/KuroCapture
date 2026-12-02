"""Independent, always-on-top image windows with native-resolution output."""

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRect, Qt, Signal
from PySide6.QtGui import QCursor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QWidget

from ..i18n import tr
from ..geometry import LogicalRect, PixelRect
from ..platform.windows import WindowQuery
from ..services.output import save_image
from ..preferences import Preferences
from .images import clipboard_image
from .output_dialog import choose_destination
from .theme import style_widget

PIN_HISTORY_COUNT = 6
PIN_HISTORY_BYTES = 64 * 1024**2


@dataclass(frozen=True)
class ClosedPin:
    image: QImage
    geometry: QRect
    scale: float
    opacity: int
    native: PixelRect | None
    dpr: float


class PinWindow(QWidget):
    closing = Signal(object)

    def __init__(self, source: QImage, preferences=None, *, region=None):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.X11BypassWindowManagerHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        if source.isNull():
            raise ValueError(tr("没有可贴到桌面的图像"))
        self.setWindowTitle(tr("贴图"))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setProperty("restoreAfterCapture", True)
        self.preferences = preferences or Preferences()
        self._source = QImage(source)
        self._source.setDevicePixelRatio(1)
        if self._source.isNull():
            raise RuntimeError(tr("无法为贴图分配内存"))
        self._anchor = None
        self._native = None
        self.passthrough = False
        self.opacity = self.preferences.pin_opacity
        self.setWindowOpacity(self.opacity/100)
        self.place_initial(region)

    def place_initial(self, region):
        source = self._source
        position = self.preferences.pin_position
        point = QCursor.pos()
        if region is not None and position == "original":
            point = QPointF(*region.display.logical_origin(region.rect.left, region.rect.top)).toPoint()
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        self.setScreen(screen)
        available = screen.availableGeometry()
        dpr = screen.devicePixelRatio()
        fraction = self.preferences.pin_size / 100
        native_scale = 1 / dpr
        if region is not None and source.width() / dpr <= available.width() and source.height() / dpr <= available.height():
            self._scale = native_scale
        else:
            self._scale = min(native_scale, available.width()*fraction / source.width(),
                              available.height()*fraction / source.height())
        self._resize_image()
        if position == "center" or (position == "original" and region is None):
            point = available.center() - self.rect().center()
        self.move(point)
        self.keep_reachable()
        if (region is not None and position == "original" and self.pos() == point
                and source.width() == region.rect.width and source.height() == region.rect.height
                and dpr == region.display.dpr and self._scale == native_scale):
            geom = available
            logical = LogicalRect(geom.x(), geom.y(), geom.x()+geom.width(), geom.y()+geom.height())
            screen_area = region.display.logical
            if (screen_area.left <= logical.left and screen_area.top <= logical.top
                    and screen_area.right >= logical.right and screen_area.bottom >= logical.bottom
                    and region.display._physical_piece(logical).contains(region.rect)):
                self._native = region.rect

    def keep_reachable(self):
        screen = QApplication.screenAt(self.geometry().center()) or QApplication.screenAt(self.pos())
        available = (screen or QApplication.primaryScreen()).availableGeometry()
        self.move(max(available.left(), min(self.x(), available.right()-self.width()+1)),
                  max(available.top(), min(self.y(), available.bottom()-self.height()+1)))

    def align_native(self):
        if self._native is None or QApplication.platformName() != "xcb":
            return
        QApplication.sync()
        query = WindowQuery()
        try:
            query.configure_owned(self.winId(), self._native)
        finally:
            query.close()
            self._native = None

    def set_passthrough(self, enabled):
        if self.passthrough == enabled:
            return
        visible = self.isVisible()
        self.passthrough = enabled
        # QWindow lets Qt update the native input shape without remapping a QWidget.
        self.winId()
        self.windowHandle().setFlag(Qt.WindowType.WindowTransparentForInput, enabled)
        if visible and not self.isVisible():
            self.show()

    def set_opacity(self, value):
        self.opacity = value
        self.setWindowOpacity(value/100)

    def closed_snapshot(self):
        native = None
        if self.isVisible() and QApplication.platformName() == "xcb":
            try:
                query = WindowQuery()
                try:
                    native = query.owned_bounds(self.winId())
                finally:
                    query.close()
            except OSError:
                pass
        return ClosedPin(self.image(), self.geometry(), self._scale, self.opacity, native, self.devicePixelRatioF())

    def closeEvent(self, event):
        self.closing.emit(self.closed_snapshot())
        super().closeEvent(event)

    def _resize_image(self):
        self.resize(max(1, round(self._source.width()*self._scale)),
                    max(1, round(self._source.height()*self._scale)))

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(self.rect(), self._source)

    def image(self) -> QImage:
        return QImage(self._source)

    def copy(self):
        QApplication.clipboard().setImage(self.image())

    def save(self, path):
        return save_image(self.image(), path, quality=self.preferences.jpeg_quality)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._anchor = event.globalPosition() - QPointF(self.pos())
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._anchor is not None:
            self.move((event.globalPosition() - self._anchor).toPoint())

    def mouseReleaseEvent(self, _event):
        self._anchor = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.preferences.pin_close == "double-click":
            self.close()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        if not steps:
            return
        before = self._scale
        maximum = min(4.0, 8192 / max(self._source.width(), self._source.height()))
        self._scale = max(min(0.08, maximum), min(maximum, before * 1.15 ** steps))
        self._resize_image()
        offset = event.position() * (1 - self._scale / before)
        self.move(self.pos() + offset.toPoint())
        event.accept()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        style_widget(menu)
        menu.addAction(tr("复制原分辨率"), self.copy)
        menu.addAction(tr("保存原分辨率"), self._save_dialog)
        levels = menu.addMenu(tr("显示不透明度"))
        for value in (20, 40, 60, 80, 100):
            choice = levels.addAction(f"{value}%")
            choice.setCheckable(True)
            choice.setChecked(self.opacity == value)
            choice.triggered.connect(lambda _checked=False, value=value: self.set_opacity(value))
        menu.addAction(tr("启用鼠标穿透"), lambda: self.set_passthrough(True))
        menu.addSeparator()
        menu.addAction(tr("关闭贴图"), self.close)
        menu.exec(event.globalPos())
        menu.deleteLater()

    def _save_dialog(self):
        path = choose_destination(self)
        if path is not None:
            try:
                self.save(path)
            except (OSError, ValueError) as error:
                dialog = QMessageBox(QMessageBox.Icon.Warning, tr("保存失败"), str(error),
                                     QMessageBox.StandardButton.Ok, self)
                style_widget(dialog)
                dialog.exec()
                dialog.deleteLater()


class PinManager:
    def __init__(self, app=None):
        self.windows = set()
        self.closed = []
        self._closing = False
        if app is not None:
            app.screenAdded.connect(self._screen_added)
            app.screenRemoved.connect(self._layout)
            for screen in app.screens():
                self._screen_added(screen)

    def _screen_added(self, screen):
        screen.availableGeometryChanged.connect(self._layout)
        self._layout()

    def _layout(self, *_):
        for window in tuple(self.windows):
            window.keep_reachable()

    def add(self, image: QImage, preferences=None, *, region=None, restored=None) -> PinWindow:
        window = PinWindow(image, preferences, region=region)
        self.windows.add(window)
        window.destroyed.connect(lambda: self.windows.discard(window))
        if restored is not None:
            window._scale = restored.scale
            window.setGeometry(restored.geometry)
            window.keep_reachable()
            screen = QApplication.screenAt(window.geometry().center()) or QApplication.primaryScreen()
            if (restored.native is not None and screen.devicePixelRatio() == restored.dpr
                    and window.geometry() == restored.geometry and screen.availableGeometry().contains(window.geometry())):
                window._native = restored.native
            window.set_opacity(restored.opacity)
        window.show()
        try:
            window.align_native()
        except OSError:
            window.close()
            raise
        window.closing.connect(self._remember_closed)
        if restored is None and window.preferences.pin_pass:
            window.set_passthrough(True)
        if restored is None and window.preferences.pin_copy_on_create:
            window.copy()
        return window

    def from_clipboard(self, preferences=None) -> PinWindow:
        return self.add(clipboard_image(QApplication.clipboard()), preferences)

    def _remember_closed(self, pin):
        if self._closing or pin.image.sizeInBytes() > PIN_HISTORY_BYTES:
            return
        self.closed.append(pin)
        while (len(self.closed) > PIN_HISTORY_COUNT
               or sum(item.image.sizeInBytes() for item in self.closed) > PIN_HISTORY_BYTES):
            self.closed.pop(0)

    def restore(self, preferences=None):
        if not self.closed:
            raise ValueError(tr("没有可恢复的贴图"))
        pin = self.closed[-1]
        window = self.add(pin.image, preferences, restored=pin)
        self.closed.pop()
        return window

    def clear_history(self):
        self.closed.clear()

    def set_passthrough(self, enabled):
        for window in self.windows:
            window.set_passthrough(enabled)

    def toggle_passthrough(self):
        self.set_passthrough(not any(window.passthrough for window in self.windows))

    def populate_input_menu(self, menu):
        menu.clear()
        ordered = sorted(self.windows, key=lambda pin: (pin.x(), pin.y(), id(pin)))
        for pin in ordered:
            action = menu.addAction(tr("贴图 {v0},{v1} · {v2}×{v3}", v0=pin.x(), v1=pin.y(), v2=pin.width(), v3=pin.height()))
            action.setCheckable(True)
            action.setChecked(pin.passthrough)
            action.toggled.connect(lambda checked, window=pin: self._change_pin_input(window, checked))

    def _change_pin_input(self, window, checked):
        if window in self.windows:
            window.set_passthrough(checked)

    def close(self):
        self._closing = True
        for window in tuple(self.windows):
            window.close()
        self.clear_history()
