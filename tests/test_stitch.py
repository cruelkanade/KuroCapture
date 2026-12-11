from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

import numpy as np
import pytest

from dark_scroll_fixture import dark_list
from kurocapture.capture import stitch
from kurocapture.capture.scroll_job import ScrollJob
from kurocapture.capture.stitch import ScrollLimits, ScrollState, VerticalStitcher, estimate_shift


def page(rows=1400, columns=150):
    return np.random.default_rng(16).integers(0, 256, (rows, columns, 3), dtype=np.uint8)


def confirm_gap(builder, frame):
    height = builder.height
    for attempt in range(3):
        already_gapped = builder.gap
        update = builder.feed(frame)
        assert (update.match.shift, update.added, update.height) == (None, None, height)
        if update.state is ScrollState.GAP:
            assert already_gapped or attempt > 0
            return update
        assert update.state is ScrollState.CHECKING
    pytest.fail("Persistent uncertainty did not reach GAP")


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
    assert repeated.ranked
    assert repeated.shift is None and "不唯一" in repeated.reason
    altered = full[47:247].copy()
    altered[70:73, :9] = 0
    assert estimate_shift(full[:200], altered).shift == 47
    altered[20:80] = 255
    assert estimate_shift(full[:200], altered).shift is None


@pytest.mark.parametrize("repeating", [False, True], ids=["unique", "ambiguous"])
def test_strict_unique_match_bypasses_ranking(monkeypatch, repeating):
    source = page()
    if repeating:
        source = np.tile(source[:30], (18, 1, 1))
    match_at_level = stitch._match_at_level
    ranked_match = stitch._ranked_match
    levels = []

    def observe(*args):
        levels.append(args[-1])
        return match_at_level(*args)

    monkeypatch.setattr(stitch, "_match_at_level", observe)

    def observe_ranking(*args):
        levels.append("ranked")
        return ranked_match(*args)

    monkeypatch.setattr(stitch, "_ranked_match", observe_ranking)
    match = estimate_shift(source[:200], source[46:246])
    if repeating:
        assert levels == [stitch._STRICT, "ranked"]
        assert match.shift is None and "不唯一" in match.reason
    else:
        assert levels == [stitch._STRICT]
        assert match.shift == 46


def test_ranked_fallback_accepts_the_clear_leader_when_strict_reports_a_tie(monkeypatch):
    source = page()
    monkeypatch.setattr(stitch, "_match_at_level", lambda *args: stitch.Match(None, 1, "tie"))
    match = estimate_shift(source[:200], source[37:237])
    assert (match.shift, match.ranked) == (37, True)


def test_ranked_match_selects_a_clear_leader_among_two_credible_offsets(monkeypatch):
    previous = np.broadcast_to(np.arange(200, dtype=np.uint8)[:, None, None], (200, 150, 3))
    current = np.zeros_like(previous)
    scores = np.zeros(161, dtype=np.float32)
    scores[[78, 74]] = 1.

    def evidence(a, *_):
        return (1., 1., 1.) if a[0, 0, 0] == 2 else (.96, .94, .94)

    monkeypatch.setattr(stitch, "_evidence", evidence)
    candidates = []
    gradients = (previous[:, :, 0], current[:, :, 0])
    match = stitch._ranked_match(previous, current, gradients, [(80, scores)], 160, False, None, candidates.append)
    assert match.shift == 2
    assert {candidate["shift"] for candidate in candidates if (candidate["score"] or 0) >= stitch._MIN_SCORE} == {2, 6}


def test_ranked_candidate_needs_history_to_support_the_frame_match():
    source = page()
    a, b = source[:200], source[37:237]
    compatible = estimate_shift(a, b, history=lambda shift, strict: .90 if not strict else False)
    inconsistent = estimate_shift(a, b, history=lambda shift, strict: .15 if not strict else False)
    assert compatible.shift == 37 and compatible.ranked
    assert inconsistent.shift is None


def test_two_uncertain_frames_keep_the_anchor_and_the_third_can_bridge_it():
    source = page()
    builder = VerticalStitcher(source[:200])
    for frame in (source[550:750], source[600:800]):
        update = builder.feed(frame)
        assert (update.state, update.height, update.added) == (ScrollState.CHECKING, 200, None)
        with pytest.raises(ValueError, match="连续性"):
            builder.finish()
    actual = builder.feed(source[54:254])
    assert (actual.state, actual.match.shift) == (ScrollState.APPENDED, 54)
    np.testing.assert_array_equal(builder.finish(), source[:254])


def test_recovery_does_not_replace_anchor_and_reverse_never_duplicates():
    source = page()
    plan = ((55, ScrollState.APPENDED), (110, ScrollState.APPENDED), (580, ScrollState.GAP),
            (600, ScrollState.GAP), (85, ScrollState.RECOVERED), (35, ScrollState.REVERSE),
            (162, ScrollState.APPENDED), (290, ScrollState.APPENDED))
    stitcher = VerticalStitcher(source[:200])
    for top, expected in plan:
        frame = source[top:top+200]
        result = confirm_gap(stitcher, frame) if expected is ScrollState.GAP else stitcher.feed(frame)
        assert result.state == expected
        if expected == ScrollState.GAP:
            with pytest.raises(ValueError, match="连续性"):
                stitcher.finish()
            np.testing.assert_array_equal(stitcher.finish(partial=True), source[:310])
    result = stitcher.finish()
    assert result.flags.c_contiguous and not result.flags.writeable
    np.testing.assert_array_equal(result, source[:490])


def test_relaxed_match_rejects_repeated_section_after_skipped_rows():
    source = page(columns=360)
    candidates = []
    stitcher = VerticalStitcher(source[:200], diagnostics=candidates.append)
    jumped = source[450:650].copy()
    jumped[:60] = source[140:200]
    jumped[:60, :16] ^= 128
    rejected = confirm_gap(stitcher, jumped)
    assert any(item["shift"] == 140 for item in candidates)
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
    assert update.match.ranked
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
def test_local_history_changes_preserve_confirmed_pixels(shift, another_patch):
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
    assert match.ranked is another_patch
    result = stitcher.feed(second)
    assert (result.state, result.match.shift) == (ScrollState.APPENDED if shift else ScrollState.WAITING, shift)
    assert result.height == 240+shift
    np.testing.assert_array_equal(stitcher.finish(), source[:240+shift])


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


@pytest.mark.parametrize("width,dense", [(760, True), (1120, False), (1920, False)])
def test_dark_list_distinguishes_repeated_text_and_recovers_after_a_jump(width, dense):
    source = dark_list(width=width, dense=dense)
    builder = VerticalStitcher(source[:420])
    advanced = builder.feed(source[47:467])
    assert (advanced.state, advanced.match.shift) == (ScrollState.APPENDED, 47)
    assert advanced.match.foreground and not advanced.match.ranked
    skipped = confirm_gap(builder, source[577:997])
    assert (skipped.state, skipped.added, skipped.height) == (ScrollState.GAP, None, 467)
    np.testing.assert_array_equal(builder.finish(partial=True), source[:467])
    recovered = builder.feed(source[35:455])
    assert (recovered.state, recovered.match.shift) == (ScrollState.RECOVERED, -12)
    assert builder.feed(source[119:539]).state is ScrollState.APPENDED
    np.testing.assert_array_equal(builder.finish(), source[:539])


def test_dark_list_with_fixed_header_and_local_motion_preserves_accepted_rows():
    source = dark_list()
    header = np.full((28, source.shape[1], 3), (44, 35, 29), dtype=np.uint8)
    builder = VerticalStitcher(np.concatenate((header, source[:420])), header=len(header))
    current = source[47:467].copy()
    current[70:119, 72:116] = (66, 112, 171)
    update = builder.feed(np.concatenate((header, current)))
    assert (update.state, update.match.shift) == (ScrollState.APPENDED, 47)
    assert update.match.ranked
    np.testing.assert_array_equal(builder.finish(), np.concatenate((header, source[:467])))


def test_stationary_dark_list_waits_through_separate_changes_then_scrolls():
    source = dark_list(width=540)
    initial = source[:300]
    active = initial.copy()
    active[17:34, 50:82] = (66, 112, 171)
    active[112:133, 121:123] = (200, 190, 183)
    active[198:216, 54:72] = (30, 150, 200)
    builder = VerticalStitcher(initial)
    for frame in (active, initial, active, active):
        update = builder.feed(frame)
        assert (update.state, update.match.shift, update.added) == (ScrollState.WAITING, 0, None)
        assert update.height == len(initial)
    update = builder.feed(source[47:347])
    assert (update.state, update.match.shift) == (ScrollState.APPENDED, 47)
    np.testing.assert_array_equal(builder.finish(), source[:347])


def test_nearly_identical_background_does_not_hide_a_gap():
    source = dark_list(width=1920)
    source[:, 180:] = (29, 22, 16)
    source[::84] = (29, 22, 16)
    initial = source[:420]
    farther = source[504:924]
    assert stitch._agreement(initial, farther)[0] > .99
    builder = VerticalStitcher(initial)
    update = confirm_gap(builder, farther)
    assert (update.state, update.match.shift, update.added) == (ScrollState.GAP, None, None)
    assert builder.feed(farther).state is ScrollState.GAP
    np.testing.assert_array_equal(builder.finish(partial=True), initial)


@pytest.mark.parametrize("start_highlighted", [False, True])
def test_full_row_hover_does_not_change_the_reference(start_highlighted):
    pages = {row: dark_list(width=940, hovered=row)[:420] for row in (None, 0, 1, 3)}
    initial = pages[1 if start_highlighted else None]
    builder = VerticalStitcher(initial)
    for row in (0, 3, None, 1, 0, None):
        update = builder.feed(pages[row])
        assert (update.state, update.match.shift, update.added) == (ScrollState.WAITING, 0, None)
    np.testing.assert_array_equal(builder.finish(), initial)


def test_hover_while_scrolling_preserves_small_shifts_and_committed_rows():
    height, width = 420, 940
    initial = dark_list(width=width, hovered=1)[:height]
    builder = VerticalStitcher(initial)
    expected = [initial]
    previous_top = 0
    for top, row in ((1, 0), (3, 0), (49, 1), (102, 2), (157, 3), (159, None)):
        current = dark_list(width=width, hovered=row)[top:top+height]
        update = builder.feed(current)
        shift = top - previous_top
        assert (update.state, update.match.shift, update.height) == (ScrollState.APPENDED, shift, height+top)
        expected.append(current[-shift:])
        previous_top = top
    np.testing.assert_array_equal(builder.finish(), np.concatenate(expected))


def test_hover_job_waits_then_pauses_and_resumes_with_the_same_anchor():
    initial = dark_list(width=760)[:420]
    hovering = dark_list(width=760, hovered=0)
    resumed = dark_list(width=760, hovered=2)[47:467]
    frames = iter((hovering[:420], hovering[1:421]))
    calls = []
    appended, continued = Event(), Event()

    class ObservedJob(ScrollJob):
        def _publish(self, state, width, height, detail="", added=None):
            super()._publish(state, width, height, detail, added)
            if state is ScrollState.APPENDED and height == 421:
                self.request("pause")
                appended.set()
            elif state is ScrollState.APPENDED and height == 467:
                continued.set()

    job = ObservedJob(initial=initial, cadence=.01)

    def grab():
        calls.append(job.latest().state)
        return next(frames, resumed)

    with ThreadPoolExecutor() as worker:
        future = worker.submit(job.run, grab)
        try:
            assert appended.wait(2)
            deadline = monotonic() + 2
            while job.latest().state is not ScrollState.PAUSED and monotonic() < deadline:
                Event().wait(.01)
            assert job.latest().state is ScrollState.PAUSED and calls == [ScrollState.WAITING]*2
            job.request("run")
            assert continued.wait(2)
            job.request("finish")
            result = future.result(2)
            assert not result.partial
            np.testing.assert_array_equal(result.pixels, np.concatenate((initial, hovering[420:421], resumed[-46:])))
        finally:
            job.request("cancel")


@pytest.mark.parametrize("repeated,shift", [(True, 47), (False, 504)])
def test_hover_does_not_hide_ambiguous_offsets_or_a_gap(repeated, shift):
    initial = dark_list(width=940, repeated=repeated, hovered=2)[:420]
    current = dark_list(width=940, repeated=repeated, hovered=shift//84+1)[shift:shift+420]
    builder = VerticalStitcher(initial)
    update = confirm_gap(builder, current)
    assert (update.state, update.match.shift, update.added) == (ScrollState.GAP, None, None)
    np.testing.assert_array_equal(builder.finish(partial=True), initial)


def test_hover_compensation_cannot_explain_away_non_hovered_headings():
    initial = dark_list(width=760, rows=20, hovered=6)[494:914]
    builder = VerticalStitcher(initial)
    for row in (14, 15):
        current = dark_list(width=760, rows=20, hovered=row)[1039:1459]
        assert confirm_gap(builder, current).state is ScrollState.GAP
    np.testing.assert_array_equal(builder.finish(partial=True), initial)


def test_wide_solid_bands_without_text_cannot_supply_a_hover_match():
    initial = np.full((300, 540, 3), (29, 22, 16), dtype=np.uint8)
    current = initial.copy()
    current[100:172] = (67, 55, 45)
    assert estimate_shift(initial, current).shift is None


def test_dark_list_matches_a_narrow_text_column_without_separators():
    source = dark_list(width=1920)
    source[:, 180:] = (29, 22, 16)
    source[::84] = (29, 22, 16)
    stitcher = VerticalStitcher(source[:420])
    update = stitcher.feed(source[47:467])
    assert (update.state, update.match.shift) == (ScrollState.APPENDED, 47)
    np.testing.assert_array_equal(stitcher.finish(), source[:467])


def test_periodic_dark_list_remains_ambiguous():
    source = dark_list(repeated=True)
    builder = VerticalStitcher(source[:420])
    update = confirm_gap(builder, source[47:467])
    assert (update.state, update.match.shift) == (ScrollState.GAP, None)
    assert "不唯一" in update.match.reason
    np.testing.assert_array_equal(builder.finish(partial=True), source[:420])


def test_short_false_overlap_on_dark_list_cannot_hide_different_headings():
    source = dark_list(width=760, dense=True)
    builder = VerticalStitcher(source[:420])
    # A fictitious 278 px displacement aligns most of the repeated lines across the jump.
    wrong_overlap = stitch._overlap(source[:420], source[530:950], 278)
    assert stitch._agreement(*wrong_overlap)[0] > .99
    skipped = confirm_gap(builder, source[530:950])
    assert (skipped.state, skipped.match.shift) == (ScrollState.GAP, None)
    np.testing.assert_array_equal(builder.finish(partial=True), source[:420])


@pytest.mark.parametrize("width,dense,top,distance", [(760, True, 1664, 647), (1920, False, 661, 639)])
def test_no_overlap_in_a_near_periodic_list_cannot_win_on_overlap_size(width, dense, top, distance):
    source = dark_list(width=width, dense=dense)
    initial = source[top:top+420]
    builder = VerticalStitcher(initial)
    skipped = confirm_gap(builder, source[top+distance:top+distance+420])
    assert "位置不唯一" in skipped.match.reason or "重叠位置" in skipped.match.reason
    np.testing.assert_array_equal(builder.finish(partial=True), initial)


def test_dark_list_history_allows_separated_local_changes():
    source = dark_list()
    builder = VerticalStitcher(source[:420])
    first = source[43:463].copy()
    first[107:127, 55:75] = (80, 120, 180)
    assert builder.feed(first).state is ScrollState.APPENDED

    second = source[92:512].copy()
    second[58:78, 55:75] = (80, 120, 180)
    second[157:177, 135:155] = (80, 120, 180)
    assert estimate_shift(first, second).shift == 49
    assert builder.feed(second).state is ScrollState.APPENDED
    np.testing.assert_array_equal(builder.finish(), source[:512])
    assert builder.feed(source[105:525]).state is ScrollState.APPENDED
    np.testing.assert_array_equal(builder.finish(), source[:525])


def test_job_reaches_sixty_thousand_rows_and_keeps_confirmed_part_at_limit():
    source = page(rows=61_000, columns=24)
    initial = source[:800]
    job = ScrollJob(initial=initial, cadence=0)
    offsets = iter([*range(620, 59_200, 620), 59_200, 59_300])

    def frame():
        preview = job.latest()
        assert preview.pixels.shape[0] <= 360
        if preview.state is ScrollState.LIMIT:
            assert preview.height == 60_000 and "预算" in preview.detail
            job.request("partial")
            return source[59_300:60_100]
        top = next(offsets)
        return source[top:top+len(initial)]

    result = job.run(frame)
    assert result.partial
    assert result.pixels.shape == (60_000, 24, 3)
    np.testing.assert_array_equal(result.pixels, source[:60_000])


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

    assert states == [ScrollState.WAITING, ScrollState.CHECKING, ScrollState.CHECKING,
                      ScrollState.WAITING, ScrollState.APPENDED]
    assert not result.partial
    np.testing.assert_array_equal(result.pixels, source[:256])
