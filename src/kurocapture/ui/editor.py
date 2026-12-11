"""Selection overlay with non-destructive annotation editing."""

from dataclasses import replace
from time import perf_counter

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QMouseEvent, QPen
from PySide6.QtWidgets import QMessageBox

from ..i18n import tr
from ..annotation.document import (Annotation, AnnotationDocument, DRAW_TOOLS, Style,
                                   annotation_bounds, is_privacy_brush)
from ..annotation.render import RenderError, paint_vector, privacy_patch, render
from ..capture.selection import contains_point
from ..preferences import LOCAL_KEYS
from .images import image_from_bgr
from .inline_text import InlineText
from .overlay import CaptureOverlay
from .theme import HIT_RADIUS, style_widget
from .toolbar import Toolbar


class EditorOverlay(CaptureOverlay):
    editing = Signal(str)
    failed = Signal(object)
    render_measured = Signal(float)
    action = Signal(str)
    preview_changed = Signal()

    def __init__(self, frame, mapping, windows, output_tools=(), preferences=None, *,
                 docked=False, parent=None, tool_styles=None):
        super().__init__(frame, mapping, windows, preferences, borrow_pixels=docked)
        self._frame = frame
        self._forward_to = None
        self._text_canvas = None
        self.docked = docked
        if docked:
            self.setParent(parent, Qt.WindowType.Widget)
        self.document = AnnotationDocument()
        self.tool = "region"
        prefs = self.preferences
        self._default_style = Style(color=prefs.annotation_color, width=prefs.annotation_width,
                                    block=prefs.mosaic_block, diameter=prefs.brush_diameter)
        self._styles = tool_styles if tool_styles is not None else {}
        self._styles.setdefault("highlight", replace(self._default_style, color="#ffdd42", opacity=97))
        self._styles.setdefault("number", replace(self._default_style, bold=True))
        self._styles.setdefault("mosaic", replace(self._default_style, mode=prefs.mosaic_mode))
        self._styles.setdefault("solid", replace(self._default_style, color="#181818"))
        self._shortcut_actions = {
            QKeySequence(getattr(prefs, key))[0].toCombined(): key.removeprefix("key_")
            for key in LOCAL_KEYS if getattr(prefs, key)
        }
        if prefs.key_redo == "Ctrl+Y":
            self._shortcut_actions.setdefault(QKeySequence("Ctrl+Shift+Z")[0].toCombined(), "redo")
        self._lock_region = False
        self.blocked = False
        self._chosen = None
        self._draft = None
        self._origin = None
        self._dialog = None
        self._editing_index = None
        self._picking_color = False
        self._cache = None
        self._render_error = False
        self._brush_point = None
        self._toolbar = None
        self._output_tools = output_tools

    @property
    def toolbar(self):
        if self._toolbar is None:
            self._toolbar = self._make_toolbar()
        return self._toolbar

    def _make_toolbar(self):
        tools = tuple((tool, lambda _checked=False, key=tool: self.set_tool(key), True)
                      for tool in ("region", "object", *DRAW_TOOLS, "erase") if tool != "region" or not self.docked)
        output = tuple((key, lambda _checked=False, action=key: self.request_output(action), False)
                       for key in self._output_tools)
        reset = () if self.docked else (("reset", self.request_reset, False),)
        toolbar = Toolbar(self, (
            *tools, ("undo", self.undo, False), ("redo", self.redo, False),
            ("clear", self.clear, False), *reset,
            *output, ("copy", self.confirm, False), ("cancel", self.cancelled.emit, False),
        ))
        toolbar.set_style(self._default_style)
        toolbar.style_changed.connect(self._update_tool_style)
        toolbar.hide()
        return toolbar

    def sync_selection(self):
        super().sync_selection()
        if self._toolbar is not None or (self.selection.rect is not None and self._gesture is None):
            self.toolbar.place()

    def set_tool(self, tool):
        if self._dialog is not None:
            self.confirm_text()
        self._picking_color = False
        self._brush_point = None
        if tool == "region" and self._lock_region:
            self.toolbar.configure(self.tool, self._selected_kind())
            return
        if self.tool in DRAW_TOOLS:
            self._styles[self.tool] = self.toolbar.style()
        self.tool = tool
        self.setCursor(Qt.CursorShape.OpenHandCursor if tool == "object" else Qt.CursorShape.CrossCursor)
        self._chosen = None
        if tool in DRAW_TOOLS:
            self.toolbar.set_style(self._styles.get(tool, self._default_style))
        self.toolbar.configure(tool)
        self._announce_state()
        self.setFocus()
        self.update()
        self.preview_changed.emit()

    def _announce_state(self):
        self.editing.emit("edit" if self.tool != "region" or self._lock_region else "region")

    def _selected_kind(self):
        return self.document.items[self._chosen].kind if self._chosen is not None else None

    def _change(self):
        if self.document.items:
            self._lock_region = True
        if "region" in self.toolbar.buttons:
            button = self.toolbar.buttons["region"]
            button.setEnabled(not self._lock_region)
            button.setToolTip(tr("标注后锁定选区，使用重新选区可重置") if self._lock_region else tr("选区调整"))
        for mode in ("scroll", "gif"):
            if mode in self.toolbar.buttons:
                self.toolbar.buttons[mode].setEnabled(not self._lock_region)
        self._cache = None
        self._announce_state()
        self.update()
        self.preview_changed.emit()

    def _forget(self):
        self._chosen = None
        self.toolbar.configure(self.tool)
        self._change()

    def undo(self):
        if self._dialog is not None:
            self._dialog.edit.undo()
            return
        self.document.undo()
        self._forget()

    def redo(self):
        if self._dialog is not None:
            self._dialog.edit.redo()
            return
        self.document.redo()
        self._forget()

    def clear(self):
        if self._dialog is not None:
            self._dialog.reject()
        self.document.clear()
        self._forget()

    def request_reset(self):
        if not self._lock_region:
            self.reset_selection()
            return
        dialog = QMessageBox(QMessageBox.Icon.Question, tr("重新选区"), tr("重新选择将清除标注与撤销历史。继续？"),
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        style_widget(dialog)
        choice = dialog.exec()
        dialog.deleteLater()
        if choice == QMessageBox.StandardButton.Yes:
            self.reset_selection()

    def reset_selection(self):
        self.document = AnnotationDocument()
        self._lock_region = False
        if "region" in self.toolbar.buttons:
            self.toolbar.buttons["region"].setEnabled(True)
            self.toolbar.buttons["region"].setToolTip(tr("选区调整"))
        for mode in ("scroll", "gif"):
            if mode in self.toolbar.buttons:
                self.toolbar.buttons[mode].setEnabled(True)
        self._cache = None
        self.set_tool("region")
        super().reset_selection()

    def apply_style(self):
        index = self._chosen
        if index is not None:
            self.document.replace(index, replace(self.document.items[index], style=self.toolbar.style()))
            self._change()
        self.setFocus()

    def _items_with_draft(self):
        if self._editing_index is not None:
            index = self._editing_index
            return (*self.document.items[:index], *self.document.items[index+1:])
        if self._draft is None:
            return self.document.items
        if self._chosen is not None and self.tool == "object":
            return (*self.document.items[:self._chosen], self._draft, *self.document.items[self._chosen + 1:])
        return (*self.document.items, self._draft)

    def composed(self, preview=False):
        region = self.selection.rect
        if region is None:
            raise RenderError(tr("未选择输出区域"))
        items = self._items_with_draft() if preview else self.document.items
        key = (region, items)
        if self._cache is None or self._cache[0] != key:
            started = perf_counter()
            if self.docked:
                # Drop an obsolete long composite before allocating its replacement.
                self._cache = None
                base = self.base
            elif self.mapping.physical.contains(region):
                base = self.base.copy(self.local_rect(region).toRect())
            else:
                base = image_from_bgr(self._frame.crop(region, copy=False))
            self._cache = (key, render(base, region, items))
            self.render_measured.emit((perf_counter() - started)*1000)
        return self._cache[1]

    def _show_handles(self):
        if self.preview_owner is not None:
            return self.preview_owner._show_handles()
        return super()._show_handles() and not self._lock_region and self.tool == "region"

    def _paint_selection(self, painter, rect):
        if self.docked:
            painter.drawImage(QPointF(), self.base)
            self._paint_layer(painter)
        else:
            super()._paint_selection(painter, rect)

    def _paint_layer(self, painter):
        if (owner := self.preview_owner) is not None:
            source, here = owner.mapping.physical, self.mapping.physical
            painter.save()
            painter.translate(source.left-here.left, source.top-here.top)
            owner._paint_layer(painter)
            painter.restore()
            return
        selected = self.selection.rect
        if selected is None:
            return
        target = self.local_rect(selected)
        try:
            if self._draft is not None and self.docked and self.tool == "object":
                painter.drawImage(target.topLeft(), self.composed())
            elif (self._draft is not None and self.tool != "object" and
                  (is_privacy_brush(self._draft) or self.docked and self._draft.kind in ("mosaic", "solid"))):
                # The committed image stays cached while a stroke changes only its local patch.
                committed = self.composed()
                painter.drawImage(target.topLeft(), committed)
                patch = privacy_patch(committed, self._draft, selected)
                if patch is not None:
                    image, where = patch
                    painter.drawImage(target.topLeft() + QPointF(where.topLeft()), image)
            elif self._draft is not None and self.docked:
                painter.drawImage(target.topLeft(), self.composed())
                painter.save()
                painter.setClipRect(target)
                painter.translate(target.left()-selected.left, target.top()-selected.top)
                paint_vector(painter, self._draft)
                painter.restore()
            elif self.document.items or self._draft:
                painter.drawImage(target.topLeft(), self.composed(preview=True))
            self._render_error = False
        except (RuntimeError, ValueError) as error:
            painter.fillRect(target, QColor(self.theme.panel))
            if not self._render_error:
                self._render_error = True
                self.failed.emit(error)
        if self._chosen is not None:
            obj = self._draft or self.document.items[self._chosen]
            box = annotation_bounds(obj).adjusted(-5, -5, 5, 5)
            b = self.mapping.physical
            box = box.translated(-b.left, -b.top).intersected(target)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(self.accent(), self.mapping.dpr, Qt.PenStyle.DashLine))
            painter.drawRect(box)
            for corner in (box.topLeft(), box.topRight(), box.bottomLeft(), box.bottomRight()):
                self._handle(painter, corner.x(), corner.y(), 5)
        if self._brush_point is not None and self._brush_active():
            radius = self._brush_radius()
            x, y = self._brush_point
            base = self.mapping.physical
            painter.save()
            painter.setClipRect(target)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#16222c"), 3))
            painter.drawEllipse(QPointF(x-base.left, y-base.top), radius, radius)
            painter.setPen(QPen(self.accent(), 1))
            painter.drawEllipse(QPointF(x-base.left, y-base.top), radius, radius)
            painter.restore()

    def _brush_active(self):
        return self.tool in ("mosaic", "solid") and self.toolbar.area_mode.currentData() == "brush"

    def _brush_radius(self):
        return (self._draft.style.diameter if self._draft else self.toolbar.diameter.value()) / 2

    def _brush_update(self, point):
        previous = self._brush_point
        if point is not None and (not self.selection.rect or not contains_point(self.selection.rect, point)):
            point = None
        self._brush_point = point
        self.setCursor(Qt.CursorShape.BlankCursor if point is not None else Qt.CursorShape.CrossCursor)
        if point is None and previous is None:
            return
        previous, point = previous or point, point or previous
        radius = self._brush_radius() + 5
        base, d = self.mapping.physical, self.mapping.dpr
        left, top = min(previous[0], point[0])-radius-base.left, min(previous[1], point[1])-radius-base.top
        dirty = QRectF(left/d, top/d, (abs(point[0]-previous[0])+2*radius)/d,
                       (abs(point[1]-previous[1])+2*radius)/d)
        self.update(dirty.toAlignedRect())
        self.preview_changed.emit()

    def request_output(self, key):
        if self.selection.rect is None or self._origin is not None or self._gesture is not None:
            return
        if key == "save" and self._dialog is not None:
            self.confirm_text()
        if self._dialog is None:
            self.action.emit(key)

    def dispose(self):
        self.hide()
        if self._dialog is not None:
            self._dialog.reject()
        # Release native-size buffers before deferred widget destruction.
        self._cache = None
        self.base = QImage()
        self._preview_pixels = None
        self._frame = None
        self.preview_owner = self._forward_to = None
        self._draft = None
        self.deleteLater()

    def confirm(self):
        if self._origin is None and self._dialog is None and self._gesture is None:
            super().confirm()

    def begin_color_pick(self):
        if self._origin is None and self.selection.rect is not None:
            self._picking_color = True
            self.setCursor(Qt.CursorShape.CrossCursor)
            if self._dialog is not None:
                self._dialog.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def _end_color_pick(self):
        self._picking_color = False
        if self._dialog is not None:
            self._dialog.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
            self._dialog.focus_input()

    def _clamped(self, point):
        r = self.selection.rect
        return (min(r.right, max(r.left, point[0])), min(r.bottom, max(r.top, point[1])))

    def _preview_at(self, event):
        owner = self.preview_owner
        if owner is not None and owner.selection.hit(self.root_point(event.position()),
                                                     round(HIT_RADIUS*self.mapping.dpr)) != "new":
            return owner
        return None

    def _forward_pointer(self, owner, event, handler):
        x, y = self.root_point(event.position())
        area, dpr = owner.mapping.physical, owner.mapping.dpr
        local = QPointF((x-area.left)/dpr, (y-area.top)/dpr)
        translated = QMouseEvent(event.type(), local, event.globalPosition(), event.button(),
                                 event.buttons(), event.modifiers(), event.pointingDevice())
        owner._text_canvas = self
        try:
            getattr(owner, handler)(translated)
        finally:
            owner._text_canvas = None

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if (owner := self._preview_at(event)) is not None:
            self._forward_to = owner
            owner.activateWindow()
            owner.setFocus()
            self._forward_pointer(owner, event, "mousePressEvent")
            return
        if self.blocked:
            return
        if self._picking_color:
            x, y = self.pixel_point(event.position())
            area = self.mapping.physical
            if area.left <= x < area.right and area.top <= y < area.bottom:
                self.toolbar._set_color(self.base.pixelColor(x-area.left, y-area.top).name())
            self._end_color_pick()
            return
        if self._dialog is not None:
            self.confirm_text()
            return
        if self.tool == "region":
            super().mousePressEvent(event)
            return
        point = self.pixel_point(event.position())
        if self.selection.rect is None or not contains_point(self.selection.rect, point):
            return
        self.setFocus()
        hit = self.document.hit(point)
        if self.tool == "erase":
            if hit is not None:
                self.document.delete(hit)
                self._change()
            return
        if self.tool == "object":
            self._chosen = hit
            if hit is not None:
                item = self.document.items[hit]
                self.toolbar.set_style(item.style)
                self._origin = point
            self.toolbar.configure(self.tool, self._selected_kind())
            self.update()
            return
        style = self.toolbar.style()
        if self.tool == "text":
            if hit is not None and self.document.items[hit].kind == "text":
                self._text_editor(self.document.items[hit], hit)
            else:
                self._text_editor(Annotation("text", (point,), style))
        elif self.tool == "number":
            self.document.add(Annotation("number", (point,), style, self.document.next_number()))
            self._change()
        else:
            self._origin = point
            self._draft = Annotation(self.tool, (point,), style)
            if is_privacy_brush(self._draft):
                self._brush_update(point)
            else:
                self.update()
                self.preview_changed.emit()

    def _move_draft(self, point):
        point = self._clamped(point)
        if self.tool == "object":
            original = self.document.items[self._chosen]
            dx, dy = point[0] - self._origin[0], point[1] - self._origin[1]
            self._draft = original.moved(dx, dy)
        elif self._draft is not None:
            brush = is_privacy_brush(self._draft)
            if brush and point == self._draft.points[-1]:
                return
            points = (*self._draft.points, point) if self.tool == "pen" or brush else (self._origin, point)
            self._draft = replace(self._draft, points=points)
            if brush:
                self._brush_update(point)
                return
        self.update()
        self.preview_changed.emit()

    def mouseMoveEvent(self, event):
        if (owner := self._forward_to or self._preview_at(event)) is not None:
            self._forward_pointer(owner, event, "mouseMoveEvent")
            self.setCursor(owner.cursor())
            return
        if self.preview_owner is not None and self.preview_owner._brush_point is not None:
            self.preview_owner._brush_update(None)
        if self.blocked:
            self.setCursor(Qt.CursorShape.CrossCursor)
            return
        if self.tool == "region":
            super().mouseMoveEvent(event)
        elif self._origin is not None:
            self._move_draft(self.pixel_point(event.position()))
        elif self._brush_active():
            self._brush_update(self.pixel_point(event.position()))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._forward_to is not None:
            owner, self._forward_to = self._forward_to, None
            self._forward_pointer(owner, event, "mouseReleaseEvent")
            return
        if self.blocked:
            return
        if self.tool == "region":
            super().mouseReleaseEvent(event)
            if self._gesture is None and self.selection.rect is not None and self._toolbar is None:
                self.toolbar.place()
            return
        if self._origin is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self._move_draft(self.pixel_point(event.position()))
        draft = self._draft
        self._draft = None
        self._origin = None
        if draft and self.tool == "object":
            self.document.replace(self._chosen, draft)
        elif draft and (draft.kind == "pen" or is_privacy_brush(draft) or draft.points[0] != draft.points[-1]):
            self.document.add(draft)
        self._change()

    def leaveEvent(self, event):
        owner = self.preview_owner or self
        if owner._brush_point is not None and owner._origin is None:
            owner._brush_update(None)
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event):
        if (owner := self._preview_at(event)) is not None:
            self._forward_pointer(owner, event, "mouseDoubleClickEvent")
            return
        if self.blocked or self._dialog is not None:
            return
        if self.tool == "region":
            super().mouseDoubleClickEvent(event)
        elif self.tool in ("object", "text") and event.button() == Qt.MouseButton.LeftButton:
            index = self.document.hit(self.pixel_point(event.position()))
            self._origin = self._draft = None
            if index is not None and self.document.items[index].kind == "text":
                self._chosen = index
                self._text_editor(self.document.items[index], index)

    def _text_editor(self, obj, index=None):
        if self._dialog is not None:
            return
        restore_style = self.toolbar.style() if index is not None and self.tool == "text" else None
        dialog = InlineText(self, obj, self._text_canvas)
        self._dialog = dialog
        self._editing_index = index
        self._cache = None
        self.editing.emit("text")
        self.toolbar.set_style(obj.style)
        self.toolbar.configure(self.tool, "text")

        def finished(code):
            point = dialog.pixel_origin()
            self._dialog = None
            self._editing_index = None
            self._picking_color = False
            text = dialog.edit.toPlainText()
            if code and text.strip():
                updated = replace(obj, points=(point,), text=text, style=dialog.style)
                if index is None:
                    self.document.add(updated)
                else:
                    self.document.replace(index, updated)
            self._cache = None
            dialog.hide()
            if restore_style is not None:
                self.toolbar.set_style(restore_style)
            self.toolbar.configure(self.tool, self._selected_kind())
            self._change()
            self._announce_state()
            self.setFocus()
            dialog.deleteLater()

        dialog.finished.connect(finished)
        dialog.focus_input()
        self.update()
        self.preview_changed.emit()

    def confirm_text(self):
        if self._dialog is not None:
            self._dialog.accept()

    def _update_tool_style(self, style):
        if self._dialog is not None:
            self._dialog.apply_style(style)
        if self.tool in DRAW_TOOLS and self._editing_index is None:
            self._styles[self.tool] = style

    def keyPressEvent(self, event):
        if self._picking_color and event.key() == Qt.Key.Key_Escape:
            self._end_color_pick()
            return
        if self._dialog is not None:
            return
        if self.blocked:
            if event.key() == Qt.Key.Key_Escape:
                self.cancelled.emit()
            return
        key = event.key()
        if self._origin is not None and key != Qt.Key.Key_Escape:
            return
        shortcut = self._shortcut_actions.get(event.keyCombination().toCombined())
        if shortcut:
            if shortcut in ("undo", "redo"):
                (self.redo if shortcut == "redo" else self.undo)()
            elif shortcut == "copy":
                self.confirm()
            elif shortcut in self.toolbar.buttons:
                self.request_output(shortcut)
        elif key == Qt.Key.Key_Delete and self._chosen is not None:
            self.document.delete(self._chosen)
            self._forget()
        elif key == Qt.Key.Key_R and self.docked:
            return
        elif key == Qt.Key.Key_R and self._lock_region:
            self.request_reset()
        elif self._lock_region and key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up,
                                           Qt.Key.Key_Down, Qt.Key.Key_A):
            return
        else:
            super().keyPressEvent(event)
