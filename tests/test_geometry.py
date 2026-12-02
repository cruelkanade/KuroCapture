import pytest

from kurocapture.geometry import DisplayLayout, DisplayMapping, GeometryError, LogicalRect, PixelRect


def test_window_local_coordinates_and_negative_monitor_offset():
    display = DisplayMapping(LogicalRect(-1600, -180, 0, 720), PixelRect(-1600, -180, 0, 720), 1)
    window_region = LogicalRect(2, 4, 102, 54)
    assert DisplayLayout((display,)).to_root_pixels(window_region.translated(-1520, -120)) == (
        PixelRect(-1518, -116, -1418, -66)
    )


def test_fractional_scale_rounds_edges_and_snaps_outer_boundary():
    display = DisplayMapping(LogicalRect(-50, 20, 751, 620), PixelRect(-50, 20, 951, 770), 1.25)
    layout = DisplayLayout((display,))
    assert layout.to_root_pixels(LogicalRect(-48.8, 20.8, -39.8, 28.1)) == PixelRect(-49, 21, -37, 31)
    assert layout.to_root_pixels(display.logical) == display.physical
    assert layout.to_root_pixels(LogicalRect(750, 619, 751, 620)) == PixelRect(950, 768, 951, 770)


def test_fractional_scale_does_not_add_pixel_for_float_noise():
    display = DisplayMapping(LogicalRect(7, 7, 107, 107), PixelRect(210, 210, 335, 335), 1.25)
    assert DisplayLayout((display,)).to_root_pixels(LogicalRect(7.8, 7.8, 10.2, 10.2)) == (
        PixelRect(211, 211, 214, 214)
    )


def test_adjacent_monitors_map_across_seam_without_overlap():
    a = DisplayMapping(LogicalRect(-800, 0, 0, 600), PixelRect(-1000, 0, 0, 750), 1.25)
    b = DisplayMapping(LogicalRect(0, 0, 800, 600), PixelRect(0, 0, 1000, 750), 1.25)
    assert DisplayLayout((a, b)).to_root_pixels(LogicalRect(-80, 16, 120, 32)) == (
        PixelRect(-100, 20, 150, 40)
    )


def test_vertical_monitor_layout_and_band_gap():
    a = DisplayMapping(LogicalRect(-40, -100, 80, 0), PixelRect(-40, -100, 80, 0), 1)
    b = DisplayMapping(LogicalRect(0, 0, 130, 100), PixelRect(0, 0, 130, 100), 1)
    layout = DisplayLayout((a, b))
    assert layout.to_root_pixels(LogicalRect(0, -10, 50, 15)) == PixelRect(0, -10, 50, 15)
    with pytest.raises(GeometryError, match="间隙"):
        layout.to_root_pixels(LogicalRect(-1, -10, 50, 15))


def test_rejects_mixed_dpr_and_physically_discontinuous_cross_screen_selections():
    a = DisplayMapping(LogicalRect(0, 0, 100, 100), PixelRect(0, 0, 100, 100), 1)
    mixed = DisplayMapping(LogicalRect(100, 0, 180, 80), PixelRect(100, 0, 200, 100), 1.25)
    displaced = DisplayMapping(LogicalRect(100, 0, 200, 100), PixelRect(102, 0, 202, 100), 1)
    target = LogicalRect(98, 3, 104, 8)
    for screen, message in [(mixed, "缩放比例"), (displaced, "连续矩形")]:
        layout = DisplayLayout((a, screen))
        assert layout.to_root_pixels(a.logical) == a.physical
        with pytest.raises(GeometryError, match=message):
            layout.to_root_pixels(target)


@pytest.mark.parametrize("edges", [(0, 0, 0, 1), (2, 2, 1, 3), (0, 0, 1, float("inf"))])
def test_invalid_rectangles(edges):
    with pytest.raises(GeometryError):
        LogicalRect(*edges)
    with pytest.raises(GeometryError):
        PixelRect(*edges)


def test_rejects_unproven_screen_layout_and_outside_selection():
    native = PixelRect(0, 0, 100, 100)
    logical = LogicalRect(0, 0, 100, 100)
    for scale in (0, float("nan"), 1.25):
        with pytest.raises(GeometryError):
            DisplayMapping(logical, native, scale)
    screen = DisplayMapping(logical, native, 1)
    with pytest.raises(GeometryError, match="重叠"):
        DisplayLayout((screen, screen))
    with pytest.raises(GeometryError, match="越界"):
        DisplayLayout((screen,)).to_root_pixels(LogicalRect(-1, 0, 2, 2))
    with pytest.raises(GeometryError, match="原图"):
        PixelRect(-1, 0, 2, 2).image_slices(native)
