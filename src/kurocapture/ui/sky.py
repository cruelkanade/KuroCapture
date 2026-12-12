"""KuroCapture's slanted desktop controls. Painting uses logical pixels only."""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QLabel, QPushButton, QRadioButton, QSizePolicy,
                               QStyle, QStyledItemDelegate, QToolButton, QWidget)

from ..identity import APP_NAME
from .icons import icon
from .scale import FlowLayout
from .tray import app_icon

INK = "#243957"
NAVY = "#2e496b"
YELLOW = "#ffe328"
CYAN = "#00baf3"
TABS = ("general", "keyboard", "appearance", "capture", "pin", "ocr",
        "storage", "scroll", "diagnose", "gif", "about")


def _plate(p, r, color, edge=None, facets=0, selected=False):
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    x, y, w, h = r.x(), r.y(), r.width(), r.height()
    skew = min(h*.26, w*.12)
    poly = QPolygonF([QPointF(x+skew, y), QPointF(x+w, y),
                      QPointF(x+w-skew, y+h), QPointF(x, y+h)])
    p.setPen(QPen(QColor(edge), 1) if edge else Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPolygon(poly)
    p.setPen(Qt.PenStyle.NoPen)
    if selected:
        p.setBrush(QColor(YELLOW))
        b = max(3, h*.14)
        p.drawPolygon(QPolygonF([QPointF(x+skew, y), QPointF(x+skew+b, y),
                                 QPointF(x+b, y+h), QPointF(x, y+h)]))
    if facets:
        side = min(h*.57, w*.19)
        for i, alpha in enumerate((.58, .24, .93, .38, .62, .26)):
            xx = x+w-skew-(1+i//2)*side
            yy = y+(i%2)*h/2
            p.setBrush(QColor(255, 255, 255, round(alpha*facets)))
            p.drawPolygon(QPolygonF([QPointF(xx, yy), QPointF(xx+side, yy),
                                     QPointF(xx+side*.5, yy+h/2)]))
    p.restore()


def _font(source, size):
    font = QFont(source)
    font.setBold(True)
    font.setPixelSize(size)
    return font


class Brand(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.mark = app_icon()
        self.setAccessibleName(APP_NAME)
        self.close_button = QToolButton(self)
        self.close_button.clicked.connect(parent.close)

    def sync(self, theme, scale):
        self.theme = theme
        self.setFixedHeight(min(86, scale.px(65)))
        side = round(self.height()*.59)
        self.close_button.setFixedSize(side, side)
        self.close_button.setIconSize(QSize(round(side*.72), round(side*.72)))
        self.close_button.setIcon(icon("cancel", theme.ink, self.devicePixelRatioF(), side))
        self._position()
        self.update()

    def _position(self):
        self.close_button.move(self.width()-self.close_button.width()-14,
                               (self.height()-self.close_button.height())//2)

    def resizeEvent(self, event):
        self._position()
        super().resizeEvent(event)

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        s = min(h*.45, (w-120)/9)
        with QPainter(self) as p:
            p.setFont(_font(self.font(), max(14, round(s))))
            p.setPen(QColor(self.theme.ink))
            tw = p.fontMetrics().horizontalAdvance(APP_NAME)
            left = (w-tw-s*1.6)/2
            self.mark.paint(p, QRectF(left, h*.46-s*.64, s*1.28, s*1.28).toRect())
            p.drawText(QRectF(left+s*1.6, 0, tw+6, h*.9), Qt.AlignmentFlag.AlignVCenter, APP_NAME)
            p.fillRect(QRectF(w*.5-s*1.72, h-9, s*3.44, 5), QColor(YELLOW))
            p.fillRect(14, h-1, w-28, 1, QColor(self.theme.border))


class Tabs(QStyledItemDelegate):
    def __init__(self, window):
        super().__init__(window.nav)
        self.window = window

    def sizeHint(self, option, index):
        return QSize(60, self.window._current_scale.px(47))

    def paint(self, p, option, index):
        t = self.window.sky_theme
        px = self.window._current_scale.px
        chosen = option.state & QStyle.StateFlag.State_Selected
        hover = option.state & QStyle.StateFlag.State_MouseOver
        r = QRectF(option.rect).adjusted(2, px(3), -2, -px(5))
        color = "#ffffff" if chosen else t.ink
        p.save()
        _plate(p, r.translated(0, px(2)), "#2a273c53")
        _plate(p, r, NAVY if chosen else t.hover if hover else t.field,
               None if chosen else t.border, 27 if chosen else 0, chosen)
        s = min(px(21), round(r.width()*.26))
        x = r.x()+max(r.height()*.31, r.width()*.14)
        text = str(index.data())
        p.setFont(_font(option.font, px(15)))
        if r.width() < s+px(56):
            x = r.center().x()-s/2
        icon(TABS[index.row()], color, self.window.devicePixelRatioF(), s).paint(
            p, QRectF(x, r.center().y()-s/2, s, s).toRect())
        if r.width() >= s+px(56):
            x += s+px(10)
            room = int(r.right()-x-r.height()*.26)
            if p.fontMetrics().horizontalAdvance(text) > room:
                p.setFont(_font(option.font, px(13)))
            p.setPen(QColor(color))
            label = p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room)
            p.drawText(QRectF(x, r.y(), room+2, r.height()), Qt.AlignmentFlag.AlignVCenter, label)
        p.restore()


class Heading(QLabel):
    def __init__(self, title):
        super().__init__(title)
        self.setObjectName("settingsHeading")

    def paintEvent(self, event):
        t = self.window().sky_theme
        with QPainter(self) as p:
            r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            _plate(p, r, "#354b66" if t.panel != "#ffffff" else "#d3e3f3", facets=84)
            p.setPen(QColor(t.ink))
            p.drawText(r.adjusted(r.height()*.52, 0, -r.height()*.32, 0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap, self.text())


class Restore(QPushButton):
    def paintEvent(self, event):
        with QPainter(self) as p:
            r = QRectF(self.rect()).adjusted(2, 1, -2, -4)
            _plate(p, r.translated(0, 2), "#34243957")
            _plate(p, r, "#55cef5" if self.isDown() else "#76dbfa" if self.underMouse() else "#95e5fc",
                   INK if self.hasFocus() else None, 100)
            p.setPen(QColor(INK))
            width = max(1, p.fontMetrics().horizontalAdvance(self.text()))
            room = r.width()-r.height()*.5
            if width > room:
                p.setFont(_font(self.font(), max(11, int(self.font().pixelSize()*room/width))))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())


class Choices(QWidget):
    """Expose the existing value widget through an accessible group of radio buttons."""
    def __init__(self, source, labels):
        super().__init__()
        self.source = source
        source.setParent(self)
        source.hide()
        row = FlowLayout(self, (0, 0, 0, 0), 9)
        self.buttons = []
        for i, text in enumerate(labels):
            button = QRadioButton(text)
            button.clicked.connect(lambda _, value=i: self.choose(value))
            row.addWidget(button)
            self.buttons.append(button)
        signal = source.toggled if isinstance(source, QCheckBox) else source.currentIndexChanged
        signal.connect(self.sync)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def choose(self, i):
        if isinstance(self.source, QCheckBox):
            self.source.setChecked(i == 0)
        else:
            self.source.setCurrentIndex(i)

    def sync(self):
        i = int(not self.source.isChecked()) if isinstance(self.source, QCheckBox) else self.source.currentIndex()
        self.buttons[i].setChecked(True)


class Swatch(QToolButton):
    def __init__(self, color):
        super().__init__()
        self.color = color
        self.selected = False
        self.setToolTip(color)
        self.setAccessibleName(color)

    def mark(self, value):
        self.selected = self.color.lower() == value.lower()
        self.update()

    def paintEvent(self, event):
        s = min(self.width(), self.height())
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            r = QRectF(self.rect())
            if self.selected or self.hasFocus() or self.underMouse():
                p.setPen(QPen(QColor(CYAN if self.selected else "#7993af"), max(1.3, s*.07)))
                p.drawEllipse(r.adjusted(1, 1, -1, -1))
            p.setBrush(QColor(self.color))
            p.setPen(QColor("#4090a3b6"))
            p.drawEllipse(r.adjusted(s*.15, s*.15, -s*.15, -s*.15))


class WidthButton(QToolButton):
    """Provide one-click stroke presets alongside the exact width input."""
    def __init__(self, spin, width):
        super().__init__()
        self.spin = spin
        self.value = width
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(f"{width} px")
        self.setAccessibleName(self.toolTip())
        self.clicked.connect(lambda: spin.setValue(width))
        spin.valueChanged.connect(lambda _: self.update())

    def paintEvent(self, event):
        ratio = self.width()/32
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = self.palette().buttonText().color()
            if self.spin.value() == self.value or self.underMouse():
                p.fillRect(self.rect(), QColor("#3000baf3"))
                p.fillRect(0, self.height()-2, self.width(), 2, QColor(CYAN))
            p.setPen(QPen(color, self.value*ratio, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(7*ratio, self.height()/2), QPointF(25*ratio, self.height()/2))
