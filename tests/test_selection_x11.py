import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires X11")
@pytest.mark.parametrize("scale", ["1", "1.25"])
def test_real_selection(scale):
    probe = Path(__file__).with_name("selection_probe.py")
    run = subprocess.run([sys.executable, str(probe)], env={**os.environ, "QT_SCALE_FACTOR": scale},
                         capture_output=True, text=True, timeout=15)
    assert run.returncode == 0, run.stderr
    print(run.stdout.strip())
