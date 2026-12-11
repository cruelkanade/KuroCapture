"""Qt image ownership at the native pixel boundary."""

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QGuiApplication, QImage, QImageReader

from ..i18n import tr

CLIPBOARD_PIXELS = 32_000_000
CLIPBOARD_BYTES = 64 * 1024**2
RASTER_MIME = (
    ("image/png", b"png"), ("image/jpeg", b"jpeg"), ("image/jpg", b"jpeg"),
    ("image/bmp", b"bmp"), ("image/x-ms-bmp", b"bmp"), ("image/webp", b"webp"),
    ("image/gif", b"gif"), ("image/tiff", b"tiff"),
    ("image/ppm", b"ppm"), ("image/pgm", b"pgm"), ("image/pbm", b"pbm"),
    ("application/x-qt-image", b"png"),
)


def clipboard_image(clipboard) -> QImage:
    """Keep foreign clipboard data on an explicitly selected raster decoder."""
    mime = clipboard.mimeData()
    if mime is None:
        return QImage()
    # The offscreen Qt clipboard is also entirely in-process.
    if clipboard.ownsClipboard() or QGuiApplication.platformName() == "offscreen":
        image = mime.imageData()
        if isinstance(image, QImage):
            return image
    available = mime.formats()
    for kind, format_ in RASTER_MIME:
        if kind not in available:
            continue
        data = mime.data(kind)
        if data.isEmpty() or data.size() > CLIPBOARD_BYTES:
            continue
        if format_ == b"png" and not data.startsWith(b"\x89PNG\r\n\x1a\n"):
            continue
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
            continue
        reader = QImageReader(buffer, format_)
        reader.setAutoDetectImageFormat(False)
        size = reader.size()
        if size.isEmpty() or size.width() * size.height() > CLIPBOARD_PIXELS:
            continue
        image = reader.read()
        if not image.isNull():
            return image
    return QImage()


def image_from_bgr(pixels: np.ndarray, *, copy: bool = True) -> QImage:
    """Convert native BGR; a borrowed image requires the caller to retain the array."""
    copy = copy or not pixels.flags.c_contiguous
    pixels = np.ascontiguousarray(pixels)
    h, w = pixels.shape[:2]
    image = QImage(pixels.data, w, h, pixels.strides[0], QImage.Format.Format_BGR888)
    if copy:
        image = image.copy()
    if image.isNull():
        raise RuntimeError(tr("无法建立截图图像"))
    return image


def bgr_from_image(image: QImage) -> np.ndarray:
    packed = image.convertToFormat(QImage.Format.Format_BGR888)
    if packed.isNull():
        raise ValueError(tr("没有可处理的图像"))
    raw = np.frombuffer(packed.constBits(), dtype=np.uint8).reshape(packed.height(), packed.bytesPerLine())
    return raw[:, :packed.width()*3].reshape(packed.height(), packed.width(), 3).copy()
