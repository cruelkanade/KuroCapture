"""Half-open rectangles and Qt logical to X11 root pixel mappings."""

from dataclasses import dataclass
from itertools import combinations
from math import ceil, floor, isfinite, isclose
from numbers import Real

from .i18n import tr


class GeometryError(ValueError):
    """The rectangle or monitor layout cannot be mapped reliably."""


@dataclass(frozen=True)
class PixelRect:
    left: int
    top: int
    right: int
    bottom: int

    def __post_init__(self) -> None:
        if any(type(edge) is not int for edge in (self.left, self.top, self.right, self.bottom)):
            raise GeometryError(tr("像素边界必须是整数"))
        if self.left >= self.right or self.top >= self.bottom:
            raise GeometryError(tr("矩形必须具有正宽度和高度"))

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def contains(self, other: "PixelRect") -> bool:
        return (self.left <= other.left <= other.right <= self.right
                and self.top <= other.top <= other.bottom <= self.bottom)

    def image_slices(self, frame: "PixelRect") -> tuple[slice, slice]:
        """Return NumPy row and column slices within a positioned frame."""
        if not frame.contains(self):
            raise GeometryError(tr("裁剪区域超出原图"))
        return (slice(self.top - frame.top, self.bottom - frame.top),
                slice(self.left - frame.left, self.right - frame.left))


@dataclass(frozen=True)
class LogicalRect:
    left: float
    top: float
    right: float
    bottom: float

    def __post_init__(self) -> None:
        if not all(isinstance(edge, Real) and not isinstance(edge, bool) and isfinite(edge)
                   for edge in (self.left, self.top, self.right, self.bottom)):
            raise GeometryError(tr("逻辑边界必须是有限数值"))
        if self.left >= self.right or self.top >= self.bottom:
            raise GeometryError(tr("矩形必须具有正宽度和高度"))

    def translated(self, x: float, y: float) -> "LogicalRect":
        """Move a window-local or monitor-local rectangle to global coordinates."""
        return LogicalRect(self.left + x, self.top + y, self.right + x, self.bottom + y)


def _intersects(a: LogicalRect | PixelRect, b: LogicalRect | PixelRect) -> bool:
    return max(a.left, b.left) < min(a.right, b.right) and max(a.top, b.top) < min(a.bottom, b.bottom)


def _logical_intersection(a: LogicalRect, b: LogicalRect) -> LogicalRect:
    return LogicalRect(max(a.left, b.left), max(a.top, b.top),
                       min(a.right, b.right), min(a.bottom, b.bottom))


@dataclass(frozen=True)
class DisplayMapping:
    logical: LogicalRect
    physical: PixelRect
    dpr: float

    def __post_init__(self) -> None:
        if not isfinite(self.dpr) or self.dpr <= 0:
            raise GeometryError(tr("显示器缩放比例无效"))
        # QScreen reports integer logical extents rounded to the nearest unit.
        if (abs(self.physical.width / self.dpr - (self.logical.right - self.logical.left)) > 0.500000001
                or abs(self.physical.height / self.dpr - (self.logical.bottom - self.logical.top)) > 0.500000001):
            raise GeometryError(tr("Qt 逻辑尺寸与 X11 物理尺寸不匹配"))

    def logical_origin(self, x: int, y: int) -> tuple[float, float]:
        """Return the Qt global logical position of a root pixel edge."""
        return (self.logical.left + (x - self.physical.left) / self.dpr,
                self.logical.top + (y - self.physical.top) / self.dpr)

    def _physical_piece(self, region: LogicalRect) -> PixelRect:
        def edge(value, logical_start, logical_end, physical_start, physical_end, round_edge):
            if value == logical_end:
                return physical_end
            offset = (value - logical_start) * self.dpr
            nearest = round(offset)
            if abs(offset - nearest) <= 1e-9:
                offset = nearest
            return min(physical_end, physical_start + round_edge(offset))

        l, p = self.logical, self.physical
        return PixelRect(
            edge(region.left, l.left, l.right, p.left, p.right, floor),
            edge(region.top, l.top, l.bottom, p.top, p.bottom, floor),
            edge(region.right, l.left, l.right, p.left, p.right, ceil),
            edge(region.bottom, l.top, l.bottom, p.top, p.bottom, ceil),
        )


@dataclass(frozen=True)
class DisplayLayout:
    displays: tuple[DisplayMapping, ...]

    def __post_init__(self) -> None:
        if not self.displays:
            raise GeometryError(tr("没有可映射的显示器"))
        if any(_intersects(a.logical, b.logical) or _intersects(a.physical, b.physical)
               for a, b in combinations(self.displays, 2)):
            raise GeometryError(tr("显示器逻辑或物理区域重叠，无法可靠映射"))

    def to_root_pixels(self, region: LogicalRect) -> PixelRect:
        """Map a fully covered logical selection to one rectangular root region."""
        pieces = [(screen, _logical_intersection(region, screen.logical))
                  for screen in self.displays if _intersects(region, screen.logical)]
        if not pieces:
            raise GeometryError(tr("选区不在任何显示器内"))
        # Split at logical edges so even very narrow gaps are detected.
        x_edges = sorted({region.left, region.right, *(p.left for _, p in pieces),
                          *(p.right for _, p in pieces)})
        for left, right in zip(x_edges, x_edges[1:]):
            spans = sorted((p.top, p.bottom) for _, p in pieces if p.left <= left and right <= p.right)
            y = region.top
            for top, bottom in spans:
                if top != y:
                    break
                y = bottom
            if y != region.bottom:
                raise GeometryError(tr("选区越界或经过显示器间隙"))
        if not all(isclose(screen.dpr, pieces[0][0].dpr, rel_tol=0, abs_tol=1e-9)
                   for screen, _ in pieces):
            raise GeometryError(tr("暂不支持跨不同缩放比例显示器的选区"))
        mapped = [screen._physical_piece(piece) for screen, piece in pieces]
        result = PixelRect(min(p.left for p in mapped), min(p.top for p in mapped),
                           max(p.right for p in mapped), max(p.bottom for p in mapped))
        if sum(p.width * p.height for p in mapped) != result.width * result.height:
            raise GeometryError(tr("跨屏选区的物理像素无法组成连续矩形"))
        return result

    def covers_root_selection(self, rect: PixelRect) -> bool:
        """Check that a root rectangle contains no gaps or mixed-DPI seams."""
        scales = set()
        area = 0
        for display in self.displays:
            other = display.physical
            width = min(rect.right, other.right) - max(rect.left, other.left)
            height = min(rect.bottom, other.bottom) - max(rect.top, other.top)
            if width > 0 and height > 0:
                area += width * height
                scales.add(display.dpr)
        return len(scales) == 1 and area == rect.width * rect.height

    def selection_extent(self, display: DisplayMapping) -> PixelRect:
        neighbors = [item.physical for item in self.displays if item.dpr == display.dpr]
        return PixelRect(min(rect.left for rect in neighbors), min(rect.top for rect in neighbors),
                         max(rect.right for rect in neighbors), max(rect.bottom for rect in neighbors))
