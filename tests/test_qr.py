import cv2
import numpy as np
import pytest

from kurocapture.services.qr import decode_qr


def code(text):
    cells = cv2.QRCodeEncoder_create().encode(text)
    cells = np.pad(cells, 5, constant_values=255)
    square = cv2.resize(cells, None, fx=6, fy=6, interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(square, cv2.COLOR_GRAY2BGR)


def test_offline_one_multiple_and_unmarked(qt_app):
    left = code("KuroCapture fixture one")
    right = code("https://example.invalid/sc-fixture")
    wider = np.full((max(left.shape[0], right.shape[0])+20, left.shape[1]+right.shape[1]+50, 3),
                    255, np.uint8)
    for x, tile in ((5, left), (left.shape[1]+35, right)):
        wider[10:10+len(tile), x:x+tile.shape[1]] = tile
    before = wider.copy()
    assert decode_qr(left) == ("KuroCapture fixture one",)
    assert set(decode_qr(wider)) == {"KuroCapture fixture one", "https://example.invalid/sc-fixture"}
    np.testing.assert_array_equal(wider, before)
    assert decode_qr(np.zeros_like(left)) == ()
    with pytest.raises(ValueError):
        decode_qr(np.zeros((1, 8193, 3), dtype=np.uint8))
