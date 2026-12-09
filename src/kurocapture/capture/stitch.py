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
_RELAXED = _MatchThresholds(.92, .90, .94, .92)


@dataclass(frozen=True)
class Match:
    shift: int | None
    confidence: float
    reason: str = ""
    thresholds: _MatchThresholds = _STRICT


@dataclass(frozen=True)
class ScrollLimits:
    max_pixels: int = 14_000_000
    max_height: int = 20_000
    max_bytes: int = 128 * 1024**2


@dataclass(frozen=True, eq=False)
class StitchUpdate:
    state: ScrollState
    height: int
    match: Match
    added: np.ndarray | None = None


def _overlap(previous, current, offset):
    height = len(previous)
    if offset >= 0:
        return previous[offset:], current[:height-offset]
    return previous[:height+offset], current[-offset:]


def _agreement(previous, current):
    differences = cv2.absdiff(previous, current)
    matches = cv2.inRange(differences, (0, 0, 0), (8, 8, 8))
    matches = matches.view(np.bool_)
    return float(np.mean(matches)), float(np.mean(np.mean(matches, axis=1) >= .88))


def _has_confirmed_templates(previous, current, template_scores, template_height, shift) -> bool:
    # Similar page sections can pass loose overlap checks. Confirm two textured template votes
    # against the original pixels so a shared background cannot establish continuity by itself.
    confirmed = 0
    for y, scores in template_scores:
        start = y - shift
        if not 0 <= start < len(scores) or scores[start] < _RELAXED.template:
            continue
        pixels, rows = _agreement(previous[y:y+template_height], current[start:start+template_height])
        if pixels >= _STRICT.pixels and rows >= _STRICT.rows:
            confirmed += 1
            if confirmed == 2:
                return True
    return False


def _match_at_level(previous, current, template_scores, template_height, sample, max_shift,
                    thresholds) -> tuple[Match | None, float]:
    """Return a terminal Match for a unique or ambiguous result, or None for no match."""
    votes = np.zeros(2 * max_shift + 1, dtype=np.int16)
    for y, scores in template_scores:
        offsets = max_shift + y - np.flatnonzero(scores >= thresholds.template)
        offsets = offsets[(offsets >= 0) & (offsets < len(votes))]
        votes[offsets] += 1
    candidates = np.flatnonzero(votes >= 2)
    if len(candidates) > 48:
        return Match(None, 0, tr("重复纹理，位移不唯一"), thresholds), 0.
    verified = []
    best = 0.
    for offset in candidates - max_shift:
        a, b = _overlap(previous, current, int(offset))
        if sample > 1:
            rough, _ = _agreement(a[:, ::sample], b[:, ::sample])
            if rough < thresholds.rough:
                continue
        ratio, rows = _agreement(a, b)
        best = max(best, ratio)
        if ratio >= thresholds.pixels and rows >= thresholds.rows:
            verified.append((int(offset), ratio))
    if len(verified) > 1:
        return Match(None, best, tr("重复纹理或平滑区域，位移不唯一"), thresholds), best
    if verified:
        shift, ratio = verified[0]
        if thresholds is _STRICT or _has_confirmed_templates(
                previous, current, template_scores, template_height, shift):
            return Match(shift, ratio, thresholds=thresholds), best
    return None, best


def estimate_shift(previous, current, *, check_identical=False):
    """Return one verified integer offset, or a rejection with its reason."""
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
    old_gray, new_gray = (cv2.cvtColor(np.ascontiguousarray(image[:, ::sample]), cv2.COLOR_BGR2GRAY)
                          for image in (previous, current))
    template_h = max(8, min(48, height // 12))
    overlap = max(32, height // 5)
    max_shift = height-overlap
    template_scores = []
    for y in np.linspace(0, height-template_h, 17, dtype=int):
        template = old_gray[y:y+template_h]
        vertical = np.abs(np.diff(template.astype(np.int16), axis=0))
        if np.count_nonzero(vertical >= 9) < .025 * vertical.size:
            continue
        scores = cv2.matchTemplate(new_gray, template, cv2.TM_CCOEFF_NORMED).ravel()
        template_scores.append((y, scores))

    match, _ = _match_at_level(previous, current, template_scores, template_h, sample, max_shift, _STRICT)
    if match is not None:
        return match
    # Keep the stationary-frame check ahead of the relaxed displacement search.
    if not check_identical and _agreement(previous, current)[0] >= .99:
        return Match(0, .99)
    match, best = _match_at_level(previous, current, template_scores, template_h, sample, max_shift, _RELAXED)
    if match is not None:
        return match
    return Match(None, best, tr("纹理不足、内容变动或重叠不足"), _RELAXED)


def _owned(image):
    copy = image.copy(order="C")
    copy.setflags(write=False)
    return copy


class VerticalStitcher:
    """Append only verified new rows; keep a confirmed reference through gaps."""

    def __init__(self, initial, *, header=0, footer=0, limits=ScrollLimits(), measured=None):
        if (not isinstance(initial, np.ndarray) or initial.ndim != 3
                or initial.dtype != np.uint8 or initial.shape[2] != 3):
            raise ValueError(tr("长截图需要 BGR uint8 图像"))
        self.shape = initial.shape
        self.header, self.footer = header, footer
        self.limits = limits
        self._measured = measured or (lambda _name, _ms: None)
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

    def _matches_history(self, current, top, end, thresholds):
        if end <= top:
            return False
        index = bisect_right(self._ends, top)
        start = 0 if index == 0 else self._ends[index-1]
        if end <= self._ends[index]:
            history = self._segments[index][top-start:end-start]
        else:
            history = np.empty_like(current[:end-top])
            for idx in range(index, len(self._ends)):
                stop = self._ends[idx]
                lo, hi = max(top, start), min(end, stop)
                history[lo-top:hi-top] = self._segments[idx][lo-start:hi-start]
                if stop >= end:
                    break
                start = stop
        ratio, rows = _agreement(history, current[:end-top])
        return ratio >= thresholds.pixels and rows >= thresholds.rows

    def feed(self, frame):
        if not isinstance(frame, np.ndarray) or frame.shape != self.shape or frame.dtype != np.uint8:
            raise ValueError(tr("长截图采集尺寸或像素格式已改变"))
        if self.limited:
            return StitchUpdate(ScrollState.LIMIT, self.height, Match(None, 0, tr("已达到长截图预算")))
        body = frame[self.header:self._end]
        begun = perf_counter()
        match = estimate_shift(self._reference, body, check_identical=self.gap)
        self._measured("match", (perf_counter()-begun)*1000)
        begun = perf_counter()
        shift = match.shift
        if shift is None:
            self.gap = True
            return StitchUpdate(ScrollState.GAP, self.height, match)
        top = self._ref_y + shift
        end = top + len(body)
        # A relaxed zero shift must also agree with committed rows before clearing a gap.
        if (shift != 0 or match.thresholds is _RELAXED) and (
                top < 0 or not self._matches_history(body, top, min(end, self._body_end), match.thresholds)):
            self.gap = True
            return StitchUpdate(ScrollState.GAP, self.height,
                                Match(None, match.confidence, tr("与已确认长图不一致，请回滚"), match.thresholds))
        recovered, self.gap = self.gap, False
        if shift == 0:
            status = ScrollState.RECOVERED if recovered else ScrollState.WAITING
            return StitchUpdate(status, self.height, match)
        if end > self._body_end and not self._fits(end + self.header + self.footer):
            self.limited = True
            return StitchUpdate(ScrollState.LIMIT, self.height, Match(None, 0, tr("已达到长截图预算")))
        self._ref_y, self._reference = top, _owned(body)
        if end <= self._body_end:
            return StitchUpdate(ScrollState.RECOVERED if recovered else ScrollState.REVERSE, self.height, match)
        added = _owned(body[self._body_end-top:])
        self._segments.append(added)
        self._body_end = end
        self._ends.append(end)
        self._measured("append", (perf_counter()-begun)*1000)
        state = ScrollState.RECOVERED if recovered else ScrollState.APPENDED
        return StitchUpdate(state, self.height, match, added)

    def finish(self, *, partial=False):
        if (self.gap or self.limited) and not partial:
            raise ValueError(tr("长截图连续性尚未确认，请先回滚恢复"))
        result = np.concatenate((self._prefix, *self._segments, self._suffix), axis=0)
        result.setflags(write=False)
        return result
