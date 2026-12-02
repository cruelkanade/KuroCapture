from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from mss import ScreenShotError

from kurocapture.capture import grab
from kurocapture.geometry import GeometryError, PixelRect


class FakeMSS:
    def __init__(self, *, with_cursor):
        assert with_cursor is False
        self._impl = self
        self.native = {"left": -10, "top": -2, "width": 20, "height": 9}
        self.source = np.arange(20 * 9 * 4, dtype=np.uint8).reshape((9, 20, 4))
        self.count = 0
        self.closed = False
        self.move_after_grab = False
        self.fail = False

    def monitors(self):
        return [self.native, {**self.native, "output": "fake-output"}]

    def grab(self, region):
        self.count += 1
        if self.fail:
            raise ScreenShotError("synthetic capture failure")
        l, t, r, b = region
        if self.move_after_grab:
            self.native["left"] -= 1
        return self.source[t + 2:b + 2, l + 10:r + 10]

    def close(self):
        self.closed = True


@pytest.fixture
def capture(monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", ":9")
    fake = FakeMSS(with_cursor=False)

    def connect(**kwargs):
        assert kwargs == {"with_cursor": False}
        return fake

    monkeypatch.setattr(grab, "MSS", connect)
    with grab.CaptureSession() as session:
        yield session, fake
    assert fake.closed


def test_frame_owns_bgr_data_and_crop_respects_root_offset(capture):
    session, fake = capture
    frame = session.grab_desktop()
    region = PixelRect(-9, 0, 2, 6)
    expected = fake.source[2:8, 1:12, :3].copy()
    assert frame.pixels.flags.owndata and frame.pixels.flags.c_contiguous
    assert not frame.pixels.flags.writeable
    cropped = frame.crop(region)
    view = frame.crop(region, copy=False)
    np.testing.assert_array_equal(cropped, expected)
    np.testing.assert_array_equal(view, expected)
    assert np.shares_memory(view, frame.pixels) and not view.flags.writeable
    assert cropped.flags.c_contiguous and not np.shares_memory(cropped, frame.pixels)
    fake.source[:] = 0
    np.testing.assert_array_equal(view, expected)
    assert not np.any(session.grab_monitor(0).pixels)
    assert session.grab_region(region).pixels.shape == (6, 11, 3)
    assert fake.count == 3


def test_invalid_regions_monitor_indices_and_thread_use(capture):
    session, fake = capture
    with pytest.raises(GeometryError):
        session.grab_region(PixelRect(-11, 0, 0, 2))
    with pytest.raises(GeometryError):
        session.grab_monitor(-1)
    with ThreadPoolExecutor() as worker:
        with pytest.raises(grab.CaptureError, match="线程"):
            worker.submit(session.grab_desktop).result(timeout=3)
    assert fake.count == 0
    session.close()
    with pytest.raises(grab.CaptureError, match="关闭"):
        session.grab_desktop()


def test_display_change_and_capture_error_are_explicit(capture):
    session, fake = capture
    before = session.topology()
    fake.native["height"] -= 1
    with pytest.raises(grab.TopologyChanged):
        session.grab_monitor(0, expected=before)
    fake.move_after_grab = True
    with pytest.raises(grab.TopologyChanged):
        session.grab_desktop()
    fake.fail = True
    with pytest.raises(grab.CaptureError, match="synthetic capture failure"):
        session.grab_desktop()
