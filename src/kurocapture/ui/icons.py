"""Rasterize the 24-unit KuroCapture vector set per theme and device scale."""

from functools import lru_cache

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ..identity import ASSETS


@lru_cache(maxsize=64)
def _source(tool):
    if not tool.isalnum():
        raise ValueError(tool)
    return (ASSETS / f"sky-{tool}.svg").read_bytes()


@lru_cache(maxsize=256)
def icon(tool: str, color: str, dpr: float = 1.0, size: int = 22) -> QIcon:
    renderer = QSvgRenderer(QByteArray(_source(tool).replace(b"#243957", color.encode("ascii"))))
    pixmap = QPixmap(round(size*dpr), round(size*dpr))
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        renderer.render(painter)
    pixmap.setDevicePixelRatio(dpr)
    return QIcon(pixmap)
