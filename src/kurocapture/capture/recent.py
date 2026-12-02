"""Memory-only capture provenance and optional editable snapshot."""

from dataclasses import dataclass

import numpy as np

from ..annotation.document import AnnotationDocument
from ..geometry import DisplayLayout, PixelRect
from .grab import CaptureTopology
from .selection import contains_point

RECENT_BYTES = 56 * 1024**2


@dataclass(frozen=True)
class CaptureRegion:
    rect: PixelRect
    topology: CaptureTopology
    layout: DisplayLayout

    @property
    def display(self):
        point = self.rect.left, self.rect.top
        return next(screen for screen in self.layout.displays if contains_point(screen.physical, point))

    @property
    def single_display(self):
        return self.display.physical.contains(self.rect)


@dataclass(frozen=True, eq=False)
class RecentCapture:
    region: CaptureRegion
    image_rect: PixelRect
    pixels: np.ndarray | None
    document: AnnotationDocument | None
    partial: bool = False

    def with_document(self, document):
        if self.pixels is None or self.pixels.nbytes + document.estimated_bytes() > RECENT_BYTES:
            return RecentCapture(self.region, self.image_rect, None, None, self.partial)
        return RecentCapture(self.region, self.image_rect, self.pixels, document.clone(), self.partial)
