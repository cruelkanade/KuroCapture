"""Render review images from actual Qt widgets over synthetic fixture data."""

import argparse
import os
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication

from kurocapture.annotation.document import Annotation, Style
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
from kurocapture.ui.editor import EditorOverlay
from kurocapture.ui.images import bgr_from_image


def backdrop(width, height, dark):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#18212f" if dark else "#eaf0f3"))
    card = QColor("#243345" if dark else "#ffffff")
    ink = QColor("#e6f0f3" if dark else "#192c39")
    secondary = QColor("#acc0cd" if dark else "#486575")
    line = QColor("#465f72" if dark else "#cddce3")
    with QPainter(image) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        def label(x, y, text, size, color=ink, bold=False):
            font = QFont("DejaVu Sans")
            font.setPixelSize(size)
            font.setBold(bold)
            p.setFont(font)
            p.setPen(color)
            p.drawText(x, y, text)

        def tile(x, y, w, h):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(card)
            p.drawRoundedRect(QRectF(x, y, w, h), 12, 12)

        p.fillRect(0, 0, width, 64, card)
        label(34, 41, "Release desk", 23, bold=True)
        label(1003, 39, "Sandbox workspace", 14, secondary)
        p.fillRect(0, 64, 183, height - 64, card)
        label(34, 122, "Workspace", 14, secondary, True)
        label(34, 169, "Overview", 16, bold=True)
        label(34, 213, "Checks", 16, secondary)
        label(34, 255, "Activity", 16, secondary)
        label(219, 118, "Release readiness", 29, bold=True)
        label(220, 152, "Sample project / Build #038", 15, secondary)
        for i, (title, value, note) in enumerate((
            ("Platform suite", "73 / 73", "Core workflows"),
            ("Visual checks", "18 / 18", "Light and dark"),
            ("Latency P95", "24 ms", "Synthetic preview"),
        )):
            x = 225 + i * 271
            tile(x, 189, 248, 101)
            label(x + 16, 215, title, 13, secondary)
            label(x + 16, 248, value, 23, bold=True)
            label(x + 16, 271, note, 12, secondary)
        tile(225, 310, 505, 258)
        label(247, 349, "Build latency", 19, bold=True)
        label(248, 374, "Last six local builds", 13, secondary)
        for y in (414, 452, 490, 528):
            p.setPen(QPen(line))
            p.drawLine(248, y, 701, y)
        points = [QPointF(x, y) for x, y in ((256, 502), (340, 472), (426, 482),
                                               (511, 439), (598, 449), (691, 420))]
        p.setPen(QPen(QColor("#42bba1"), 3))
        p.drawPolyline(QPolygonF(points))
        p.setBrush(QColor("#42bba1"))
        for point in points:
            p.drawEllipse(point, 3, 3)
        tile(746, 310, 269, 258)
        label(766, 347, "Review notes", 19, bold=True)
        label(766, 384, "Generated fixture", 14, secondary, True)
        label(766, 427, "DEMO-TOKEN-9384", 15, ink)
        label(766, 481, "Reference imagery only", 13, secondary)
        label(766, 508, "No private content", 13, secondary)
        label(222, 623, "Export formats    PNG  /  JPEG", 15, secondary)
    return image


def render_sample(theme, folder):
    os.environ["KUROCAPTURE_THEME"] = theme
    width, height = 1180, 720
    bounds = PixelRect(0, 0, width, height)
    source = bgr_from_image(backdrop(width, height, theme == "dark"))
    source.setflags(write=False)
    view = EditorOverlay(FrozenFrame(bounds, source, CaptureTopology(bounds, ())),
                         DisplayMapping(LogicalRect(0, 0, width, height), bounds, 1), (),
                         ("save", "quick", "pin", "ocr"))
    view.selection.pick(PixelRect(210, 170, 1040, 588))
    view.document.add(Annotation("rect", ((757, 364), (1002, 447)),
                                 Style(color="#53c8b0" if theme == "dark" else "#0a7d69", width=3)))
    view.document.add(Annotation("solid", ((762, 407), (937, 435)), Style(color="#122531")))
    view.document.add(Annotation("arrow", ((628, 353), (748, 395)),
                                 Style(color="#ff866c", width=4)))
    view.document.add(Annotation("number", ((668, 352),), Style(color="#dc5e4d", size=19), "1"))
    view._change()
    view.show()
    view.sync_selection()
    if theme == "dark":
        view.set_tool("object")
        view._chosen = 0
        view.toolbar.set_style(view.document.items[0].style)
        view.toolbar.configure("object", "rect")
    else:
        view.set_tool("arrow")
        view.toolbar.set_style(Style(color="#ff866c"))
    QApplication.processEvents()
    image = view.grab().toImage()
    if not image.save(str(folder / f"v0.1.3-ui-{theme}.png")):
        raise OSError("Could not save the synthetic review image")
    view.close()
    view.deleteLater()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("docs/images"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    app = QApplication(["kurocapture-ui-fixtures", "-platform", "offscreen"])
    for theme in ("light", "dark"):
        render_sample(theme, args.out)
    app.processEvents()


if __name__ == "__main__":
    main()
