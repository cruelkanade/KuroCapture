"""Scale widget metrics in logical coordinates and wrap controls on narrow screens."""

import re
from dataclasses import dataclass

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QLayout


@dataclass(frozen=True)
class UiScale:
    percent: int = 100

    def px(self, value):
        return max(1, round(value*self.percent/100)) if value else 0

    def font(self, widget):
        base = getattr(widget, "_unscaled_font", None)
        if base is None:
            base = widget._unscaled_font = QFont(widget.font())
        font = QFont(base)
        if base.pointSizeF() > 0:
            font.setPointSizeF(max(1, base.pointSizeF()*self.percent/100))
        elif base.pixelSize() > 0:
            font.setPixelSize(self.px(base.pixelSize()))
        widget.setFont(font)

    def stylesheet(self, text):
        return re.sub(r"(?<![\w.])(\d+)px\b", lambda match: f"{self.px(int(match[1]))}px", text)


class FlowLayout(QLayout):
    def __init__(self, parent, margins, gap):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(*margins)
        self.setSpacing(gap)

    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, True)

    def _visible_items(self):
        return [item for item in self._items if not item.isEmpty()]

    def sizeHint(self):
        items = self._visible_items()
        l, t, r, b = self.getContentsMargins()
        width = sum(item.sizeHint().width() for item in items) + self.spacing()*max(0, len(items)-1)
        return QSize(width+l+r, self.heightForWidth(width+l+r))

    def minimumSize(self):
        l, t, r, b = self.getContentsMargins()
        width = max((item.minimumSize().width() for item in self._visible_items()), default=0)+l+r
        return QSize(width, t+b)

    def _arrange(self, rect, move):
        l, t, r, b = self.getContentsMargins()
        gap = self.spacing()
        width = max(1, rect.width()-l-r)
        x, y, height = 0, t, 0
        for item in self._visible_items():
            hint = item.sizeHint()
            w = min(width, hint.width())
            h = max(hint.height(), item.heightForWidth(w)) if item.hasHeightForWidth() else hint.height()
            if x and x+w > width:
                x, y, height = 0, y+height+gap, 0
            if move:
                item.setGeometry(QRect(rect.x()+l+x, rect.y()+y, w, h))
            x += w+gap
            height = max(height, h)
        return y+height+b
