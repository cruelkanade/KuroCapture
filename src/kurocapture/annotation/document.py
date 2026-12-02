"""Undoable immutable annotation objects in root pixel coordinates."""

from dataclasses import dataclass, replace
from math import hypot

from PySide6.QtCore import QRectF
from PySide6.QtGui import QFont, QFontMetricsF

from ..capture.selection import Point

DRAW_TOOLS = ("rect", "ellipse", "line", "arrow", "pen", "highlight", "mosaic",
              "solid", "text", "number")


@dataclass(frozen=True)
class Style:
    color: str = "#ff535d"
    width: int = 4
    opacity: int = 255
    fill: bool = False
    font: str = "Sans Serif"
    size: int = 24
    block: int = 10
    mode: str = "rectangle"
    diameter: int = 46
    bold: bool = False
    italic: bool = False
    underline: bool = False


@dataclass(frozen=True)
class Annotation:
    kind: str
    points: tuple[Point, ...]
    style: Style
    text: str = ""

    def moved(self, dx: int, dy: int) -> "Annotation":
        return replace(self, points=tuple((x + dx, y + dy) for x, y in self.points))


def annotation_font(style: Style) -> QFont:
    font = QFont(style.font)
    font.setPixelSize(style.size)
    font.setBold(style.bold)
    font.setItalic(style.italic)
    font.setUnderline(style.underline)
    return font


def shape_rect(obj: Annotation) -> QRectF:
    x, y = obj.points[0]
    ex, ey = obj.points[-1]
    return QRectF(min(x, ex), min(y, ey), abs(ex - x), abs(ey - y))


def annotation_bounds(obj: Annotation) -> QRectF:
    if obj.kind == "text":
        metrics = QFontMetricsF(annotation_font(obj.style))
        lines = obj.text.split("\n")
        return QRectF(*obj.points[0], max(map(metrics.horizontalAdvance, lines)),
                      len(lines) * metrics.lineSpacing())
    if obj.kind == "number":
        x, y = obj.points[0]
        diameter = max(obj.style.size * 1.45, len(obj.text) * obj.style.size * 0.7 + 12)
        return QRectF(x - diameter / 2, y - diameter / 2, diameter, diameter)
    if obj.kind == "pen" or is_privacy_brush(obj):
        x, y = zip(*obj.points)
        radius = obj.style.diameter / 2 if is_privacy_brush(obj) else 0
        return QRectF(min(x)-radius, min(y)-radius, max(x)-min(x)+2*radius, max(y)-min(y)+2*radius)
    return shape_rect(obj)


def _segment_distance(point: Point, a: Point, b: Point) -> float:
    x, y = point
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length_sq = dx * dx + dy * dy
    t = min(1., max(0., ((x - ax)*dx + (y - ay)*dy) / length_sq)) if length_sq else 0
    return hypot(x - ax - t*dx, y - ay - t*dy)


def is_privacy_brush(obj: Annotation) -> bool:
    return obj.kind in ("mosaic", "solid") and obj.style.mode == "brush"


def hit_object(obj: Annotation, point: Point, tolerance=6) -> bool:
    x, y = point
    ax, ay = obj.points[0]
    if obj.kind in ("line", "arrow", "pen") or is_privacy_brush(obj):
        segments = list(zip(obj.points, obj.points[1:])) or [(obj.points[0], obj.points[0])]
        width = obj.style.diameter if is_privacy_brush(obj) else obj.style.width
        return any(_segment_distance(point, a, b) <= tolerance + width / 2 for a, b in segments)
    if obj.kind == "number":
        return hypot(x - ax, y - ay) <= obj.style.size
    if obj.kind == "text":
        metrics = QFontMetricsF(annotation_font(obj.style))
        lines = obj.text.split("\n")
        return (ax - tolerance <= x <= ax + max(map(metrics.horizontalAdvance, lines)) + tolerance
                and ay - tolerance <= y <= ay + len(lines)*metrics.lineSpacing() + tolerance)
    rect = shape_rect(obj).adjusted(-tolerance, -tolerance, tolerance, tolerance)
    return rect.contains(x, y)


class AnnotationDocument:
    """Commit one snapshot per user operation, sharing unchanged immutable objects."""

    def __init__(self):
        self.items: tuple[Annotation, ...] = ()
        self._undo: list[tuple[Annotation, ...]] = []
        self._redo: list[tuple[Annotation, ...]] = []
        self.revision = 0

    def clone(self):
        copy = AnnotationDocument()
        copy.items = self.items
        copy._undo = self._undo.copy()
        copy._redo = self._redo.copy()
        copy.revision = self.revision
        return copy

    def estimated_bytes(self):
        # History tuples share immutable objects and point tuples.
        versions = (self.items, *self._undo, *self._redo)
        objects = {id(item): item for version in versions for item in version}
        return (sum(64 + 8 * len(version) for version in versions)
                + sum(512 + 128 * len(item.points) + 4 * len(item.text) for item in objects.values()))

    def _commit(self, items):
        if self.items == items:
            return
        self._undo.append(self.items)
        if len(self._undo) > 100:
            del self._undo[0]
        self.items = items
        self._redo.clear()
        self.revision += 1

    def add(self, item: Annotation):
        self._commit((*self.items, item))

    def replace(self, index: int, item: Annotation):
        self._commit((*self.items[:index], item, *self.items[index+1:]))

    def delete(self, index: int):
        self._commit((*self.items[:index], *self.items[index+1:]))

    def clear(self):
        self._commit(())

    def undo(self):
        if self._undo:
            self._redo.append(self.items)
            self.items = self._undo.pop()
            self.revision += 1

    def redo(self):
        if self._redo:
            self._undo.append(self.items)
            self.items = self._redo.pop()
            self.revision += 1

    def hit(self, point: Point) -> int | None:
        return next((i for i in reversed(range(len(self.items))) if hit_object(self.items[i], point)), None)

    def next_number(self) -> str:
        return str(max((int(obj.text) for obj in self.items if obj.kind == "number"), default=0) + 1)
