import pytest

from kurocapture.capture.selection import Selection, handles
from kurocapture.geometry import PixelRect


@pytest.mark.parametrize(("part", "expected"), [
    ("nw", (24, 23, 80, 70)), ("n", (20, 23, 80, 70)), ("ne", (20, 23, 84, 70)),
    ("e", (20, 20, 84, 70)), ("se", (20, 20, 84, 73)), ("s", (20, 20, 80, 73)),
    ("sw", (24, 20, 80, 73)), ("w", (24, 20, 80, 70)),
])
def test_handles_hit_and_resize(part, expected):
    s = Selection(PixelRect(-10, -10, 100, 100), PixelRect(20, 20, 80, 70))
    assert s.hit(handles(s.rect)[part], 4) == part
    s.adjust(s.rect, part, 4, 3)
    assert s.rect == PixelRect(*expected)


def test_reverse_drag_move_at_bounds_and_minimum():
    s = Selection(PixelRect(-20, -10, 100, 80))
    s.create((40, 50), (100, -500))
    assert s.rect == PixelRect(40, -10, 100, 50)
    s.adjust(s.rect, "move", -500, 500)
    assert s.rect == PixelRect(-20, 20, 40, 80)
    s.adjust(s.rect, "nw", 500, 500)
    assert s.rect == PixelRect(38, 78, 40, 80)
    s.create((0, 0), (1, 1))
    assert s.rect is None
