"""Conservative vertical template matching and bounded, lossless stitching."""

from bisect import bisect_right
from dataclasses import dataclass
from enum import Enum, auto
from time import perf_counter

import cv2
import numpy as np

from ..i18n import tr


class ScrollState(Enum):
    WAITING = auto()
    CHECKING = auto()
    APPENDED = auto()
    REVERSE = auto()
    RECOVERED = auto()
    GAP = auto()
    LIMIT = auto()
    PAUSED = auto()


@dataclass(frozen=True)
class _MatchThresholds:
    template: float
    rough: float
    pixels: float
    rows: float


_STRICT = _MatchThresholds(.965, .95, .974, .96)
_HORIZONTAL = np.ones((1, 3), dtype=np.uint8)
_MIN_SCORE = .895
_SCORE_MARGIN = .024
_MISSES_BEFORE_GAP = 3
_MIN_FEATURE_PIXELS = 24


@dataclass(frozen=True)
class Match:
    shift: int | None
    confidence: float
    reason: str = ""
    ranked: bool = False
    foreground: bool = False


@dataclass(frozen=True)
class ScrollLimits:
    max_pixels: int = 64_000_000
    max_height: int = 60_000
    max_bytes: int = 512 * 1024**2


@dataclass(frozen=True, eq=False)
class StitchUpdate:
    state: ScrollState
    height: int
    match: Match
    added: np.ndarray | None = None
    replaced: int = 0  # Old tail rows replaced by added (zero for ordinary appends).


def _overlap(previous, current, offset):
    height = len(previous)
    if offset >= 0:
        return previous[offset:], current[:height-offset]
    return previous[:height+offset], current[-offset:]


def _matching_pixels(previous, current):
    return cv2.inRange(cv2.absdiff(previous, current), (0, 0, 0), (8, 8, 8))


def _agreement(previous, current):
    return _pixel_agreement(_matching_pixels(previous, current))


def _pixel_agreement(matches):
    matches = matches.view(np.bool_)
    return float(np.mean(matches)), float(np.mean(np.mean(matches, axis=1) >= .88))


def _edges(gray):
    # Horizontal contrast highlights glyphs and icons without voting for full-width separators.
    gradient = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, _HORIZONTAL)
    mask = cv2.compare(gradient, 12, cv2.CMP_GE)
    return cv2.bitwise_and(gradient, mask), mask


def _foreground_agreement(previous, current, masks):
    return _foreground_stats(_matching_pixels(previous, current), masks)


def _foreground_stats(matches, masks):
    mask = cv2.bitwise_or(*masks)
    count = cv2.countNonZero(mask)
    if count < _MIN_FEATURE_PIXELS:
        return None, 0
    matches = cv2.bitwise_and(matches, mask)
    differences = cv2.subtract(mask, matches)
    changed = np.flatnonzero(cv2.reduce(differences, 1, cv2.REDUCE_SUM, dtype=cv2.CV_32S) >= 4 * 255)
    span = int(changed[-1] - changed[0] + 1) if len(changed) else 0
    return cv2.countNonZero(matches) / count, span


def _foreground_agrees(previous, current, masks, threshold, frame_height):
    ratio, changed_span = _foreground_agreement(previous, current, masks)
    # Repeated rows can share their entire layout but disagree in each heading. Accept a
    # compact change only when the overlap is long enough to verify the surrounding content.
    return ratio is not None and ratio >= threshold and changed_span <= _allowed_span(len(previous), frame_height)


def _allowed_span(rows, frame_height):
    return min(64, rows // 4) if rows * 2 >= frame_height else 0


def _match_at_level(previous, current, templates, sample, max_shift, foreground, thresholds):
    """Use the original pixel and foreground checks as the strict fast path."""
    votes = _votes(templates, max_shift, thresholds.template)
    candidates = np.flatnonzero(votes >= 2) - max_shift
    if len(candidates) > 48:
        return Match(None, 0, tr("重复纹理，位移不唯一"))
    verified = []
    for offset in candidates:
        shift = int(offset)
        a, b = _overlap(previous, current, shift)
        if sample > 1 and _agreement(a[:, ::sample], b[:, ::sample])[0] < thresholds.rough:
            continue
        ratio, rows = _agreement(a, b)
        if ratio < thresholds.pixels or rows < thresholds.rows:
            continue
        if foreground is not None and not _foreground_agrees(
                a, b, _overlap(*foreground, shift), thresholds.pixels, len(previous)):
            continue
        verified.append(Match(shift, ratio, foreground=foreground is not None))
    if len(verified) > 1:
        return Match(None, max(match.confidence for match in verified), tr("重复纹理或平滑区域，位移不唯一"))
    return verified[0] if verified else None


def _votes(templates, max_shift, threshold):
    votes = np.zeros(2 * max_shift + 1, dtype=np.int16)
    for y, scores in templates:
        offsets = max_shift + y - np.flatnonzero(scores >= threshold)
        offsets = offsets[(offsets >= 0) & (offsets < len(votes))]
        votes[offsets] += 1
    return votes


def _gradient(gray):
    # Horizontal contrast survives broad background changes and ignores full-width rules.
    return np.clip(cv2.Sobel(gray, cv2.CV_16S, 1, 0, ksize=1), -20, 20)


def _evidence(previous, current, old_gradient, new_gradient):
    """Measure raw pixels and aligned signed edges, globally and across textured tiles."""
    pixels = cv2.countNonZero(_matching_pixels(previous, current)) / previous.shape[0] / previous.shape[1]
    energy = np.abs(old_gradient) + np.abs(new_gradient)
    error = cv2.absdiff(old_gradient, new_gradient)
    y = np.arange(0, len(energy), max(8, len(energy)//8))
    x = np.arange(0, energy.shape[1], 96)
    totals = np.add.reduceat(np.add.reduceat(energy, x, axis=1), y, axis=0)
    losses = np.add.reduceat(np.add.reduceat(error, x, axis=1), y, axis=0)
    textured = totals >= 12 * _MIN_FEATURE_PIXELS
    if np.count_nonzero(np.any(textured, axis=1)) < 2:
        return pixels, 0., 0.
    edge = 1. - float(error.sum()) / float(energy.sum())
    tile_losses = np.sort(losses[textured] / totals[textured])
    # Give different headings weight even when repeated body text fills most of the overlap.
    worst = tile_losses[-max(1, len(tile_losses)*15//100):]
    local = 1. - float(.75 * worst.mean() + .25 * np.quantile(tile_losses, .80))
    return pixels, edge, local


def _quality(pixels, edge, local, sparse):
    # A sparse page's broad background provides little independent evidence. Small but
    # distributed differences in text edges matter more there than on a dense photograph.
    if sparse:
        edge_loss = 1. - edge
        return .04 * pixels + .73 * edge + .23 * local - (.9 * edge_loss + 20 * edge_loss**2)
    return .24 * pixels + .53 * edge + .23 * local


def _ranked_match(previous, current, gradients, templates, max_shift, sparse, history, diagnostics):
    votes = _votes(templates, max_shift, .86)
    seeds = sorted(np.flatnonzero(votes), key=lambda index: -votes[index])[:24]
    offsets = {int(index) - max_shift for index in seeds} | {0}
    candidates = []
    for shift in sorted(offsets):
        a, b = _overlap(previous, current, shift)
        metrics = _evidence(a, b, *_overlap(*gradients, shift))
        correlations = [float(scores[y-shift]) for y, scores in templates if 0 <= y-shift < len(scores)]
        template_support = (.7 * float(np.median(correlations)) + .3 * float(np.mean(correlations))
                            if correlations else .97)
        quality = _quality(*metrics, sparse)
        penalty = (.55 if sparse else .13) * (1. - template_support)
        candidates.append((quality, shift, metrics, penalty, template_support))
    candidates.sort(reverse=True)
    qualified = []
    for quality, shift, metrics, penalty, template_support in candidates:
        # Even perfect history could not bring these candidates to the acceptance score.
        if .72 * quality + .28 < _MIN_SCORE - _SCORE_MARGIN:
            if diagnostics is None:
                break
            diagnostics({"shift": shift, "pixels": metrics[0], "edges": metrics[1], "local": metrics[2],
                         "upper_bound": .72 * quality + .28, "score": None})
            continue
        consistency = quality if history is None else history(shift, False)
        appearance = (quality if consistency is None else .72 * quality + .28 * consistency) - penalty
        missing_overlap = abs(shift) / len(previous)
        score = appearance - .07 * missing_overlap - .34 * max(0., missing_overlap - .35)
        structure = .80 * metrics[1] + .20 * template_support
        qualified.append((score, shift, consistency is not None, appearance, structure))
        if diagnostics is not None:
            diagnostics({"shift": shift, "pixels": metrics[0], "edges": metrics[1], "local": metrics[2],
                         "votes": int(votes[max_shift+shift]), "template": template_support, "history": consistency,
                         "score": None if consistency is None else score})
    qualified.sort(reverse=True)
    if not qualified or qualified[0][0] < _MIN_SCORE:
        return Match(None, qualified[0][0] if qualified else 0., tr("未找到可信的重叠位置"), ranked=True)
    score, shift, has_history, appearance, structure = qualified[0]
    # A larger overlap is useful, but cannot distinguish structurally similar repetitions.
    if any(score-other < _SCORE_MARGIN or (abs(appearance-raw) < .055 and abs(structure-shape) < .006)
           for other, _, _, raw, shape in qualified[1:]):
        return Match(None, score, tr("候选位移置信度接近，位置不唯一"), ranked=True)
    if not has_history:
        return Match(None, score, tr("与已确认长图不一致，请回滚"), ranked=True)
    return Match(shift, score, ranked=True, foreground=True)


def estimate_shift(previous, current, *, check_identical=False, history=None, diagnostics=None):
    """Return a credible integer displacement, with optional numeric candidate diagnostics."""
    if (not isinstance(previous, np.ndarray) or not isinstance(current, np.ndarray)
            or previous.ndim != 3 or previous.shape != current.shape or previous.shape[2] != 3
            or previous.dtype != np.uint8 or current.dtype != np.uint8):
        raise ValueError(tr("长截图需要相同尺寸的 BGR uint8 帧"))
    height, width = previous.shape[:2]
    if height < 48 or width < 24:
        return Match(None, 0, tr("可用于匹配的区域太小"))
    if not check_identical and np.array_equal(previous, current):
        return Match(0, 1)

    sample = max(1, width // 144)
    gray = tuple(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) for image in (previous, current))
    old_edges, old_mask = _edges(gray[0])
    foreground = None
    if cv2.countNonZero(old_mask) < .20 * old_mask.size:
        new_edges, new_mask = _edges(gray[1])
        foreground = old_mask, new_mask
        search_size = (-(-width // sample), height)
        old_gray, new_gray = (cv2.resize(edges, search_size, interpolation=cv2.INTER_AREA)
                              for edges in (old_edges, new_edges))
    else:
        old_gray, new_gray = (np.ascontiguousarray(image[:, ::sample]) for image in gray)
    template_h = max(8, min(48, height // 12))
    max_shift = height - max(32, height // 5)
    templates = []
    for y in np.linspace(0, height-template_h, 17, dtype=int):
        template = old_gray[y:y+template_h]
        if foreground is None:
            vertical = np.abs(np.diff(template.astype(np.int16), axis=0))
            if np.count_nonzero(vertical >= 9) < .025 * vertical.size:
                continue
        elif np.count_nonzero(template >= 9) < _MIN_FEATURE_PIXELS:
            continue
        scores = cv2.matchTemplate(new_gray, template, cv2.TM_CCOEFF_NORMED).ravel()
        templates.append((y, scores))

    match = _match_at_level(previous, current, templates, sample, max_shift, foreground, _STRICT)
    if match is not None and match.shift is not None:
        if (match.shift == 0 and not check_identical) or history is None or history(match.shift, True):
            if diagnostics is not None:
                diagnostics({"strict": True, "shift": match.shift, "pixels": match.confidence})
            return match
    # Near-identical textureless frames do not establish nonzero displacement or close a gap.
    if not check_identical and not templates and _agreement(previous, current)[0] >= .99:
        return Match(0, .99)
    gradients = tuple(_gradient(image) for image in gray)
    return _ranked_match(previous, current, gradients, templates, max_shift, foreground is not None, history, diagnostics)



@dataclass(frozen=True)
class _TailAlignment:
    shift: int
    seam: int
    confidence: float


def _align_sparse_tail(previous, current):
    """Find a seam in the committed viewport, allowing small, local layout changes.

    This is a fallback for sparse text/icon pages, not an unrestricted image warp.
    Require distinctive, distributed strip matches, bounded displacement variation,
    and a verified seam. Never infer continuity from a solid background alone.
    The returned seam is in previous; current[seam-shift:] replaces its old tail.
    """
    height, width = previous.shape[:2]
    if height < 192:
        return None
    gray = [cv2.cvtColor(a, cv2.COLOR_BGR2GRAY) for a in (previous, current)]
    if any(cv2.countNonZero(_edges(g)[1]) >= .20 * g.size for g in gray):
        return None
    gradients = [_gradient(g) for g in gray]
    reduced = [cv2.resize(g.astype(np.float32), (min(width, 192), height),
                          interpolation=cv2.INTER_AREA) for g in gradients]
    # Keep the vertical axis at native pixel resolution. Drift is deliberately
    # bounded to a few physical rows, not a fraction of a scrolling viewport.
    band = max(24, min(48, height // 10))
    stride = max(band // 2, height // 48)
    drift = 6
    separation = 2 * drift
    starts = sorted(set(range(0, height-band+1, stride)) | {height-band})
    strips, votes = [], []
    for y in starts:
        template = reduced[0][y:y+band]
        if np.abs(template).sum() < 12 * _MIN_FEATURE_PIXELS:
            continue
        scores = cv2.matchTemplate(reduced[1], template, cv2.TM_CCOEFF_NORMED).ravel()
        scores = np.nan_to_num(scores, nan=-1., posinf=-1., neginf=-1.)
        k = int(scores.argmax())
        best = float(scores[k])
        other = max(float(scores[:max(0, k-separation)].max(initial=-1.)),
                    float(scores[k+separation+1:].max(initial=-1.)))
        unique = best >= .96 and best-other >= .045
        strips.append((y, scores, k, unique))
        if unique:
            votes.append(y-k)
    if len(votes) < 3:
        return None
    # Reject competing motion families rather than preferring a short overlap.
    # The candidate set comes from distinctive local matches, not flat rows.
    plans = []
    seeds = sorted(set(votes), key=lambda seed: (-sum(abs(v-seed) <= drift for v in votes), seed))
    tested = []
    for seed in seeds:
        if any(abs(seed-other) <= drift for other in tested):
            continue
        if sum(abs(v-seed) <= drift for v in votes) < 3:
            continue
        tested.append(seed)
        overlap = height - abs(seed)
        if overlap < max(144, int(.55 * height)):
            continue
        start, stop = max(0, seed), min(height, height+seed)
        evidence, anchors = [], []
        for y, scores, k, unique in strips:
            if y < start or y+band > stop:
                continue
            lo, hi = max(0, y-seed-drift), min(len(scores), y-seed+drift+1)
            if lo >= hi:
                continue
            j = lo + int(scores[lo:hi].argmax())
            value = float(scores[j])
            evidence.append((y, y-j, value))
            if unique and abs(k-j) <= 1 and value >= .96:
                anchors.append((y, y-j, value))
        good = [item for item in evidence if item[2] >= .92]
        if (len(evidence) < 3 or len(good) < .85 * len(evidence)
                or len(anchors) < 3):
            continue
        # Independent anchors must cover the overlap, including near its ends.
        independent = []
        for item in anchors:
            if independent and item[0] < independent[-1][0] + band:
                continue
            y, d, _ = item
            a, b = gradients[0][y:y+band], gradients[1][y-d:y-d+band]
            # Equal-size arrays require only a normalized dot product, not
            # another full template search.
            a = a.astype(np.float32)
            b = b.astype(np.float32)
            a -= a.mean()
            b -= b.mean()
            energy = float(np.sqrt(np.sum(a*a, dtype=np.float64) * np.sum(b*b, dtype=np.float64)))
            exact = float(np.sum(a*b, dtype=np.float64)) / energy if energy else 0.
            if exact >= .94:
                independent.append(item)
        if (len(independent) < 3
                or independent[-1][0] - independent[0][0] < .40 * overlap
                or independent[0][0] - start > max(2*band, overlap//5)
                or stop - independent[-1][0] - band > max(2*band, overlap//5)):
            continue
        # Bounded drift only; don't join unrelated content across missing bands.
        if max(d for _, d, _ in good) - min(d for _, d, _ in good) > drift:
            continue
        if any(abs(a[1]-b[1]) > 3 for a, b in zip(good, good[1:])):
            continue
        if any(b[0]-a[0] > max(4*band, overlap//3) for a, b in zip(good, good[1:])):
            continue
        # This path addresses actual layout reflow. Do not silently override
        # the rigid matcher's ambiguity/history decision for uniform offsets.
        offsets = [d for _, d, _ in independent]
        if max(offsets)-min(offsets) < 2:
            continue
        # At least two independently verified bands must support each of two
        # different local displacements. A single accidental edge isn't reflow.
        if sum(offsets.count(d) >= 2 for d in set(offsets)) < 2:
            continue
        # Locate a real, pixel-verified seam before any substantial reflow. Use
        # a quiet row in an exact/near-exact textured band, not a blank-page vote.
        for y, d, _ in independent:
            if y-start > max(2*band, overlap//4):
                break
            if abs(d-independent[0][1]) > 1:
                break
            a, b = previous[y:y+band], current[y-d:y-d+band]
            ratio, rows = _agreement(a, b)
            if ratio < .995 or rows < .98:
                continue
            mask = _edges(gray[0][y:y+band])[1]
            fg, _ = _foreground_agreement(a, b, (mask, _edges(gray[1][y-d:y-d+band])[1]))
            if fg is None or fg < .985:
                continue
            delta = np.abs(np.diff(gray[0][y:y+band].astype(np.int16), axis=0)).sum(axis=1)
            middle = max(2, band//4)
            seam = y + middle + int(delta[middle:band-middle].argmin()) + 1
            quality = float(np.mean([item[2] for item in evidence]))
            plans.append(_TailAlignment(d, seam, quality))
            break
    if not plans:
        return None
    plans.sort(key=lambda plan: plan.confidence, reverse=True)
    winner = plans[0]
    if any(abs(plan.shift-winner.shift) > 1 for plan in plans[1:]):
        return None
    return winner


def _owned(image):
    copy = image.copy(order="C")
    copy.setflags(write=False)
    return copy


class VerticalStitcher:
    """Keep confirmed segments through gaps; revise only a verified overlapping tail."""

    def __init__(self, initial, *, header=0, footer=0, limits=ScrollLimits(), measured=None, diagnostics=None):
        if (not isinstance(initial, np.ndarray) or initial.ndim != 3
                or initial.dtype != np.uint8 or initial.shape[2] != 3):
            raise ValueError(tr("长截图需要 BGR uint8 图像"))
        self.shape = initial.shape
        self.header, self.footer = header, footer
        self.limits = limits
        self._measured = measured or (lambda _name, _ms: None)
        self._diagnostics = diagnostics
        self._end = initial.shape[0] - footer
        if min(header, footer) < 0 or self._end - header < 48 or initial.shape[1] < 24:
            raise ValueError(tr("长截图可滚动区域至少需要 24 × 48 物理像素，请调整区域或固定栏"))
        if not self._fits(initial.shape[0]):
            raise ValueError(tr("长截图起始区域超过像素或工作内存预算"))
        self._prefix = _owned(initial[:header])
        self._suffix = _owned(initial[self._end:])
        self._reference = _owned(initial[header:self._end])
        self._segments = [self._reference]
        self._ref_y = 0
        self._body_end = len(self._reference)
        self._ends = [self._body_end]
        self.gap = False
        self._misses = 0
        self.limited = False

    @property
    def height(self):
        return self._body_end + self.header + self.footer

    @property
    def stored_bytes(self):
        reference = 0 if self._reference is self._segments[0] else self._reference.nbytes
        return self.height*self.shape[1]*3 + reference

    def _fits(self, height):
        rows, width, _ = self.shape
        output = height * width * 3
        # Allow a merged image, owned segments, capture buffers and matching scratch.
        working = 2*output + 4*rows*width*3 + rows*min(width, 384)*24
        return (height <= self.limits.max_height and height*width <= self.limits.max_pixels
                and working <= self.limits.max_bytes)

    @property
    def pending(self):
        return 0 < self._misses < _MISSES_BEFORE_GAP

    def _read_body(self, top, end):
        """Read an interval from immutable confirmed segments."""
        index = bisect_right(self._ends, top)
        start = 0 if index == 0 else self._ends[index-1]
        if end <= self._ends[index]:
            return self._segments[index][top-start:end-start]
        else:
            history = np.empty((end-top, self.shape[1], 3), dtype=np.uint8)
            for idx in range(index, len(self._ends)):
                stop = self._ends[idx]
                lo, hi = max(top, start), min(end, stop)
                history[lo-top:hi-top] = self._segments[idx][lo-start:hi-start]
                if stop >= end:
                    break
                start = stop
        return history

    def _history(self, current, shift, strict):
        top = self._ref_y + shift
        end = min(top + len(current), self._body_end)
        if top < 0 or end <= top:
            return None
        history = self._read_body(top, end)
        overlap = current[:end-top]
        if strict:
            ratio, rows = _agreement(history, overlap)
            return ratio >= _STRICT.pixels and rows >= _STRICT.rows
        gray = tuple(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) for image in (history, overlap))
        mask = _edges(gray[0])[1]
        sparse = cv2.countNonZero(mask) < .20 * mask.size
        return _quality(*_evidence(history, overlap, *(_gradient(image) for image in gray)), sparse)

    def _recover_tail(self, body):
        height = len(body)
        base = self._body_end - height
        # Only the trailing viewport may be replaced. A reverse-scroll reference
        # is still handled by the regular rigid matcher.
        if self._ref_y != base:
            return None
        anchor = self._read_body(base, self._body_end)
        plan = _align_sparse_tail(anchor, body)
        if plan is None or plan.shift < 0:
            return None
        if self._diagnostics is not None:
            self._diagnostics({"tail_alignment": True, "shift": plan.shift,
                               "score": plan.confidence, "seam": plan.seam})
        if plan.shift == 0:
            # Hover/reflow alone should not extend the screenshot.
            return Match(0, plan.confidence, ranked=True, foreground=True), None
        return Match(plan.shift, plan.confidence, ranked=True, foreground=True), base+plan.seam

    def _replace_tail(self, cut, replacement):
        """Preserve all rows before a verified seam, replace only the old tail."""
        index = bisect_right(self._ends, cut)
        start = 0 if index == 0 else self._ends[index-1]
        if index < len(self._segments) and cut > start:
            self._segments[index] = _owned(self._segments[index][:cut-start])
            index += 1
            self._ends[index-1] = cut
        del self._segments[index:]
        del self._ends[index:]
        self._segments.append(replacement)
        self._body_end = cut + len(replacement)
        self._ends.append(self._body_end)

    def feed(self, frame):
        if not isinstance(frame, np.ndarray) or frame.shape != self.shape or frame.dtype != np.uint8:
            raise ValueError(tr("长截图采集尺寸或像素格式已改变"))
        if self.limited:
            return StitchUpdate(ScrollState.LIMIT, self.height, Match(None, 0, tr("已达到长截图预算")))
        body = frame[self.header:self._end]
        begun = perf_counter()
        match = estimate_shift(self._reference, body, check_identical=self.gap,
                               history=lambda shift, strict: self._history(body, shift, strict),
                               diagnostics=self._diagnostics)
        cut = None
        if match.shift is None:
            recovered_tail = self._recover_tail(body)
            if recovered_tail is not None:
                match, cut = recovered_tail
        self._measured("match", (perf_counter()-begun)*1000)
        begun = perf_counter()
        shift = match.shift
        if shift is None:
            self._misses = min(_MISSES_BEFORE_GAP, self._misses + 1)
            self.gap = self._misses == _MISSES_BEFORE_GAP
            return StitchUpdate(ScrollState.GAP if self.gap else ScrollState.CHECKING, self.height, match)
        top = self._ref_y + shift
        end = top + len(body)
        recovered, self.gap = self.gap, False
        self._misses = 0
        if shift == 0:
            status = ScrollState.RECOVERED if recovered else ScrollState.WAITING
            return StitchUpdate(status, self.height, match)
        if end > self._body_end and not self._fits(end + self.header + self.footer):
            self.limited = True
            return StitchUpdate(ScrollState.LIMIT, self.height, Match(None, 0, tr("已达到长截图预算")))
        self._ref_y, self._reference = top, _owned(body)
        if end <= self._body_end:
            return StitchUpdate(ScrollState.RECOVERED if recovered else ScrollState.REVERSE, self.height, match)
        cut = self._body_end if cut is None else cut
        replaced = self._body_end - cut
        added = _owned(body[cut-top:])
        if replaced:
            self._replace_tail(cut, added)
        else:
            self._segments.append(added)
            self._body_end = end
            self._ends.append(end)
        self._measured("append", (perf_counter()-begun)*1000)
        state = ScrollState.RECOVERED if recovered else ScrollState.APPENDED
        return StitchUpdate(state, self.height, match, added, replaced)

    def finish(self, *, partial=False):
        if (self.pending or self.gap or self.limited) and not partial:
            raise ValueError(tr("长截图连续性尚未确认，请先回滚恢复"))
        result = np.concatenate((self._prefix, *self._segments, self._suffix), axis=0)
        result.setflags(write=False)
        return result
