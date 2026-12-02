"""Original 24-unit SVG icons rasterized per theme and device scale."""

from functools import lru_cache

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# All icons share a 24-pixel grid and a rounded stroke.
_STROKES = {
    "region": [[(4, 9), (4, 4), (9, 4)], [(15, 4), (20, 4), (20, 9)],
               [(4, 15), (4, 20), (9, 20)], [(15, 20), (20, 20), (20, 15)]],
    "object": [[(5, 3), (18, 12), (12, 13), (10, 20), (5, 3)]],
    "line": [[(5, 18), (19, 6)]],
    "arrow": [[(5, 18), (19, 5), (19, 11)], [(19, 5), (13, 5)]],
    "pen": [[(4, 17), (8, 8), (12, 15), (17, 7), (20, 9)]],
    "highlight": [[(5, 16), (14, 5), (19, 9), (10, 20), (5, 20), (5, 16)]],
    "text": [[(5, 6), (19, 6)], [(12, 6), (12, 19)], [(9, 19), (15, 19)]],
    "number": [[(10, 10), (12, 8), (12, 16)], [(10, 16), (15, 16)]],
    "erase": [[(5, 15), (13, 5), (19, 10), (12, 19), (8, 19), (5, 15)], [(8, 12), (15, 16)]],
    "undo": [[(8, 6), (4, 11), (8, 15)], [(4, 11), (17, 11), (20, 14), (19, 18), (15, 19)]],
    "redo": [[(16, 6), (20, 11), (16, 15)], [(20, 11), (7, 11), (4, 14), (5, 18), (9, 19)]],
    "clear": [[(4, 7), (20, 7)], [(7, 7), (8, 20), (16, 20), (17, 7)], [(9, 7), (9, 4), (15, 4), (15, 7)]],
    "reset": [[(20, 10), (20, 5), (15, 5)], [(20, 10), (15, 7), (7, 7), (4, 11), (5, 17), (9, 20), (16, 20)]],
    "copy": [[(5, 12), (10, 17), (19, 7)]],
    "cancel": [[(8, 8), (16, 16)], [(16, 8), (8, 16)]],
    "save": [[(12, 4), (12, 14), (8, 10)], [(12, 14), (16, 10)], [(5, 15), (5, 20), (19, 20), (19, 15)]],
    "quick": [[(13, 4), (8, 12), (13, 12), (10, 17), (17, 9), (12, 9)], [(5, 20), (19, 20)]],
    "pin": [[(8, 5), (16, 5), (15, 10), (18, 14), (6, 14), (9, 10), (8, 5)], [(12, 14), (12, 21)]],
    "ocr": [[(4, 8), (4, 4), (8, 4)], [(16, 20), (20, 20), (20, 16)],
            [(7, 9), (17, 9)], [(7, 12), (17, 12)], [(7, 15), (14, 15)]],
    "gif": [[(4, 5), (20, 5), (20, 19), (4, 19), (4, 5)],
            [(10, 9), (15, 12), (10, 15), (10, 9)]],
    "scroll": [[(5, 5), (15, 5), (15, 19), (5, 19), (5, 5)],
               [(9, 8), (12, 8)], [(9, 11), (12, 11)], [(9, 14), (12, 14)],
               [(19, 8), (19, 16)], [(17, 14), (19, 16), (21, 14)]],
    "qr": [[(15, 15), (15, 20), (20, 20)], [(18, 14), (20, 14), (20, 17)]],
}


_GEOMETRY = {
    "rect": '<rect x="4" y="6" width="16" height="12" rx="2"/>',
    "ellipse": '<ellipse cx="12" cy="12" rx="8" ry="7"/>',
    "number": '<circle cx="12" cy="12" r="8"/>',
    "cancel": '<circle cx="12" cy="12" r="8"/>',
    "solid": '<rect x="5" y="6" width="14" height="12" rx="2" fill="currentColor"/>',
    "mosaic": "".join(f'<rect x="{5+5*x}" y="{5+5*y}" width="3" height="3" fill="currentColor"/>'
                      for y in range(3) for x in range(3) if (x+y)%2 == 0),
    "qr": "".join(f'<rect x="{x}" y="{y}" width="5" height="5" rx="1"/>'
                  for x, y in ((4, 4), (15, 4), (4, 15))),
}


@lru_cache(maxsize=256)
def icon(tool: str, color: str, dpr: float = 1.0, size: int = 22) -> QIcon:
    shapes = _GEOMETRY.get(tool, "").replace("currentColor", color)
    strokes = "".join(
        '<polyline points="' + " ".join(f"{x},{y}" for x, y in path) + '"/>'
        for path in _STROKES.get(tool, ())
    )
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
           f'<g stroke="{color}" fill="none" stroke-width="1.65" stroke-linecap="round"'
           f' stroke-linejoin="round">{shapes}{strokes}</g></svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode("ascii")))
    pixmap = QPixmap(round(size*dpr), round(size*dpr))
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        renderer.render(painter)
    pixmap.setDevicePixelRatio(dpr)
    return QIcon(pixmap)
