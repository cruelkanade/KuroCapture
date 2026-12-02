"""Decode bounded screenshot pixels locally with OpenCV."""

import cv2
import numpy as np

from ..i18n import tr

MAX_PIXELS = 8_000_000
MAX_SIDE = 8192


def decode_qr(pixels):
    if (not isinstance(pixels, np.ndarray) or pixels.ndim != 3 or pixels.shape[2] != 3 or pixels.dtype != np.uint8
            or not pixels.shape[0] or not pixels.shape[1]):
        raise ValueError(tr("二维码识别需要非空 BGR uint8 图像"))
    height, width = pixels.shape[:2]
    if height*width > MAX_PIXELS or max(height, width) > MAX_SIDE:
        raise ValueError(tr("二维码识别区域过大，请缩小选区"))
    detector = cv2.QRCodeDetector()
    try:
        ok, values, _, _ = detector.detectAndDecodeMulti(pixels)
        if ok and any(values):
            return tuple(dict.fromkeys(value for value in values if value))
        value, _, _ = detector.detectAndDecode(pixels)
        return (value,) if value else ()
    except (cv2.error, UnicodeError) as error:
        raise ValueError(tr("本地二维码识别失败：{v0}", v0=error)) from error
