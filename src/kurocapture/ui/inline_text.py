"""Editable annotation anchored to an opaque screenshot's native pixel grid."""

from math import ceil, floor

from PySide6.QtCore import QPointF, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QGuiApplication, QPalette
from PySide6.QtWidgets import QFrame, QLayout, QPlainTextEdit, QVBoxLayout

from ..i18n import tr
from ..annotation.document import annotation_font
from ..capture.selection import intersection

PAD = 5


class TextInput(QPlainTextEdit):
    confirm = Signal()
    cancel = Signal()

    def __init__(self, value, parent):
        super().__init__(value, parent)
        self.preedit = ""
        self.setObjectName("annotation-text")
        self.setPlaceholderText(tr("输入文字"))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.document().setDocumentMargin(0)
        self.setStyleSheet("QPlainTextEdit { background: transparent; border: 0; padding: 0; }")
        self.viewport().setAutoFillBackground(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def inputMethodEvent(self, event):
        self.preedit = event.preeditString()
        super().inputMethodEvent(event)
        self.parentWidget().fit()

    def keyPressEvent(self, event):
        key = event.key()
        control = event.modifiers() == Qt.KeyboardModifier.ControlModifier
        if key == Qt.Key.Key_Escape or (control and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            event.accept()
            if not self.preedit:
                (self.cancel if key == Qt.Key.Key_Escape else self.confirm).emit()
            return
        super().keyPressEvent(event)


class InlineText(QFrame):
    finished = Signal(bool)

    def __init__(self, owner, annotation, canvas=None):
        self.canvas = canvas or owner
        super().__init__(self.canvas)
        self.setObjectName("annotationFrame")
        scale = self.canvas.mapping.dpr
        selected = intersection(owner.selection.rect, self.canvas.mapping.physical)
        bounds = self.canvas.local_rect(selected)
        left, top = ceil(bounds.x()/scale), ceil(bounds.y()/scale)
        self._bounds = QRect(left, top, max(1, floor((bounds.right()+1)/scale)-left),
                            max(1, floor((bounds.bottom()+1)/scale)-top))
        b = self.canvas.mapping.physical
        x, y = annotation.points[0]
        self._origin = QPointF((x-b.left)/scale-PAD, (y-b.top)/scale-PAD)
        self._drag = None
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        outer = QVBoxLayout(self)
        outer.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        outer.setContentsMargins(PAD, PAD, PAD, PAD)
        self.edit = TextInput(annotation.text, self)
        self.edit.setCursor(Qt.CursorShape.IBeamCursor)
        self.setFocusProxy(self.edit)
        outer.addWidget(self.edit)
        self.edit.confirm.connect(self.accept)
        self.edit.cancel.connect(self.reject)
        self.edit.textChanged.connect(self.fit)
        self.setStyleSheet(f"QFrame#annotationFrame {{ border: 2px solid {owner.theme.accent_edge}; "
                           "border-radius: 4px; background: rgba(25, 30, 39, 36); }")
        self.apply_style(annotation.style)

    def apply_style(self, style):
        self.style = style
        font = annotation_font(style)
        font.setPointSizeF(max(1, style.size / self.canvas.mapping.dpr * 72 / self.edit.logicalDpiY()))
        self.edit.setFont(font)
        palette = self.edit.palette()
        color = QColor(style.color)
        color.setAlpha(style.opacity)
        palette.setColor(QPalette.ColorRole.Text, color)
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#909aa9"))
        self.edit.setPalette(palette)
        self.fit()

    def fit(self):
        lines = (self.edit.toPlainText() + self.edit.preedit).split("\n")
        metrics = QFontMetricsF(self.edit.font(), self.edit)
        width = max(124, round(max(metrics.horizontalAdvance(line) for line in lines)+2*PAD+22))
        height = max(37, round(metrics.lineSpacing()*len(lines)+2*PAD+4))
        bounds = self._bounds
        width, height = min(width, bounds.width()), min(height, bounds.height())
        left = min(max(bounds.left(), round(self._origin.x())), bounds.right()-width+1)
        top = min(max(bounds.top(), round(self._origin.y())), bounds.bottom()-height+1)
        geometry = QRect(left, top, width, height)
        if geometry != self.geometry():
            self.setGeometry(geometry)
            if self.edit.hasFocus():
                QGuiApplication.inputMethod().update(Qt.InputMethodQuery.ImCursorRectangle)

    def pixel_origin(self):
        origin = self.edit.viewport().mapTo(self.canvas, self.edit.viewport().rect().topLeft())
        return self.canvas.pixel_point(QPointF(origin))

    def focus_input(self):
        self.show()
        self.raise_()
        window = self.window()
        if not window.isActiveWindow():
            window.activateWindow()
        self.edit.setFocus(Qt.FocusReason.MouseFocusReason)
        QGuiApplication.inputMethod().update(Qt.InputMethodQuery.ImQueryAll)

    def accept(self):
        if self.edit.preedit:
            QGuiApplication.inputMethod().commit()
        self.finished.emit(True)

    def reject(self):
        if self.edit.preedit:
            QGuiApplication.inputMethod().reset()
        self.finished.emit(False)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition() - QPointF(self.pos())
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self._origin = event.globalPosition() - self._drag
            self.fit()
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag = None
        self.focus_input()
        event.accept()
