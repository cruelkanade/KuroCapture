"""Selection geometry in half-open X11 root pixel coordinates."""

from dataclasses import dataclass

from ..geometry import PixelRect

Point = tuple[int, int]
HANDLES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")


def handles(rect: PixelRect) -> dict[str, Point]:
    l, t, r, b = rect.left, rect.top, rect.right, rect.bottom
    x, y = (l + r) // 2, (t + b) // 2
    return dict(zip(HANDLES, ((l, t), (x, t), (r, t), (r, y),
                              (r, b), (x, b), (l, b), (l, y))))


def intersection(a: PixelRect, b: PixelRect) -> PixelRect | None:
    l, t = max(a.left, b.left), max(a.top, b.top)
    r, bottom = min(a.right, b.right), min(a.bottom, b.bottom)
    return PixelRect(l, t, r, bottom) if l < r and t < bottom else None


def contains_point(rect: PixelRect, point: Point) -> bool:
    x, y = point
    return rect.left <= x < rect.right and rect.top <= y < rect.bottom


def _clamp(value: int, low: int, high: int) -> int:
    return min(max(value, low), high)


@dataclass
class Selection:
    bounds: PixelRect
    rect: PixelRect | None = None
    minimum: int = 2

    def anchor(self, point: Point) -> Point:
        x, y = point
        return _clamp(x, self.bounds.left, self.bounds.right), _clamp(y, self.bounds.top, self.bounds.bottom)

    def create(self, anchor: Point, point: Point) -> None:
        x, y = self.anchor(anchor)
        end_x, end_y = self.anchor(point)
        l, r = sorted((x, end_x))
        t, b = sorted((y, end_y))
        self.rect = PixelRect(l, t, r, b) if r - l >= self.minimum and b - t >= self.minimum else None

    def pick(self, rect: PixelRect) -> None:
        self.rect = intersection(self.bounds, rect)

    def hit(self, point: Point, radius: int) -> str:
        if self.rect is None:
            return "new"
        x, y = point
        nearest = min(((max(abs(px - x), abs(py - y)), name)
                       for name, (px, py) in handles(self.rect).items()))
        if nearest[0] <= radius:
            return nearest[1]
        return "move" if contains_point(self.rect, point) else "new"

    def adjust(self, start: PixelRect, part: str, dx: int, dy: int) -> None:
        bounds = self.bounds
        l, t, r, b = start.left, start.top, start.right, start.bottom
        if part == "move":
            dx = _clamp(dx, bounds.left - l, bounds.right - r)
            dy = _clamp(dy, bounds.top - t, bounds.bottom - b)
            self.rect = PixelRect(l + dx, t + dy, r + dx, b + dy)
            return
        if "w" in part:
            l = _clamp(l + dx, bounds.left, r - min(self.minimum, start.width))
        if "e" in part:
            r = _clamp(r + dx, l + min(self.minimum, start.width), bounds.right)
        if "n" in part:
            t = _clamp(t + dy, bounds.top, b - min(self.minimum, start.height))
        if "s" in part:
            b = _clamp(b + dy, t + min(self.minimum, start.height), bounds.bottom)
        self.rect = PixelRect(l, t, r, b)
