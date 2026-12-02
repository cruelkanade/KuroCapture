from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from time import sleep

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage, QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from kurocapture.capture.controller import CaptureController, State
from kurocapture.capture.gif_job import GifJob, frame_delays
from kurocapture.capture.grab import CaptureTopology, FrozenFrame
from kurocapture.desktop_entry import MARKER, autostart_path, set_autostart
from kurocapture.geometry import DisplayMapping, LogicalRect, PixelRect
from kurocapture.identity import APP_NAME, APP_VERSION, ICON_PATH, TRAY_ICON_PATH
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.services.output import quick_save
from kurocapture.services.storage import Storage, available_directory
from kurocapture.transport import parse_command
from kurocapture.ui.editor import EditorOverlay
from kurocapture.ui.notices import Notices
from kurocapture.ui.settings import SettingsWindow
from kurocapture.ui.tray import app_icon

LEFT = Qt.MouseButton.LeftButton
CTRL = Qt.KeyboardModifier.ControlModifier
FFMPEG = shutil.which("ffmpeg")


@pytest.fixture
def storage(tmp_path):
    return Storage(env={"HOME": str(tmp_path), "XDG_RUNTIME_DIR": str(tmp_path)})


def test_brand_assets_and_settings_title(qt_app, tmp_path):
    assert (APP_NAME, APP_VERSION) == ("KuroCapture", "0.1.6-beta.1")
    for path in (ICON_PATH, TRAY_ICON_PATH):
        for size in (16, 24, 32):
            img = QImage(str(path.with_name(f"{path.stem}-{size}.png")))
            assert img.width() == img.height() == size
            assert img.pixelColor(0, 0).alpha() == 0
            assert sum(img.pixelColor(x, y).alpha() >= 128 for x in range(size) for y in range(size)) > size
    assert not app_icon().isNull()
    window = SettingsWindow(PreferencesStore(tmp_path/"settings.json"))
    assert window.windowTitle() == APP_NAME
    window.shutdown()


def test_notices_modes_dedup_and_fallback():
    sent = []
    notices = Notices(lambda *args: sent.append(args), available=lambda: True)
    assert not notices.publish("copy", "copied")
    assert not notices.publish("save", "saved")
    assert notices.publish("error", "warning", True)
    assert notices.publish("error", "warning", True)
    assert len(sent) == 1
    notices.level = "simple"
    assert notices.publish("save", "saved")
    assert not notices.publish("pin", "pinned")
    notices.level = "full"
    assert notices.publish("copy", "copied")
    assert len(sent) == 3 and all(args[0] == APP_NAME for args in sent)
    notices.available = lambda: False
    assert not notices.publish("error", "warning", True)


@pytest.mark.parametrize("scale", [1, 1.25])
def test_inline_reedit_styles_selection_and_layers(qt_app, scale):
    bounds = PixelRect(0, 0, 1000, 750)
    pixels = np.full((750, 1000, 3), (30, 70, 95), dtype=np.uint8)
    pixels.setflags(write=False)
    mapping = DisplayMapping(LogicalRect(0, 0, 1000/scale, 750/scale), bounds, scale)
    view = EditorOverlay(FrozenFrame(bounds, pixels, CaptureTopology(bounds, ())), mapping, ())
    view.show()
    try:
        selected = PixelRect(53, 49, 844, 618)
        view.selection.pick(selected)
        view.sync_selection()
        view.set_tool("text")
        QTest.mouseClick(view, LEFT, pos=QPoint(144, 135))
        frame = view._dialog
        assert frame.isVisible() and selected.left <= frame.pixel_origin()[0] < selected.right
        plain = view.composed()
        QTest.keyClicks(frame.edit, "English")
        QTest.keyClick(frame.edit, Qt.Key.Key_Return)
        qt_app.sendEvent(frame.edit, QInputMethodEvent("にほん", []))
        QTest.keyClick(frame.edit, Qt.Key.Key_Return, CTRL)
        assert not view.document.items and view._dialog is frame
        commit = QInputMethodEvent()
        commit.setCommitString("屏幕・日本語")
        qt_app.sendEvent(frame.edit, commit)
        view.toolbar.swatches["#24b880"].click()
        view.toolbar.bold.setChecked(True)
        assert frame.style.color == "#24b880" and frame.style.bold
        assert view.composed() == plain
        start = frame.pixel_origin()
        QTest.mousePress(frame, LEFT, pos=QPoint(2, 2))
        QTest.mouseMove(frame, QPoint(27, 24))
        QTest.mouseRelease(frame, LEFT, pos=QPoint(2, 2))
        target = frame.pixel_origin()
        assert target[0] > start[0] and target[1] > start[1]
        QTest.keyClick(frame.edit, Qt.Key.Key_Return, CTRL)
        first = view.document.items[0]
        assert first.points == (target,) and first.text == "English\n屏幕・日本語"
        assert view.composed() != plain
        assert view.composed().pixelColor(0, 0) == QColor("#5f461e")
        view.set_tool("object")
        local = QPoint(round(target[0]/scale)+2, round(target[1]/scale)+2)
        QTest.mouseDClick(view, LEFT, pos=local)
        edit = view._dialog.edit
        edit.selectAll()
        QTest.keyClick(edit, Qt.Key.Key_C, CTRL)
        assert qt_app.clipboard().text() == first.text
        edit.moveCursor(edit.textCursor().MoveOperation.End)
        QTest.keyClick(edit, Qt.Key.Key_V, CTRL)
        assert edit.toPlainText() == first.text*2
        QTest.keyClick(edit, Qt.Key.Key_Z, CTRL)
        assert edit.toPlainText() == first.text
        QTest.keyClick(edit, Qt.Key.Key_Escape)
        assert view.document.items == (first,) and view._dialog is None
        view.undo()
        assert not view.document.items
        view.redo()
        assert view.document.items == (first,)
    finally:
        view.dispose()


def test_palette_pick_and_tool_defaults_are_independent(qt_app):
    bounds = PixelRect(0, 0, 800, 600)
    pixels = np.full((600, 800, 3), (51, 22, 126), np.uint8)
    pixels.setflags(write=False)
    view = EditorOverlay(FrozenFrame(bounds, pixels, CaptureTopology(bounds, ())),
                         DisplayMapping(LogicalRect(0, 0, 800, 600), bounds, 1), ())
    view.show()
    view.selection.pick(PixelRect(40, 50, 730, 490))
    view.sync_selection()
    try:
        view.set_tool("pen")
        bar = view.toolbar
        bar.swatches["#24b880"].click()
        bar.line_width.setValue(19)
        for action, pt in ((QTest.mousePress, (100, 100)), (QTest.mouseRelease, (160, 150))):
            action(view, LEFT, pos=QPoint(*pt))
        old = view.document.items[0]
        bar.hex.setText("#ABCDEF")
        bar._color_input(bar.hex.text())
        assert bar.style().color == "#abcdef"
        view.begin_color_pick()
        QTest.mouseClick(view, LEFT, pos=QPoint(110, 110))
        assert bar.style().color == "#7e1633"
        view.set_tool("rect")
        assert bar.style().width != 19
        view.set_tool("pen")
        assert (bar.style().color, bar.style().width) == ("#7e1633", 19)
        assert view.document.items == (old,) and old.style.color == "#24b880"
    finally:
        view.dispose()


def test_delay_validation_cancel_lock_and_freeze_order(qt_app, monkeypatch):
    for wire in ("delay", "delay:3", "delay:5", "delay:10", "delay:120", "cancel-delay"):
        assert parse_command((wire + "\n").encode()) == wire
    for wire in ("delay:0", "delay:121", "delay:+3", "delay:03", "delay:-3", "delay:true"):
        with pytest.raises(ValueError):
            parse_command((wire + "\n").encode())
    capture = CaptureController(qt_app)
    calls = []
    monkeypatch.setattr(capture, "_submit", lambda token: calls.append((token, capture.state)))
    try:
        for seconds in (3, 5, 10, 120):
            assert capture.schedule_delay(seconds) and capture.delay_pending
            assert 0 < capture._delay.remainingTime() <= seconds*1000
            assert not capture.schedule_delay(3)
            capture.cancel_delay()
            assert capture.state == State.IDLE and not capture._delay.isActive()
        capture.lock_check = lambda: True
        capture.schedule_delay(1)
        capture._delay_elapsed()
        assert not calls and capture.state == State.IDLE
        capture.lock_check = lambda: False
        capture.schedule_delay(1)
        capture._delay_elapsed()
        assert len(calls) == 1 and calls[0][1] == State.ACQUIRING
    finally:
        capture.close(wait=True)


def test_autostart_ownership_isolation(tmp_path):
    env = {"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path/"配置 空格")}
    path = autostart_path(env)
    path.parent.mkdir(parents=True)
    foreign = path.with_name("kapture.desktop")
    foreign.write_text("untouched")
    path.write_text("not managed")
    for enabled in (False, True):
        with pytest.raises(OSError):
            set_autostart(env, enabled)
    path.unlink()
    path.symlink_to(foreign)
    with pytest.raises(OSError):
        set_autostart(env, False)
    path.unlink()
    set_autostart(env, True)
    assert "Name=KuroCapture" in path.read_text() and "-m kurocapture background" in path.read_text()
    assert MARKER in path.read_text()
    set_autostart(env, True)
    set_autostart(env, False)
    assert not path.exists()
    assert foreign.read_text() == "untouched"


def test_autostart_changes_only_on_settings_save(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = autostart_path(os.environ)
    store = PreferencesStore(tmp_path/"settings.json")
    window = SettingsWindow(store)
    try:
        window.controls["autostart"].setChecked(True)
        assert not path.exists()
        window.save()
        assert store.current.autostart and path.exists()
        if validator := shutil.which("desktop-file-validate"):
            subprocess.run([validator, path], check=True, capture_output=True)
        window.controls["autostart"].setChecked(False)
        assert path.exists()
        window.save()
        assert not store.current.autostart and not path.exists()
    finally:
        window.shutdown()


def test_storage_mount_loss_lease_cleanup_and_foreign_paths(storage, tmp_path):
    mount = tmp_path/"移动磁盘 工作"
    mount.mkdir()
    prefs = replace(Preferences(), cache_directory=str(mount), save_directory=str(mount))
    work = storage.path("cache", prefs)
    lease = storage.create_job(prefs)
    frame = lease.path/"frame-00000.png"
    frame.write_bytes(b"sample")
    unrelated = mount/"formal.png"
    unrelated.write_bytes(b"untouched")
    (work/"foreign.txt").write_text("untouched")
    assert storage.usage("cache", prefs).bytes == 6
    assert storage.prune("cache", prefs, clear=True).bytes == 0 and frame.exists()
    lease.close()
    assert not frame.exists()
    malformed = storage.create_job(prefs)
    link = malformed.path/"result.gif"
    link.symlink_to(unrelated)
    malformed.close()
    assert storage.prune("cache", prefs, clear=True).bytes == 0
    assert link.is_symlink() and (work/"foreign.txt").exists()
    assert unrelated.read_bytes() == b"untouched"
    missing = replace(prefs, cache_directory=str(tmp_path/"unmounted"))
    with pytest.raises(OSError, match="目录不可用"):
        storage.create_job(missing)
    assert not Path(missing.cache_directory).exists()
    if os.getuid() != 0:
        mount.chmod(0o500)
        try:
            with pytest.raises(OSError, match="不可写"):
                available_directory(mount)
        finally:
            mount.chmod(0o700)


def test_backups_config_limits_restore_and_save_paths(storage, tmp_path):
    directory = tmp_path/"目标 空格"
    directory.mkdir()
    last = tmp_path/"手动"
    last.mkdir()
    prefs = replace(Preferences(), save_directory=str(directory), backup_directory=str(directory),
                    remember_save_directory=True, backup_count=1, annotation_color="#abcdef")
    first = storage.backup_settings(prefs)
    latest = storage.backup_settings(replace(prefs, gif_fps=15))
    assert latest.exists() and not first.exists()
    assert storage.read_backup(prefs, latest).gif_fps == 15
    with pytest.raises(ValueError):
        storage.read_backup(prefs, directory/latest.name)
    storage.record_save(last)
    img = QImage(8, 8, QImage.Format.Format_RGB32)
    img.fill(QColor("blue"))
    assert storage.last_save(prefs) == last
    assert quick_save(img, preferences=prefs).parent == directory
    assert not list(last.iterdir())
    with pytest.raises(OSError):
        quick_save(img, preferences=replace(prefs, save_directory=str(directory/"missing")))


@pytest.mark.parametrize("enabled", [False, True])
def test_clipboard_backup_opt_in_uses_only_composed_pixels(qt_app, storage, enabled):
    from kurocapture.annotation.document import Annotation, Style

    controller = CaptureController(qt_app)
    prefs = replace(Preferences(), backup_screenshots=enabled)
    controller.storage = storage
    controller._session_preferences = prefs
    bounds = PixelRect(0, 0, 800, 600)
    pixels = np.full((600, 800, 3), 255, np.uint8)
    pixels.setflags(write=False)
    topology = CaptureTopology(bounds, ())
    controller.frame = FrozenFrame(bounds, pixels, topology)
    topology_layout = DisplayMapping(LogicalRect(0, 0, 800, 600), bounds, 1)
    view = controller.make_overlay(topology_layout, ())
    controller._connect_editor(view)
    view.selection.pick(PixelRect(40, 40, 500, 300))
    view.document.add(Annotation("solid", ((50, 50), (100, 100)), Style(color="#000000")))
    controller.state = State.EDITING
    try:
        controller._output(view, "copy")
        assert qt_app.clipboard().image().pixelColor(15, 15) == QColor("black")
        assert storage.usage("cache", prefs).files == 0
        assert storage.usage("backup", prefs).files == int(enabled)
        if enabled:
            result = QImage(str(next(storage.path("backup", prefs).glob("*.png"))))
            assert result.pixelColor(15, 15) == QColor("black")
    finally:
        controller.close(wait=True)


def test_dead_gif_lease_recovers_after_sigkill(tmp_path, storage):
    script = """
import sys, time
from kurocapture.services.storage import Storage
from kurocapture.preferences import Preferences
s = Storage(env={"HOME": sys.argv[1], "XDG_RUNTIME_DIR": sys.argv[1]})
job = s.create_job(Preferences())
(job.path/"frame-00000.png").write_bytes(b"fake png")
print(job.path, flush=True)
time.sleep(30)
"""
    with subprocess.Popen([sys.executable, "-c", script, str(tmp_path)], stdout=subprocess.PIPE,
                          text=True) as child:
        path = Path(child.stdout.readline().strip())
        try:
            assert path.is_dir()
            assert storage.prune("cache", Preferences(), clear=True).files == 0
        finally:
            child.send_signal(signal.SIGKILL)
            child.wait(timeout=3)
    assert storage.prune("cache", Preferences(), clear=True).files == 1
    assert not path.exists()


def test_gif_cumulative_clock_preserves_missed_frames():
    assert frame_delays([.003, .099, .411, .461], .494) == [10, 31, 5, 3]
    assert frame_delays([0, .1], .101) == [10, 2]


@pytest.mark.skipif(not FFMPEG or not shutil.which("ffprobe"), reason="requires system FFmpeg")
def test_gif_record_pause_resume_encode_read_and_cleanup(storage):
    prefs = replace(Preferences(), gif_fps=12)
    observations = []
    job = GifJob(storage, prefs, ffmpeg=FFMPEG, measured=lambda *args: observations.append(args))

    def grab():
        return np.full((72, 128, 3), (len(observations)*10 % 240, 20, 200), np.uint8)

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(job.run, grab)
        try:
            assert job.status().state == "ready" and not future.done()
            job.request("start")
            sleep(.30)
            job.request("pause")
            elapsed = job.status().seconds
            sleep(.28)
            assert job.status().seconds == elapsed
            job.request("resume")
            sleep(.20)
            job.request("finish")
            result = future.result(timeout=12)
            try:
                meta = json.loads(subprocess.check_output(
                    ["ffprobe", "-v", "error", "-show_entries", "stream=width,height,duration,nb_frames",
                     "-of", "json", str(result.path)]))["streams"][0]
                assert (meta["width"], meta["height"]) == (128, 72)
                assert 4 <= int(meta["nb_frames"]) == result.frames <= 9
                assert abs(float(meta["duration"])-result.seconds) < .011
                assert .43 <= result.seconds <= .65
                assert storage.prune("cache", prefs, clear=True).files == 0
            finally:
                result.close()
            assert storage.usage("cache", prefs).files == 0
        finally:
            job.request("cancel")


@pytest.mark.parametrize("mode", ["cancel", "encode_failure", "no_space", "deadline"])
def test_gif_shutdown_and_failure_never_retains_partial_files(storage, monkeypatch, mode):
    from kurocapture.capture import gif_job

    job = GifJob(storage, Preferences(), ffmpeg="/bin/false" if mode == "encode_failure" else "/bin/sleep")
    if mode == "no_space":
        monkeypatch.setattr(gif_job, "available_directory", lambda *_a, **_kw: (_ for _ in ()).throw(
            OSError("磁盘空间不足")))
    if mode == "deadline":
        monkeypatch.setattr(gif_job, "ENCODE_TIMEOUT", -1)
    grabbed = np.full((64, 64, 3), 0, np.uint8)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(job.run, lambda: grabbed)
        job.request("start")
        sleep(.20)
        job.request("cancel" if mode == "cancel" else "finish")
        if mode == "cancel":
            assert future.result(timeout=2) is None
        else:
            with pytest.raises((OSError, RuntimeError)):
                future.result(timeout=3)
    assert storage.usage("cache", Preferences()).files == 0


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires private X11")
@pytest.mark.parametrize("scale", ["1", "1.25"])
@pytest.mark.parametrize("language", ["zh_CN", "en"])
def test_native_delay_menu_text_and_gif(scale, language):
    probe = Path(__file__).with_name("v015_native_probe.py")
    env = {**os.environ, "QT_SCALE_FACTOR": scale, "KUROCAPTURE_TEST_UI_LANGUAGE": language}
    report = subprocess.run([sys.executable, str(probe)], env=env,
                            capture_output=True, text=True, timeout=25)
    assert report.returncode == 0, report.stdout + report.stderr
