"""Cooperative capture loop with a single bounded GUI preview mailbox."""

from dataclasses import dataclass, replace
from threading import Condition
from time import perf_counter

import numpy as np

from .stitch import ScrollState, VerticalStitcher


@dataclass(frozen=True, eq=False)
class ScrollPreview:
    state: ScrollState
    width: int
    height: int
    pixels: np.ndarray
    detail: str = ""


@dataclass(frozen=True, eq=False)
class ScrollResult:
    pixels: np.ndarray
    partial: bool


class ScrollJob:
    """Run on the capture thread; the GUI may request a state change at any time."""

    def __init__(self, *, initial=None, cadence=.10, header=0, footer=0, limits=None, measured=None):
        self._changed = Condition()
        self._mode = "run"
        self._preview = None
        self._initial = initial
        self._cadence = cadence
        self._header, self._footer = header, footer
        self._limits = {} if limits is None else {"limits": limits}
        self._measured = measured or (lambda _name, _ms: None)
        self._tail = None
        self._preview_rows = 0
        self._notice_until = 0.

    def request(self, mode):
        with self._changed:
            if self._mode == "cancel":
                return
            self._mode = mode
            self._changed.notify_all()

    def latest(self):
        with self._changed:
            return self._preview

    def _publish(self, state, width, height, detail="", added=None):
        if added is not None:
            begun = perf_counter()
            stride = max(1, -(-width // 162))
            first = (-self._preview_rows) % stride
            rows = added[first::stride, ::stride]
            self._preview_rows += len(added)
            if len(rows):
                tail = rows[-360:] if self._tail is None else np.concatenate((self._tail, rows[-360:]))[-360:]
                self._tail = tail.copy(order="C")
                self._tail.setflags(write=False)
            self._measured("preview", (perf_counter()-begun)*1000)
        with self._changed:
            now = perf_counter()
            notices = (ScrollState.APPENDED, ScrollState.REVERSE, ScrollState.RECOVERED)
            if state in notices:
                self._notice_until = now + .28
            elif (state == ScrollState.WAITING and self._preview is not None
                  and self._preview.state in notices and now < self._notice_until):
                return
            self._preview = ScrollPreview(state, width, height, self._tail, detail)

    def _capture(self, grab):
        begun = perf_counter()
        pixels = grab()
        self._measured("capture", (perf_counter() - begun) * 1000)
        return pixels

    def run(self, grab):
        with self._changed:
            initial, self._initial = self._initial, None
            if self._mode == "cancel":
                return None
        if initial is None:
            initial = self._capture(grab)
        builder = VerticalStitcher(initial, header=self._header, footer=self._footer,
                                  measured=self._measured, **self._limits)
        width = initial.shape[1]
        self._publish(ScrollState.WAITING, width, builder.height, added=initial[:len(initial)-self._footer])
        del initial
        while True:
            with self._changed:
                while self._mode == "pause":
                    self._preview = replace(self._preview, state=ScrollState.PAUSED)
                    self._changed.wait()
                mode = self._mode
            if mode == "cancel":
                return None
            if mode == "partial" and (builder.gap or builder.limited):
                return self._finish(builder, partial=True)
            fresh = self._capture(grab)
            with self._changed:
                if self._mode == "cancel":
                    return None
                if self._mode == "pause":
                    continue
            update = builder.feed(fresh)
            del fresh
            if update.replaced:
                # Rewind the bounded preview by the number of sampled old rows
                # removed at the seam. The replacement extends the image, so
                # ordinary append sampling fills the tail again.
                stride = max(1, -(-width // 162))
                kept = self._preview_rows - update.replaced
                removed = -(-self._preview_rows // stride) - (-(-kept // stride))
                if removed and self._tail is not None:
                    self._tail = self._tail[:max(0, len(self._tail)-removed)]
                self._preview_rows = kept
            self._publish(update.state, width, update.height, update.match.reason, update.added)
            if mode in ("finish", "partial") and not builder.pending:
                if not (builder.gap or builder.limited):
                    return self._finish(builder, partial=False)
                with self._changed:
                    if self._mode == mode:
                        self._mode = "run"
            with self._changed:
                if self._mode == "run" or (builder.pending and self._mode == mode and mode in ("finish", "partial")):
                    self._changed.wait(timeout=self._cadence)

    def _finish(self, builder, *, partial):
        begun = perf_counter()
        pixels = builder.finish(partial=partial)
        self._measured("merge", (perf_counter()-begun)*1000)
        return ScrollResult(pixels, partial)
