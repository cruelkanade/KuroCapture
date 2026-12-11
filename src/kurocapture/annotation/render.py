"""Compose annotations in order into a detached, opaque native-pixel image."""

from math import ceil, hypot

import cv2
import numpy as np

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF

from ..i18n import tr
from ..geometry import PixelRect
from .document import Annotation, annotation_font, is_privacy_brush, shape_rect


class RenderError(RuntimeError):
    """The layered screenshot cannot safely be produced."""


def _color(obj: Annotation, opaque=False) -> QColor:
    color = QColor(obj.style.color)
    if not color.isValid():
        raise RenderError(tr("标注颜色无效"))
    color.setAlpha(255 if opaque else obj.style.opacity)
    return color


def _arrow_path(tail: QPointF, tip: QPointF, width: float) -> QPainterPath:
    path = QPainterPath()
    delta = tip - tail
    length = hypot(delta.x(), delta.y())
    if not length:
        return path
    direction = delta / length
    normal = QPointF(-direction.y(), direction.x())
    head_length = min(max(7, width * 3.4), length * .58)
    head_half = min(max(3, width * 1.25), head_length * .70)
    shaft_half = min(width * .53, head_half * .63)
    tail_half = shaft_half * .30
    neck = tip - direction * head_length
    path.moveTo(tail + normal * tail_half)
    for point in (neck + normal * shaft_half, neck + normal * head_half, tip,
                  neck - normal * head_half, neck - normal * shaft_half, tail - normal * tail_half):
        path.lineTo(point)
    path.closeSubpath()
    return path


def paint_vector(painter: QPainter, item: Annotation):
    kind, style = item.kind, item.style
    a, b = QPointF(*item.points[0]), QPointF(*item.points[-1])
    rect = shape_rect(item)
    color = _color(item)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, kind != "solid")
    if kind == "arrow":
        painter.fillPath(_arrow_path(a, b, style.width), color)
        return
    painter.setPen(QPen(color, style.width, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(color if style.fill else Qt.BrushStyle.NoBrush)
    if kind == "rect":
        painter.drawRect(rect)
    elif kind == "ellipse":
        painter.drawEllipse(rect)
    elif kind == "line":
        painter.drawLine(a, b)
    elif kind == "pen":
        if len(item.points) == 1:
            painter.drawPoint(a)
        else:
            painter.drawPolyline(QPolygonF([QPointF(*p) for p in item.points]))
    elif kind == "highlight":
        painter.fillRect(rect, color)
    elif kind in ("text", "number"):
        font = annotation_font(style)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        if kind == "text":
            for i, line in enumerate(item.text.split("\n")):
                painter.drawText(a + QPointF(0, metrics.ascent() + i * metrics.lineSpacing()), line)
        else:
            diameter = max(style.size * 1.45, metrics.horizontalAdvance(item.text) + 10)
            circle = QRectF(a.x() - diameter / 2, a.y() - diameter / 2, diameter, diameter)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(circle)
            painter.setPen(QColor("white") if color.lightness() < 150 else QColor("#101619"))
            painter.drawText(circle, Qt.AlignmentFlag.AlignCenter, item.text)
    else:
        raise RenderError(tr("不支持的标注类型 {v0}", v0=kind))


def _privacy_path(item: Annotation, region: PixelRect) -> QPainterPath:
    path = QPainterPath()
    if not is_privacy_brush(item):
        path.addRect(shape_rect(item).translated(-region.left, -region.top))
        return path
    points = [QPointF(x-region.left, y-region.top) for x, y in item.points]
    radius = item.style.diameter / 2
    if all(point == points[0] for point in points):
        path.addEllipse(points[0], radius, radius)
        return path
    path.moveTo(points[0])
    for point in points[1:]:
        path.lineTo(point)
    stroker = QPainterPathStroker()
    stroker.setWidth(item.style.diameter)
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return stroker.createStroke(path)


def privacy_patch(image: QImage, item: Annotation, region: PixelRect):
    """Use a bounded patch of the already combined image, never the original frame."""
    path = _privacy_path(item, region)
    if path.isEmpty():
        return None
    target = path.boundingRect().toAlignedRect().intersected(image.rect())
    if target.isEmpty():
        return None
    if item.kind == "mosaic" and is_privacy_brush(item):
        block = max(2, item.style.block)
        x, y = target.left() // block * block, target.top() // block * block
        right = ceil((target.right()+1) / block) * block
        bottom = ceil((target.bottom()+1) / block) * block
        target = QRect(x, y, right-x, bottom-y).intersected(image.rect())
    patch = image.copy(target).convertToFormat(QImage.Format.Format_RGB32)
    if patch.isNull():
        raise RenderError(tr("无法建立遮挡像素缓冲区"))
    if item.kind == "mosaic":
        block = max(2, item.style.block)
        h, w = patch.height(), patch.width()
        pixels = np.frombuffer(patch.constBits(), dtype=np.uint8).reshape(h, patch.bytesPerLine())
        pixels = pixels[:, :4*w].reshape(h, w, 4)
        padded = cv2.copyMakeBorder(pixels, 0, (-h) % block, 0, (-w) % block, cv2.BORDER_REPLICATE)
        grid = cv2.resize(padded, (padded.shape[1]//block, padded.shape[0]//block),
                          interpolation=cv2.INTER_AREA)
        expanded = cv2.resize(grid, (padded.shape[1], padded.shape[0]), interpolation=cv2.INTER_NEAREST)
        mosaic = QImage(expanded.data, expanded.shape[1], expanded.shape[0],
                        expanded.strides[0], QImage.Format.Format_RGB32)
    painter = QPainter(patch)
    if not painter.isActive():
        raise RenderError(tr("无法绘制遮挡"))
    with painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.translate(-target.x(), -target.y())
        painter.setClipPath(path)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        if item.kind == "mosaic":
            painter.drawImage(target.topLeft(), mosaic)
        else:
            painter.fillRect(target, _color(item, opaque=True))
    return patch, target


def render(base: QImage, region: PixelRect, items: tuple[Annotation, ...]) -> QImage:
    if base.isNull() or (base.width(), base.height()) != (region.width, region.height):
        raise RenderError(tr("原始图像与选区不匹配"))
    fmt = QImage.Format.Format_RGB32
    result = base.copy() if base.format() == fmt else base.convertToFormat(fmt)
    if result.isNull():
        raise RenderError(tr("无法分配合成图像"))
    for item in items:
        if item.kind in ("mosaic", "solid"):
            redaction = privacy_patch(result, item, region)
            if redaction is not None:
                patch, where = redaction
                painter = QPainter(result)
                if not painter.isActive():
                    raise RenderError(tr("无法合成遮挡"))
                with painter:
                    painter.drawImage(where.topLeft(), patch)
            continue
        painter = QPainter(result)
        if not painter.isActive():
            raise RenderError(tr("无法绘制标注"))
        with painter:
            painter.translate(-region.left, -region.top)
            paint_vector(painter, item)
    result.setDevicePixelRatio(1)
    return result
