"""Reuse the editor and output actions for a fixed, scrollable capture."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget

from ..i18n import tr
from ..capture.grab import FrozenFrame
from ..geometry import DisplayMapping, LogicalRect
from .editor import EditorOverlay
from .theme import style_widget


class ResultWindow(QWidget):
    def __init__(self, snapshot, outputs, preferences, *, tool_styles=None):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("resultWindow")
        suffix = tr(" · 不完整长图") if snapshot.partial else ""
        self.setWindowTitle(tr("截图编辑") + suffix)
        screen = QApplication.screenAt(self._origin(snapshot)) or QApplication.primaryScreen()
        available = screen.availableGeometry()
        dpr = screen.devicePixelRatio()
        bounds = snapshot.image_rect
        # A fitting viewport can scroll without resizing or resampling the actual image.
        logical_w, logical_h = round(bounds.width/dpr), round(bounds.height/dpr)
        if min(logical_w, logical_h) == 0:
            dpr = 1
            logical_w, logical_h = bounds.width, bounds.height
        self.resize(min(available.width(), max(700, logical_w + 24)),
                    min(available.height(), max(260, logical_h + 102)))
        self.move(max(available.left(), min(self._origin(snapshot).x(), available.right()-self.width()+1)),
                  max(available.top(), min(self._origin(snapshot).y(), available.bottom()-self.height()+1)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        scroll = QScrollArea(self)
        scroll.setObjectName("resultViewport")
        scroll.setWidgetResizable(False)
        layout.addWidget(scroll, 1)
        frame = FrozenFrame(bounds, snapshot.pixels, snapshot.region.topology)
        mapping = DisplayMapping(LogicalRect(0, 0, logical_w, logical_h), bounds, dpr)
        editor = self.editor = EditorOverlay(frame, mapping, (), outputs, preferences,
                                             docked=True, parent=scroll, tool_styles=tool_styles)
        editor.snapshot = snapshot
        editor.document = snapshot.document.clone()
        editor._lock_region = True
        editor.selection.pick(bounds)
        editor.setFixedSize(logical_w, logical_h)
        editor.toolbar_width = self.width() - 16
        scroll.setWidget(editor)
        toolbar = editor.toolbar
        toolbar.setParent(self, Qt.WindowType.Widget)
        layout.addWidget(toolbar, 0, Qt.AlignmentFlag.AlignRight)
        editor.set_tool("object")
        style_widget(self)

    def resizeEvent(self, event):
        editor = getattr(self, "editor", None)
        if editor is not None:
            editor.toolbar_width = max(1, event.size().width()-16)
            if editor._toolbar is not None:
                editor.toolbar.place()
        super().resizeEvent(event)

    @staticmethod
    def _origin(snapshot):
        from PySide6.QtCore import QPointF

        rect = snapshot.region.rect
        return QPointF(*snapshot.region.display.logical_origin(rect.left, rect.top)).toPoint()

    def closeEvent(self, event):
        self.editor.cancelled.emit()
        super().closeEvent(event)
