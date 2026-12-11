"""Synthetic, non-private regressions for bounded vertical layout reflow."""
import cv2
import numpy as np
import pytest
from kurocapture.capture.stitch import VerticalStitcher, ScrollState, ScrollLimits, _align_sparse_tail
from kurocapture.capture.scroll_job import ScrollJob

BG = (23, 18, 14)


def list_page(rows=30, width=1200, seed=10, repeated=False):
    rng = np.random.default_rng(seed)
    tiles = []
    for i in range(rows):
        tile = np.full((112, width, 3), BG, dtype=np.uint8)
        text = ''.join(rng.choice(list('ABCDEFGHJKLMNPQRSTUVWXYZ0123456789'), size=28))
        cv2.putText(tile, text, (27, 30), cv2.FONT_HERSHEY_SIMPLEX, .82,
                    (226, 218, 210), 2, cv2.LINE_AA)
        cv2.putText(tile, 'Language  |  License  |  updated recently', (27, 67),
                    cv2.FONT_HERSHEY_SIMPLEX, .69, (150, 148, 143), 1, cv2.LINE_AA)
        cv2.putText(tile, text[12:], (27, 96), cv2.FONT_HERSHEY_SIMPLEX, .55,
                    (190, 182, 170), 1, cv2.LINE_AA)
        tile[-1] = (52, 48, 44)
        tiles.append(tile)
    if repeated:
        tiles = [tiles[0]] * rows
    return np.concatenate(tiles)


def layout_reflow(page, cuts=(448, 784), extra=2):
    pieces = []
    previous = 0
    for cut in cuts:
        pieces.extend((page[previous:cut], np.full((extra, page.shape[1], 3), BG, np.uint8)))
        previous = cut
    pieces.append(page[previous:])
    return np.concatenate(pieces)


def test_reflow_replaces_verified_tail_and_keeps_reference_consistent():
    page = list_page()
    changed = layout_reflow(page)
    h, shift = 1232, 81
    builder = VerticalStitcher(page[:h])
    update = builder.feed(changed[shift:shift+h])
    assert (update.state, update.match.shift, update.height) == (ScrollState.APPENDED, shift, h+shift)
    assert update.replaced > 0 and len(update.added) == update.replaced + shift
    np.testing.assert_array_equal(builder.finish(), changed[:h+shift])
    assert builder.feed(changed[shift:shift+h]).state is ScrollState.WAITING
    update = builder.feed(changed[160:160+h])
    assert (update.state, update.match.shift, update.replaced) == (ScrollState.APPENDED, 79, 0)
    np.testing.assert_array_equal(builder.finish(), changed[:h+160])
    assert builder.feed(changed[101:101+h]).state is ScrollState.REVERSE
    np.testing.assert_array_equal(builder.finish(), changed[:h+160])


def test_reflow_preview_matches_final_sampling():
    page = list_page()
    changed = layout_reflow(page)
    h, shift = 1232, 81
    # 1200px -> stride 8, not a divisor of the actual seam or shift.
    job = ScrollJob(initial=page[:h], cadence=0)
    frames = iter((changed[shift:shift+h], changed[160:160+h], changed[160:160+h]))
    calls = 0
    def grab():
        nonlocal calls
        calls += 1
        if calls == 2:
            job.request('finish')
        return next(frames)
    result = job.run(grab)
    assert not result.partial
    np.testing.assert_array_equal(result.pixels, changed[:h+160])
    stride = -(-page.shape[1]//162)
    np.testing.assert_array_equal(job.latest().pixels, result.pixels[::stride, ::stride][-360:])


def test_reflow_budget_does_not_replace_tail_when_over_limit():
    page = list_page()
    changed = layout_reflow(page)
    h = 1232
    builder = VerticalStitcher(page[:h], limits=ScrollLimits(max_height=h+50))
    update = builder.feed(changed[81:81+h])
    assert update.state is ScrollState.LIMIT and update.replaced == 0
    np.testing.assert_array_equal(builder.finish(partial=True), page[:h])


@pytest.mark.parametrize('case', ['unrelated', 'nonoverlap', 'repeated', 'flat', 'large_reflow'])
def test_elastic_alignment_does_not_guess(case):
    page = list_page(repeated=case=='repeated')
    h = 1232
    a = page[:h]
    if case == 'unrelated':
        b = list_page(seed=90)[81:81+h]
    elif case == 'nonoverlap':
        b = layout_reflow(page)[1600:1600+h]
    elif case == 'repeated':
        b = layout_reflow(page)[81:81+h]
    elif case == 'flat':
        a = np.full_like(a, BG)
        b = a.copy(); b[200:400] = (70, 60, 50)
    else:
        b = layout_reflow(page, extra=12)[81:81+h]
    assert _align_sparse_tail(a,b) is None


@pytest.mark.parametrize('shift', [1, 2, 15, 320])
def test_reflow_small_and_medium_scroll(shift):
    page = list_page()
    changed = layout_reflow(page)
    h = 1232
    builder = VerticalStitcher(page[:h])
    update = builder.feed(changed[shift:shift+h])
    assert (update.state, update.match.shift) == (ScrollState.APPENDED, shift)
    np.testing.assert_array_equal(builder.finish(), changed[:h+shift])


def test_stationary_reflow_does_not_append_or_replace():
    page = list_page()
    changed = layout_reflow(page)
    h = 1232
    builder = VerticalStitcher(page[:h])
    for _ in range(3):
        update = builder.feed(changed[:h])
        assert (update.state, update.match.shift, update.added, update.replaced) == (
            ScrollState.WAITING, 0, None, 0)
    np.testing.assert_array_equal(builder.finish(), page[:h])


def test_reflow_shrink_and_hover():
    page = list_page()
    initial = layout_reflow(page)
    current = page.copy()
    for lo, hi in [(448, 560), (784, 896)]:
        region = current[lo:hi]
        region[np.all(region == BG, axis=2)] = (42, 35, 29)
    h, shift = 1232, 81
    builder = VerticalStitcher(initial[:h])
    update = builder.feed(current[shift:shift+h])
    assert (update.state, update.match.shift) == (ScrollState.APPENDED, shift)
    assert update.replaced > 0
    np.testing.assert_array_equal(builder.finish(), current[:h+shift])


def test_reflow_long_bounded_preview_with_fixed_bars():
    page = list_page(rows=48)
    # Reflow occurs inside the trailing viewport only after several appends.
    changed = layout_reflow(page, cuts=(2240, 2576))
    h = 1232
    header = np.full((19, page.shape[1], 3), (51, 46, 39), np.uint8)
    footer = np.full((23, page.shape[1], 3), (80, 68, 51), np.uint8)
    def capture(source, top):
        return np.concatenate((header, source[top:top+h], footer))
    plan = [(page, top) for top in (550, 1100, 1700)]
    plan += [(changed, 1781), (changed, 1910), (changed, 1910)]
    job = ScrollJob(initial=capture(page, 0), header=len(header), footer=len(footer), cadence=0)
    frames = iter(plan)
    count = 0
    def grab():
        nonlocal count
        count += 1
        if count == len(plan)-1:
            job.request('finish')
        source, top = next(frames)
        return capture(source, top)
    result = job.run(grab)
    assert not result.partial
    np.testing.assert_array_equal(result.pixels, np.concatenate((header, changed[:1910+h], footer)))
    stride = -(-page.shape[1]//162)
    expected = result.pixels[:-len(footer):stride, ::stride][-360:]
    assert len(expected) == 360
    np.testing.assert_array_equal(job.latest().pixels, expected)
