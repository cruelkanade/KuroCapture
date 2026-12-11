import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires X11")
@pytest.mark.parametrize("scale", ["1", "1.25"])
@pytest.mark.parametrize("language", ["zh_CN", "en"])
def test_native_long_capture_pin_input_and_recap(scale, language):
    probe = Path(__file__).with_name("scroll_probe.py")
    env = {**os.environ, "QT_SCALE_FACTOR": scale, "KUROCAPTURE_TEST_UI_LANGUAGE": language}
    result = subprocess.run([sys.executable, str(probe)], env=env,
                            capture_output=True, text=True, timeout=24)
    assert result.returncode == 0, result.stderr
    print(result.stdout.strip())


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires X11")
def test_native_long_capture_waits_for_thirty_seconds_with_local_activity():
    probe = Path(__file__).with_name("scroll_idle_probe.py")
    result = subprocess.run([sys.executable, str(probe)], capture_output=True, text=True, timeout=55)
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout.strip())
