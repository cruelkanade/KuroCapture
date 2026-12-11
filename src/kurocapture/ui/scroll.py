"""Non-activating scroll capture controls, always outside the sampled pixels."""

from math import ceil, floor

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from ..i18n import tr
from ..capture.stitch import ScrollState
from ..geometry import PixelRect
from ..platform.windows import WindowQuery
from ..preferences import Preferences
from .images import image_from_bgr
from .scale import FlowLayout, UiScale
from .theme import current_theme, style_widget

FLAGS = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
         | Qt.WindowType.X11BypassWindowManagerHint | Qt.WindowType.WindowDoesNotAcceptFocus
         | Qt.WindowType.NoDropShadowWindowHint)
MESSAGES = {
    ScrollState.WAITING: "页面静止，等待滚动", ScrollState.CHECKING: "正在确认位置…",
    ScrollState.APPENDED: "已拼接 · 继续手动滚动",
    ScrollState.REVERSE: "已回滚 · 未重复追加", ScrollState.RECOVERED: "已恢复连续",
    ScrollState.GAP: "暂停追加，请向上回滚", ScrollState.LIMIT: "已达到长图预算",
    ScrollState.PAUSED: "已暂停",
}


def panel_position(available, selected, width, height):
    """Choose a panel rectangle outside the selection in Qt logical coordinates."""
    for screen in available:
        if width > screen.width() or height > screen.height():
            continue
        x = min(max(selected.x(), screen.left()), screen.right()-width+1)
        y = min(max(selected.y(), screen.top()), screen.bottom()-height+1)
        for left, top in ((selected.right()+9, y), (selected.left()-width-8, y),
                          (x, selected.bottom()+9), (x, selected.top()-height-8), (x, y)):
            candidate = QRect(left, top, width, height)
            if screen.contains(candidate) and not candidate.intersects(selected.adjusted(-3, -3, 3, 3)):
                return candidate
    raise ValueError(tr("选区周围没有控制栏空间，请缩小选区"))


def outside_edges(rect, bounds, width=3):
    edge = width + 1
    for coords in ((rect.left-edge, rect.top-edge, rect.right+edge, rect.top-1),
                   (rect.left-edge, rect.bottom+1, rect.right+edge, rect.bottom+edge),
                   (rect.left-edge, rect.top-1, rect.left-1, rect.bottom+1),
                   (rect.right+1, rect.top-1, rect.right+edge, rect.bottom+1)):
        l, t, r, b = coords
        l, t, r, b = max(l, bounds.left), max(t, bounds.top), min(r, bounds.right), min(b, bounds.bottom)
        if l < r and t < b:
            yield PixelRect(l, t, r, b)


class BorderStrip(QWidget):
    def __init__(self, color):
        super().__init__(None, FLAGS | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.color = QColor(color)

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), self.color)


class RegionPanel(QWidget):
    request = Signal(str)

    def __init__(self, origin, title, scale=100, preferences=None):
        super().__init__(None, FLAGS)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        # Compositor shadows can enter the recording even when its native bounds are clear.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle(title)
        self._ui_scale = UiScale(scale)
        self._ui_scale.font(self)
        self._borders = []
        rect, display = origin.rect, origin.display
        self._region = rect
        self._display = display
        prefs = preferences or Preferences()
        thickness = max(1, round(prefs.border_width*display.dpr)) if preferences is not None else 3
        self._border_rects = tuple(outside_edges(rect, display.physical, thickness))
        theme = current_theme(prefs.theme, prefs.accent_color) if preferences is not None else current_theme()
        self._color = prefs.border_color or theme.selection_accent

    def place(self):
        rect, display = self._region, self._display
        x, y = display.logical_origin(rect.left, rect.top)
        right, bottom = display.logical_origin(rect.right, rect.bottom)
        selected = QRect(floor(x), floor(y), ceil(right)-floor(x), ceil(bottom)-floor(y))
        screens = sorted(QApplication.screens(), key=lambda screen: not screen.geometry().contains(selected.topLeft()))
        available = [screen.availableGeometry() for screen in screens]
        geometry = panel_position(available, selected, self.width(), self.height())
        self.setScreen(next(screen for screen in screens if screen.availableGeometry().contains(geometry)))
        self.setGeometry(geometry)

    def show_safe(self):
        self.show()
        for rect in self._border_rects:
            window = BorderStrip(self._color)
            x, y = self._display.logical_origin(rect.left, rect.top)
            if screen := QApplication.screenAt(QPoint(round(x), round(y))):
                window.setScreen(screen)
            window.setGeometry(round(x), round(y), max(1, round(rect.width/self._display.dpr)),
                               max(1, round(rect.height/self._display.dpr)))
            self._borders.append(window)
            window.show()
        QApplication.sync()
        if QApplication.platformName() == "xcb":
            query = WindowQuery()
            try:
                for window, rect in zip(self._borders, self._border_rects):
                    query.configure_owned(window.winId(), rect)
                for window in (self, *self._borders):
                    area = query.owned_bounds(window.winId())
                    origin = self._region
                    if (area.left < origin.right and area.right > origin.left
                            and area.top < origin.bottom and area.bottom > origin.top):
                        raise ValueError(tr("采集控制栏与选区发生重叠，请调整选区"))
            finally:
                query.close()
        self._timer.start()

    def dispose(self):
        self._timer.stop()
        self.hide()
        for border in self._borders:
            border.hide()
            border.deleteLater()
        self._borders.clear()
        self.deleteLater()

    def windows(self):
        return (self, *self._borders)


class ScrollPanel(RegionPanel):
    def __init__(self, origin, job, scale=100, preferences=None):
        super().__init__(origin, tr("手动长截图"), scale, preferences)
        self._job = job
        self._identity = None
        self._paused = False
        self._confirm_partial = False
        rect = origin.rect
        self.setObjectName("scrollPanel")
        px = self._ui_scale.px
        root = QVBoxLayout(self)
        root.setContentsMargins(px(10), px(9), px(10), px(9))
        root.setSpacing(px(5))
        title = QLabel(tr("手动长截图"))
        title.setStyleSheet("font-weight: 700")
        root.addWidget(title)
        self.status = QLabel(tr("等待第一帧…"))
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.size_note = QLabel(f"{rect.width} × {rect.height} px")
        root.addWidget(self.size_note)
        self.preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedHeight(min(px(152), self.screen().availableGeometry().height()//3))
        self.preview.setStyleSheet("background: palette(base); border-radius: 6px")
        root.addWidget(self.preview)
        controls = QWidget()
        row = FlowLayout(controls, (0, 0, 0, 0), px(4))
        self.pause = QPushButton(tr("暂停"))
        self.pause.clicked.connect(self._toggle_pause)
        self.finish = QPushButton(tr("完成"))
        self.finish.clicked.connect(self._finish)
        cancel = QPushButton(tr("取消"))
        cancel.clicked.connect(lambda: self.request.emit("cancel"))
        for button in (self.pause, self.finish, cancel):
            row.addWidget(button)
        root.addWidget(controls)
        self.partial = QPushButton(tr("保留不完整结果"))
        self.partial.clicked.connect(self._partial)
        self.partial.setEnabled(False)
        root.addWidget(self.partial)
        style_widget(self)
        width = min(px(222), self.screen().availableGeometry().width()-px(12))
        self.setFixedSize(width, max(root.heightForWidth(width), px(316) - px(152) + self.preview.height()))
        self.place()
        self._timer = QTimer(self)
        self._timer.setInterval(90)
        self._timer.timeout.connect(self.refresh)

    def refresh(self):
        update = self._job.latest()
        if update is None or update is self._identity:
            return
        self._identity = update
        self.size_note.setText(f"{update.width} × {update.height} px")
        note = tr(MESSAGES[update.state])
        unsafe = update.state in (ScrollState.GAP, ScrollState.LIMIT)
        if not unsafe or not self._confirm_partial:
            self.status.setText(f"{note}\n{update.detail}" if update.detail else note)
        if not unsafe:
            self._confirm_partial = False
            self.partial.setText(tr("保留不完整结果"))
        self.partial.setEnabled(unsafe)
        self.finish.setEnabled(not unsafe and update.state is not ScrollState.CHECKING)
        self.pause.setEnabled(True)
        if update.pixels is not None and (update.pixels is not getattr(self, "_pixels", None)):
            self._pixels = update.pixels
            image = image_from_bgr(update.pixels)
            self.preview.setPixmap(QPixmap.fromImage(image).scaled(
                self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))

    def _toggle_pause(self):
        self._paused = not self._paused
        self.pause.setText(tr("恢复") if self._paused else tr("暂停"))
        self.request.emit("pause" if self._paused else "run")

    def _finish(self):
        self._paused = False
        self.pause.setText(tr("暂停"))
        self.finish.setEnabled(False)
        self.pause.setEnabled(False)
        self.status.setText(tr("正在核对最后一帧…"))
        self.request.emit("finish")

    def _partial(self):
        if self._confirm_partial:
            self.request.emit("partial")
        else:
            self._confirm_partial = True
            self.status.setText(tr("结果可能缺页。再次点击仅保留已确认部分。"))
            self.partial.setText(tr("确认保留不完整结果"))
