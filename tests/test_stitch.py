from concurrent.futures import ThreadPoolExecutor
from threading import Event

import numpy as np
import pytest

from kurocapture.capture import stitch
from kurocapture.capture.scroll_job import ScrollJob
from kurocapture.capture.stitch import ScrollLimits, ScrollState, VerticalStitcher, estimate_shift


def page(rows=1400, columns=150):
    return np.random.default_rng(16).integers(0, 256, (rows, columns, 3), dtype=np.uint8)


@pytest.mark.parametrize("shift", [1, 21, 86, 154, -31, -155])
def test_integer_shift_and_overlap(shift):
    full = page()
    assert estimate_shift(full[240:440], full[240+shift:440+shift]).shift == shift


def test_static_low_texture_repeated_tiles_and_dynamic_content():
    full = page()
    assert estimate_shift(full[:200], full[:200]).shift == 0
    uniform = np.zeros_like(full[:200])
    assert estimate_shift(uniform, uniform+30).shift is None
    nearly_static = uniform.copy()
    nearly_static[:3, :9] = 255
    assert estimate_shift(uniform, nearly_static).shift == 0
    assert estimate_shift(uniform, nearly_static, check_identical=True).shift is None
    tile = np.tile(full[:30], (18, 1, 1))
    repeated = estimate_shift(tile[:200], tile[11:211])
    assert repeated.shift is None and "不唯一" in repeated.reason
    animated_tile = tile[11:211].copy()
    animated_tile[:, :7] ^= 128
    repeated = estimate_shift(tile[:200], animated_tile)
    assert repeated.thresholds is stitch._RELAXED
    assert repeated.shift is None and "不唯一" in repeated.reason
    altered = full[47:247].copy()
    altered[70:73, :9] = 0
    assert estimate_shift(full[:200], altered).shift == 47
    altered[20:80] = 255
    assert estimate_shift(full[:200], altered).shift is None


@pytest.mark.parametrize("repeating", [False, True], ids=["unique", "ambiguous"])
def test_strict_match_is_terminal(monkeypatch, repeating):
    source = page()
    if repeating:
        source = np.tile(source[:30], (18, 1, 1))
    match_at_level = stitch._match_at_level
    levels = []

    def observe(*args):
        levels.append(args[-1])
        return match_at_level(*args)

    monkeypatch.setattr(stitch, "_match_at_level", observe)
    match = estimate_shift(source[:200], source[46:246])
    assert levels == [stitch._STRICT]
    if repeating:
        assert match.shift is None and "不唯一" in match.reason
    else:
        assert match.shift == 46


def test_recovery_does_not_replace_anchor_and_reverse_never_duplicates():
    source = page()
    plan = ((55, ScrollState.APPENDED), (110, ScrollState.APPENDED), (580, ScrollState.GAP),
            (600, ScrollState.GAP), (85, ScrollState.RECOVERED), (35, ScrollState.REVERSE),
            (162, ScrollState.APPENDED), (290, ScrollState.APPENDED))
    stitcher = VerticalStitcher(source[:200])
    for top, expected in plan:
        result = stitcher.feed(source[top:top+200])
        assert result.state == expected
        if expected == ScrollState.GAP:
            with pytest.raises(ValueError, match="连续性"):
                stitcher.finish()
            np.testing.assert_array_equal(stitcher.finish(partial=True), source[:310])
    result = stitcher.finish()
    assert result.flags.c_contiguous and not result.flags.writeable
    np.testing.assert_array_equal(result, source[:490])


def test_relaxed_match_rejects_repeated_section_after_skipped_rows(monkeypatch):
    source = page(columns=360)
    stitcher = VerticalStitcher(source[:200])
    jumped = source[450:650].copy()
    jumped[:60] = source[140:200]
    jumped[:60, :16] ^= 128
    confirm_templates = stitch._has_confirmed_templates
    candidates = []

    def observe(*args):
        candidates.append(args[-1])
        return confirm_templates(*args)

    monkeypatch.setattr(stitch, "_has_confirmed_templates", observe)
    rejected = stitcher.feed(jumped)
    assert candidates == [140]
    assert (rejected.state, rejected.match.shift, rejected.height) == (ScrollState.GAP, None, 200)
    assert rejected.added is None
    np.testing.assert_array_equal(stitcher.finish(partial=True), source[:200])

    recovered = stitcher.feed(source[40:240])
    assert (recovered.state, recovered.match.shift, recovered.height) == (ScrollState.RECOVERED, 40, 240)
    np.testing.assert_array_equal(stitcher.finish(), source[:240])


@pytest.mark.parametrize("patch", [np.s_[:75, 120:160], np.s_[20:30, 90:270]],
                         ids=["narrow-changing-area", "changing-rows"])
def test_local_motion_does_not_duplicate_or_skip_rows(patch):
    source = page(columns=360)
    stitcher = VerticalStitcher(source[:200])
    assert stitcher.feed(source[30:230]).state == ScrollState.APPENDED

    animated = source[80:280].copy()
    animated[patch] ^= 128
    update = stitcher.feed(animated)
    assert (update.state, update.match.shift, update.height) == (ScrollState.APPENDED, 50, 280)
    assert update.match.thresholds is stitch._RELAXED
    np.testing.assert_array_equal(update.added, source[230:280])

    reverse = stitcher.feed(source[60:260])
    assert (reverse.state, reverse.height) == (ScrollState.REVERSE, 280)
    assert reverse.added is None
    advance = stitcher.feed(source[110:310])
    assert (advance.state, advance.height) == (ScrollState.APPENDED, 310)
    np.testing.assert_array_equal(advance.added, source[280:310])
    np.testing.assert_array_equal(stitcher.finish(), source[:310])


@pytest.mark.parametrize(("shift", "another_patch"), [(40, False), (40, True), (0, True)],
                         ids=["strict-history", "relaxed-history", "relaxed-zero-history"])
def test_accumulated_local_changes_are_rejected_against_confirmed_history(shift, another_patch):
    source = page(columns=360)
    stitcher = VerticalStitcher(source[:200])
    first = source[40:240].copy()
    first[60:140, 80:114] ^= 128
    assert stitcher.feed(first).state == ScrollState.APPENDED

    top = 40 + shift
    second = source[top:top+200].copy()
    rows = slice(100-top, 180-top)
    second[rows, 80:114] ^= 128
    if another_patch:
        second[rows, 180:214] ^= 128
    match = estimate_shift(first, second)
    assert match.shift == shift
    assert match.thresholds is (stitch._RELAXED if another_patch else stitch._STRICT)
    rejected = stitcher.feed(second)
    assert (rejected.state, rejected.height) == (ScrollState.GAP, 240)
    assert rejected.added is None and "已确认长图" in rejected.match.reason
    np.testing.assert_array_equal(stitcher.finish(partial=True), source[:240])

    recovered = stitcher.feed(source[80:280])
    assert (recovered.state, recovered.height) == (ScrollState.RECOVERED, 280)
    np.testing.assert_array_equal(recovered.added, source[240:280])
    np.testing.assert_array_equal(stitcher.finish(), source[:280])


def test_fixed_bars_and_budget_preserve_exact_result():
    full = page()
    header, footer = full[-30:-10], full[-10:]
    make = lambda top: np.concatenate((header, full[top:top+200], footer))
    stitcher = VerticalStitcher(make(0), header=20, footer=10,
                                limits=ScrollLimits(max_pixels=150*285))
    update = stitcher.feed(make(51))
    assert update.height == 281 and not np.shares_memory(update.added, full)
    assert stitcher.feed(make(82)).state == ScrollState.LIMIT
    with pytest.raises(ValueError):
        stitcher.finish()
    np.testing.assert_array_equal(stitcher.finish(partial=True), np.concatenate((header, full[:251], footer)))
    with pytest.raises(ValueError, match="预算"):
        VerticalStitcher(make(0), limits=ScrollLimits(max_bytes=1000))


def test_job_samples_a_fresh_last_frame_and_cancel_wakes_pause():
    source = page()
    job = ScrollJob(cadence=30)
    entered = Event()
    first = Event()
    calls = []

    def frame():
        calls.append(len(calls))
        if len(calls) == 1:
            return source[:200]
        if len(calls) == 2:
            entered.set()
            assert first.wait(2)
            return source[:200]
        return source[87:287]

    with ThreadPoolExecutor() as worker:
        future = worker.submit(job.run, frame)
        assert entered.wait(1)
        job.request("finish")
        first.set()
        result = future.result(2)
        assert len(calls) == 3 and not result.partial
        np.testing.assert_array_equal(result.pixels, source[:287])
        assert job.latest().height == 287 and job.latest().pixels.shape[0] <= 360
    paused = ScrollJob()
    paused.request("pause")
    with ThreadPoolExecutor() as worker:
        future = worker.submit(paused.run, lambda: source[:200])
        paused.request("cancel")
        assert future.result(1) is None


def test_frozen_selection_stays_the_anchor_when_compositor_returns_stale_overlay():
    source = page()
    selection = source[:200].copy()
    stale = np.zeros_like(selection)
    shifted = source[56:256]
    frames = iter((stale, stale, selection, shifted, shifted))
    job = ScrollJob(initial=selection, cadence=0)
    states = []

    def grab():
        states.append(job.latest().state)
        if len(states) == 4:
            job.request("finish")
        return next(frames)

    result = job.run(grab)

    assert states == [ScrollState.WAITING, ScrollState.GAP, ScrollState.GAP,
                      ScrollState.RECOVERED, ScrollState.APPENDED]
    assert not result.partial
    np.testing.assert_array_equal(result.pixels, source[:256])
