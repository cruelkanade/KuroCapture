import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest
from PySide6.QtWidgets import QFormLayout

from kurocapture.capture.grab import CaptureTopology, CursorSnapshot, FrozenFrame
from kurocapture.geometry import PixelRect
from kurocapture.i18n import set_language
from kurocapture.preferences import PreferencesStore
from kurocapture.ui.settings import SettingsWindow


def test_cursor_pixels_clip_to_physical_crop_and_keep_frozen_pixels():
    root = PixelRect(-8, -4, 8, 8)
    background = np.full((12, 16, 3), (120, 80, 40), np.uint8)
    background.setflags(write=False)
    sprite = np.full((4, 4, 4), (30, 50, 100, 128), np.uint8)
    frame = FrozenFrame(root, background, CaptureTopology(root, ()), CursorSnapshot(PixelRect(-2, -2, 2, 2), sprite))
    left = frame.crop(PixelRect(-8, -3, 0, 4), copy=False)
    right = frame.crop(PixelRect(0, -3, 8, 4), copy=False)
    for image, column in ((left, slice(-2, None)), (right, slice(0, 2))):
        expected = np.full_like(image, (120, 80, 40))
        expected[1:5, column] = (90, 90, 120)
        np.testing.assert_array_equal(image, expected)
        assert not image.flags.writeable
    clean = frame.crop(root, copy=False, include_cursor=False)
    assert np.shares_memory(clean, background)
    np.testing.assert_array_equal(frame.pixels, np.full_like(background, (120, 80, 40)))


@pytest.mark.parametrize("language, labels", [
    ("zh_CN", ("截图包含鼠标指针", "GIF 录制包含鼠标指针")),
    ("en", ("Include mouse cursor in screenshots", "Include mouse cursor in GIF recordings")),
])
def test_cursor_options_are_independent_and_persist(qt_app, tmp_path, language, labels):
    set_language(language, qt_app)
    path = tmp_path / "settings.json"
    store = PreferencesStore(path)
    window = SettingsWindow(store)
    try:
        screenshot, gif = (window.controls[key] for key in ("capture_cursor", "gif_cursor"))
        for box, label in zip((screenshot, gif), labels):
            labels_for_box = [form.labelForField(box).text() for form in window.findChildren(QFormLayout)
                              if form.labelForField(box) is not None]
            assert labels_for_box == [label]
            assert not box.isChecked()
        screenshot.setChecked(True)
        window.save()
        reloaded = PreferencesStore(path).current
        assert reloaded.capture_cursor and not reloaded.gif_cursor
        screenshot.setChecked(False)
        gif.setChecked(True)
        window.save()
        reloaded = PreferencesStore(path).current
        assert not reloaded.capture_cursor and reloaded.gif_cursor
    finally:
        window.shutdown()
        set_language("zh_CN", qt_app)


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires X11")
@pytest.mark.parametrize("scale", ["1", "1.25"])
def test_native_cursor_modes(scale):
    script = Path(__file__).with_name("cursor_probe.py")
    result = subprocess.run([sys.executable, str(script)], env={**os.environ, "QT_SCALE_FACTOR": scale},
                            capture_output=True, text=True, timeout=32)
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout.strip())
