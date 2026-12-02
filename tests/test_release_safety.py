"""Verify release fixes with synthetic inputs and private test directories."""

import fcntl
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
from time import perf_counter

import numpy as np
import pytest

from kurocapture.config import read_regular_text
from kurocapture.preferences import Preferences
from kurocapture.services import ocr
from kurocapture.services.ocr_config import LocalOcrConfig
from kurocapture.services.ocr_providers import normalize, run_worker
from kurocapture.services.storage import Storage


@pytest.mark.parametrize("kind", ["fifo", "symlink", "deep-json"])
def test_invalid_state_does_not_block_application_start(tmp_path, kind):
    source = tmp_path / "source"
    source.write_text("external data", encoding="utf-8")
    for name in ("settings.json", "ocr.json", "shortcuts.json", "kurocapture.desktop"):
        path = tmp_path / name
        if kind == "fifo":
            os.mkfifo(path)
        elif kind == "symlink":
            path.symlink_to(source)
        else:
            path.write_text("[" * 1500 + "]" * 1500, encoding="utf-8")
    (tmp_path / "applications").symlink_to(tmp_path, target_is_directory=True)
    subprocess.run([sys.executable, "-c", """
import sys
from pathlib import Path
from kurocapture.desktop_entry import register_desktop
from kurocapture.preferences import PreferencesStore
from kurocapture.services.hotkeys import ShortcutRegistry
from kurocapture.services.ocr_config import OcrConfigStore

root = Path(sys.argv[1])
assert PreferencesStore(root / "settings.json").warning
assert OcrConfigStore(root / "ocr.json").damaged
assert ShortcutRegistry(root / "shortcuts.json", None).error
try:
    register_desktop({"XDG_DATA_HOME": str(root)})
except OSError:
    pass
else:
    raise AssertionError("Unmanaged desktop entry was overwritten")
""", str(tmp_path)], check=True, timeout=5)
    assert source.read_text(encoding="utf-8") == "external data"


def test_regular_config_read_rejects_large_files_and_hardlinks(tmp_path):
    state = tmp_path / "state"
    state.write_bytes(b"0123456789")
    with pytest.raises(ValueError):
        read_regular_text(state, 9)
    assert read_regular_text(state, 10) == "0123456789"
    (tmp_path / "second-link").hardlink_to(state)
    with pytest.raises(OSError):
        read_regular_text(state, 10)


def test_cache_pruning_cannot_see_unlocked_job(tmp_path, monkeypatch):
    storage = Storage(env={"HOME": str(tmp_path), "XDG_RUNTIME_DIR": str(tmp_path / "run")})
    prefs = Preferences()
    flock = fcntl.flock
    before_lock = []

    def check(fd, operation):
        if operation == fcntl.LOCK_EX:
            before_lock.append(storage.prune("cache", prefs, clear=True))
        flock(fd, operation)

    monkeypatch.setattr(fcntl, "flock", check)
    lease = storage.create_job(prefs)
    try:
        assert len(before_lock) == 1 and before_lock[0].files == 0
        assert lease.path.is_dir()
        (lease.path / "frame-00000.png").write_bytes(b"synthetic")
        assert storage.prune("cache", prefs, clear=True).files == 0
    finally:
        lease.close()
    assert not lease.path.exists()


def test_tesseract_output_budget_reaps_child_and_allows_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "MAX_RESPONSE", 4096)
    executable = tmp_path / "tesseract-test"
    pid_file = tmp_path / "pid"
    executable.write_text(f"""#!{sys.executable}
import os, sys, time
with open({str(pid_file)!r}, "w") as marker:
    marker.write(str(os.getpid()))
if "--list-langs" in sys.argv:
    print("available languages")
    print("eng")
else:
    sys.stdout.buffer.write(b"X" * 8192)
    sys.stdout.flush()
    time.sleep(30)
""", encoding="utf-8")
    executable.chmod(0o700)
    with ocr.TesseractEngine(str(executable)) as engine:
        with pytest.raises(ocr.OcrError, match="容量上限"):
            engine.recognize(np.zeros((12, 12, 3), dtype=np.uint8)).result(4)
        assert not os.path.exists(f"/proc/{pid_file.read_text()}")
        assert engine.available_languages().result(4) == {"eng"}


def test_invalid_worker_json_and_text_return_controlled_errors():
    command = [sys.executable, "-c", "print('[' * 1500 + ']' * 1500)"]
    with pytest.raises(ocr.OcrError, match="格式无效"):
        run_worker(command, {}, perf_counter() + 3, Event())
    with pytest.raises(ocr.OcrError, match="格式无效"):
        normalize({"text": "\ud800"}, (12, 12), perf_counter(), "external")
    nested = '{"options":' + "[" * 1500 + "]" * 1500 + "}"
    with pytest.raises(ValueError, match="invalid-parameters"):
        LocalOcrConfig(program=sys.executable, parameters=nested).validate("external")


def test_ocr_font_fixture_can_run_before_widget_test(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "HOME": str(tmp_path), "QT_QPA_PLATFORM": "offscreen", "PYTEST_ADDOPTS": ""}
    for kind in ("CONFIG", "CACHE", "STATE", "DATA", "RUNTIME"):
        folder = tmp_path / kind.lower()
        folder.mkdir(mode=0o700)
        variable = "XDG_RUNTIME_DIR" if kind == "RUNTIME" else f"XDG_{kind}_HOME"
        env[variable] = str(folder)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-v",
         "tests/test_ocr.py::test_synthetic_text_quality",
         "tests/test_ocr_providers_v016.py::test_local_mock_receives_only_redacted_native_pixels",
         "-k", "(english and not mixed) or test_local_mock_receives_only_redacted_native_pixels"],
        cwd=root, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.index("::test_synthetic_text_quality[english") < result.stdout.index(
        "::test_local_mock_receives_only_redacted_native_pixels")
    assert "::test_local_mock_receives_only_redacted_native_pixels PASSED" in result.stdout


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires isolated X11")
def test_foreign_clipboard_decodes_only_raster_and_preserves_pixels():
    subprocess.run([sys.executable, "-c", """
import subprocess, sys
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from kurocapture.ui.images import clipboard_image

app = QApplication(["clipboard-test", "-platform", "xcb"])
donor = '''
import sys
from PySide6.QtCore import QMimeData, QTimer
from PySide6.QtGui import QImage, QColor
from PySide6.QtWidgets import QApplication
app = QApplication(["clipboard-donor", "-platform", "xcb"])
kind = sys.argv[1]
if kind == "raster":
    image = QImage(12, 9, QImage.Format.Format_RGB32)
    image.fill(QColor("#40a000"))
    app.clipboard().setImage(image)
else:
    mime = QMimeData()
    mime.setData(kind, b'<svg xmlns="http://www.w3.org/2000/svg" width="12" height="9"><rect width="12" height="9" fill="#40a000"/></svg>')
    app.clipboard().setMimeData(mime)
print("ready", flush=True)
QTimer.singleShot(8000, app.quit)
sys.exit(app.exec())
'''
for kind in ("image/svg", "image/png", "application/x-qt-image", "raster"):
    with subprocess.Popen([sys.executable, "-c", donor, kind], stdout=subprocess.PIPE, text=True) as source:
        try:
            assert source.stdout.readline().strip() == "ready"
            QTest.qWait(25)
            image = clipboard_image(app.clipboard())
            if kind == "raster":
                assert (image.width(), image.height()) == (12, 9), app.clipboard().mimeData().formats()
                assert image.pixelColor(5, 6) == QColor("#40a000")
            else:
                assert image.isNull(), kind
        finally:
            source.terminate()
"""], check=True, timeout=12)
