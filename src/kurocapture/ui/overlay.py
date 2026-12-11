"""Paint a frozen output and interact with a physical-pixel selection."""

from time import perf_counter

from PySide6.QtCore import QPointF, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from ..i18n import tr
from ..capture.selection import Selection, contains_point, handles, intersection
from ..geometry import DisplayMapping, PixelRect
from ..preferences import Preferences
from .images import image_from_bgr
from .theme import HANDLE_SIZE, HIT_RADIUS, current_theme

C = Qt.CursorShape
CURSORS = {"nw": C.SizeFDiagCursor, "se": C.SizeFDiagCursor, "ne": C.SizeBDiagCursor,
           "sw": C.SizeBDiagCursor, "n": C.SizeVerCursor, "s": C.SizeVerCursor,
           "w": C.SizeHorCursor, "e": C.SizeHorCursor, "move": C.SizeAllCursor,
           "new": C.CrossCursor}


class CaptureOverlay(QWidget):
    confirmed = Signal(object)
    cancelled = Signal()
    selection_changed = Signal(object)
    painted = Signal()

    def __init__(self, frame, mapping: DisplayMapping, windows: tuple[PixelRect, ...], preferences=None,
                 *, borrow_pixels=False):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.X11BypassWindowManagerHint | Qt.WindowType.Tool)
        self.setWindowTitle(tr("选区"))
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(C.CrossCursor)
        self.mapping = mapping
        self.desktop_layout = None
        self.preview_owner = None
        self.preferences = preferences or Preferences()
        self.selection = Selection(mapping.physical)
        begun = perf_counter()
        pixels = frame.crop(mapping.physical, copy=False)
        self._preview_pixels = pixels if borrow_pixels else None
        self.base = image_from_bgr(pixels, copy=not borrow_pixels)
        self.conversion_ms = (perf_counter()-begun)*1000
        self._windows = ()
        self.set_windows(windows)
        self.hover = None
        self.pointer = None
        self._gesture = None
        self._first_paint = True
        self._magnifier = self.preferences.magnifier
        self._refresh_theme()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._refresh_theme)
        logical = mapping.logical
        self.setGeometry(round(logical.left), round(logical.top),
                         round(logical.right - logical.left), round(logical.bottom - logical.top))

    @Slot()
    def _refresh_theme(self):
        self.theme = current_theme(self.preferences.theme, self.preferences.accent_color)
        self.update()

    def set_windows(self, windows):
        if self.preferences.window_hover:
            self._windows = tuple(part for win in windows
                                  if (part := intersection(win, self.mapping.physical)))

    def accent(self):
        return QColor(self.preferences.border_color or self.theme.selection_accent)

    def attach_desktop(self, layout):
        self.desktop_layout = layout
        self.selection.bounds = layout.selection_extent(self.mapping)

    def root_point(self, position):
        bounds, dpr = self.mapping.physical, self.mapping.dpr
        return bounds.left + round(position.x()*dpr), bounds.top + round(position.y()*dpr)

    def pixel_point(self, position: QPointF, *, edge=False) -> tuple[int, int]:
        b = self.selection.bounds
        x, y = self.selection.anchor(self.root_point(position))
        # A pointer cannot leave the last scanline of a standalone screen.
        if edge:
            x = b.right if x >= b.right - 1 else x
            y = b.bottom if y >= b.bottom - 1 else y
        return x, y

    def local_rect(self, rect: PixelRect) -> QRectF:
        b = self.mapping.physical
        return QRectF(rect.left - b.left, rect.top - b.top, rect.width, rect.height)

    def sync_selection(self):
        self.selection_changed.emit(self.selection.rect)
        self.update()

    def reset_selection(self):
        self.selection.rect = None
        self.sync_selection()

    def confirm(self):
        if self.selection.rect is not None:
            self.confirmed.emit(self.selection.rect)

    def _paint_selection(self, painter, rect):
        painter.drawImage(QPointF(), self.base)
        b = self.mapping.physical
        outer = QRectF(0, 0, b.width, b.height)
        painter.save()
        if rect is not None:
            painter.setClipRegion(QRegion(outer.toRect()) - QRegion(self.local_rect(rect).toRect()))
        painter.fillRect(outer, QColor(11, 23, 32, round(self.preferences.mask_opacity * 2.55)))
        painter.restore()
        if rect is None:
            return
        self._paint_layer(painter)
        accent = self.accent()
        painter.setPen(QPen(accent, self.preferences.border_width * self.mapping.dpr))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        target = self.local_rect(rect)
        painter.drawRect(target)
        if (self.selection.rect is not None or self.preview_owner is not None) and self._show_handles():
            for x, y in handles(rect).values():
                self._handle(painter, x - b.left, y - b.top)
        if self.preview_owner is not None:
            return
        caption = f"{rect.width} × {rect.height} px"
        metrics = painter.fontMetrics()
        w, h = metrics.horizontalAdvance(caption) + 16 * self.mapping.dpr, metrics.height() + 8
        text_box = QRectF(max(0, min(target.left(), b.width-w-3)), max(1, target.top()-h-5), w, h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawRoundedRect(text_box, 5*self.mapping.dpr, 5*self.mapping.dpr)
        painter.setPen(QColor("#16222c" if accent.lightness() >= 145 else "#ffffff"))
        painter.drawText(text_box, Qt.AlignmentFlag.AlignCenter, caption)

    def _paint_layer(self, _painter):
        pass

    def _show_handles(self):
        return self.preferences.handles

    def _handle(self, painter, x, y, size=HANDLE_SIZE):
        size *= self.mapping.dpr
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.accent(), self.mapping.dpr))
        painter.setBrush(QColor(self.theme.field))
        painter.drawRoundedRect(QRectF(x-size/2, y-size/2, size, size), size / 3, size / 3)
        painter.restore()

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            scale = self.mapping.dpr
            painter.scale(1 / scale, 1 / scale)
            font = painter.font()
            font.setPixelSize(round(13 * scale))
            painter.setFont(font)
            selected = self.preview_owner.selection.rect if self.preview_owner is not None else self.selection.rect
            self._paint_selection(painter, selected or self.hover)
            if self._magnifier and self.pointer is not None and selected is None:
                self._paint_magnifier(painter)
        if self._first_paint:
            self._first_paint = False
            self.painted.emit()

    def sample(self):
        b = self.mapping.physical
        x, y = self.pointer or (b.left, b.top)
        return self.base.pixelColor(max(0, min(x-b.left, self.base.width()-1)),
                                    max(0, min(y-b.top, self.base.height()-1)))

    def _paint_magnifier(self, painter):
        b = self.mapping.physical
        x, y = self.pointer[0] - b.left, self.pointer[1] - b.top
        side = min(117, b.width, b.height - 46)
        if side < 30:
            return
        xx = x + 24 if x + side + 24 < b.width else x - side - 24
        yy = y + 24 if y + side + 70 < b.height else y - side - 70
        xx, yy = max(0, xx), max(0, yy)
        target = QRectF(xx, yy, side, side)
        painter.fillRect(target, QColor(self.theme.field))
        requested = QRectF(x - 6, y - 6, 13, 13)
        source = requested.intersected(QRectF(self.base.rect()))
        factor = side / 13
        painter.drawImage(QRectF(xx + (source.x()-requested.x()) * factor,
                                 yy + (source.y()-requested.y()) * factor,
                                 source.width() * factor, source.height() * factor), self.base, source)
        painter.setPen(QPen(self.accent(), self.mapping.dpr))
        painter.drawRect(target)
        painter.drawLine(target.center() - QPointF(7, 0), target.center() + QPointF(7, 0))
        painter.drawLine(target.center() - QPointF(0, 7), target.center() + QPointF(0, 7))
        color = self.sample()
        legend = QRectF(xx, yy + side, side, 46)
        painter.fillRect(legend, QColor(self.theme.panel))
        painter.fillRect(QRectF(xx + 5, yy + side + 5, 9, 9), color)
        painter.setPen(QColor(self.theme.ink))
        painter.drawText(legend, Qt.AlignmentFlag.AlignCenter,
                         f"{color.name().upper()}\n{color.red()}, {color.green()}, {color.blue()}")

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = self.pixel_point(event.position())
        part = self.selection.hit(point, round(HIT_RADIUS * self.mapping.dpr))
        if part == "new":
            point = self.pixel_point(event.position(), edge=True)
        self._gesture = (part, point, self.selection.rect)

    def mouseMoveEvent(self, event):
        point = self.pointer = self.pixel_point(event.position())
        if self._gesture is None:
            part = self.selection.hit(point, round(HIT_RADIUS * self.mapping.dpr))
            self.setCursor(CURSORS[part])
            self.hover = next((w for w in self._windows if contains_point(w, point)), None) if not self.selection.rect else None
            self.update()
        else:
            self._drag(self.pixel_point(event.position(), edge=self._gesture[0] != "move"))

    def _drag(self, point):
        part, start, rect = self._gesture
        previous = self.selection.rect
        if part == "new":
            self.selection.create(start, point)
        else:
            self.selection.adjust(rect, part, point[0] - start[0], point[1] - start[1])
        if self.selection.rect and self.desktop_layout and not self.desktop_layout.covers_root_selection(self.selection.rect):
            self.selection.rect = previous
        self.sync_selection()

    def mouseReleaseEvent(self, event):
        if self._gesture is None or event.button() != Qt.MouseButton.LeftButton:
            return
        part, start, _ = self._gesture
        point = self.pointer = self.pixel_point(event.position())
        edge = self.pixel_point(event.position(), edge=part != "move")
        self._drag(edge)
        if part == "new" and self.selection.rect is None and start == edge:
            visible = next((w for w in self._windows if contains_point(w, point)), None)
            if visible:
                self.selection.pick(visible)
                self.sync_selection()
        self._gesture = None

    def mouseDoubleClickEvent(self, event):
        if (self.preferences.double_click_copy and event.button() == Qt.MouseButton.LeftButton and self.selection.rect
                and contains_point(self.selection.rect, self.pixel_point(event.position()))):
            self._gesture = None
            self.confirm()

    def keyPressEvent(self, event):
        key = event.key()
        K = Qt.Key
        if key == K.Key_Escape:
            self.cancelled.emit()
        elif key in (K.Key_Enter, K.Key_Return):
            self.confirm()
        elif key == K.Key_R:
            self.reset_selection()
        elif key == K.Key_A and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.selection.pick(self.mapping.physical)
            self.sync_selection()
        elif key == K.Key_C and self.pointer is not None and self.selection.rect is None:
            QApplication.clipboard().setText(self.sample().name().upper())
        elif key in (K.Key_Left, K.Key_Right, K.Key_Up, K.Key_Down) and self.selection.rect:
            previous = self.selection.rect
            dx = int(key == K.Key_Right) - int(key == K.Key_Left)
            dy = int(key == K.Key_Down) - int(key == K.Key_Up)
            part = "move"
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                part = "e" if dx else "s"
            elif event.modifiers() & Qt.KeyboardModifier.AltModifier:
                part = "w" if dx else "n"
            self.selection.adjust(self.selection.rect, part, dx, dy)
            if self.desktop_layout and not self.desktop_layout.covers_root_selection(self.selection.rect):
                self.selection.rect = previous
            self.sync_selection()
        else:
            super().keyPressEvent(event)
