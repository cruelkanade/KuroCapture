import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from select import select
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import pytest

from kurocapture.config import AppPaths
from kurocapture.ipc import InstanceLock, instance_paths, parse_command
from kurocapture.platform.x11 import session_key


@pytest.fixture
def desktop():
    # Keep AF_UNIX paths short and isolate both Qt and desktop state.
    with TemporaryDirectory(prefix="sc-test-", dir="/tmp") as name:
        root = Path(name)
        runtime = root / "run"
        runtime.mkdir(mode=0o700)
        env = {
            **os.environ,
            "HOME": name,
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_CACHE_HOME": str(root / "cache"),
            "XDG_STATE_HOME": str(root / "state"),
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_RUNTIME_DIR": str(runtime),
            "TMPDIR": name,
            "XDG_SESSION_TYPE": "x11",
            "QT_QPA_PLATFORM": "offscreen",
            "DISPLAY": ":77",
        }
        yield root, env


@pytest.fixture
def spawn(desktop):
    processes = []

    def launch(*args, code=None):
        entry = ["-m", "kurocapture", "--foreground"] if code is None else ["-c", code]
        proc = subprocess.Popen(
            [sys.executable, *entry, *args],
            env=desktop[1],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        processes.append(proc)
        return proc

    yield launch
    for proc in processes:
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=5)


def run_cli(env, *args):
    return subprocess.run(
        [sys.executable, "-m", "kurocapture", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=6,
        check=False,
    )


def wait_for_instance(env):
    deadline = monotonic() + 6
    while monotonic() < deadline:
        result = run_cli(env, "status")
        if result.returncode == 0:
            return
        sleep(0.05)
    pytest.fail(f"Instance never became ready: {result.stderr}")


def endpoint_for(env):
    return instance_paths(AppPaths.from_environment(env).runtime, session_key(env))[1]


@pytest.mark.parametrize(("payload", "command"), [
    (b"show\n", "show"), (b"status\n", "status"),
    (b"background\n", "background"), (b"quit\n", "quit"),
    (b"capture\n", "capture"),
    (b"pin-clipboard\n", "pin-clipboard"),
])
def test_allowed_commands(payload, command):
    assert parse_command(payload) == command


@pytest.mark.parametrize("command", ["long-capture", "restore-last", "recapture-last", "hotkey-restore-last",
                                    "restore-pin", "enable-pin-input", "clear-last", "clear-pins"])
def test_v014_command_frames(command):
    assert parse_command(f"{command}\n".encode()) == command


def test_screen_lock_rejects_all_capture_entry_points(desktop, spawn):
    _, env = desktop
    process = spawn(code="""
from PySide6.QtCore import QObject, Signal
from kurocapture import app
from kurocapture.cli import main
class Locked(QObject):
    locked = Signal()
    def is_locked(self):
        return True
    def shutdown(self):
        pass
app.ScreenLock = Locked
raise SystemExit(main(["--foreground", "background"]))
""")
    wait_for_instance(env)
    for action in ("capture", "long-capture", "restore-last", "recapture-last"):
        result = run_cli(env, action)
        assert result.returncode == 1 and "screen-locked" in result.stderr
    assert run_cli(env, "quit").returncode == 0
    assert process.wait(timeout=5) == 0


@pytest.mark.parametrize(
    "payload", [b"", b"show", b"show \n", b"scroll\n", b"show\x00\n", b"\xff\n", b"show\nstatus\n"]
)
def test_invalid_commands(payload):
    with pytest.raises(ValueError, match="invalid-command"):
        parse_command(payload)


@pytest.mark.parametrize("command", ["status", "quit"])
def test_query_and_quit_do_not_create_directories_or_launch(desktop, command):
    _, env = desktop
    result = run_cli(env, command)
    assert result.returncode == 1
    assert "未找到" in result.stderr
    paths = AppPaths.from_environment(env)
    assert not any(path.exists() for path in (paths.config, paths.cache, paths.state, paths.runtime))


def test_concurrent_launch_reuses_primary(desktop, spawn):
    _, env = desktop
    processes = [spawn(), spawn("show")]
    wait_for_instance(env)
    deadline = monotonic() + 5
    while all(proc.poll() is None for proc in processes) and monotonic() < deadline:
        sleep(0.05)
    primary = [proc for proc in processes if proc.poll() is None]
    secondary = [proc for proc in processes if proc.poll() is not None]
    assert len(primary) == len(secondary) == 1
    output, errors = secondary[0].communicate(timeout=1)
    assert secondary[0].returncode == 0, errors
    assert "已接收显示请求" in output or "已在后台运行" in output
    assert run_cli(env, "status").returncode == 0


def test_async_framing_errors_and_timeout(desktop, spawn):
    _, env = desktop
    spawn()
    wait_for_instance(env)
    endpoint = os.fspath(endpoint_for(env))
    with socket.socket(socket.AF_UNIX) as delayed:
        delayed.settimeout(4)
        delayed.connect(endpoint)
        delayed.sendall(b"sho")
        assert run_cli(env, "status").returncode == 0
        delayed.sendall(b"w\n")
        with delayed.makefile("rb") as stream:
            assert stream.readline() == b"ok\n"
    for message, reply in [
        (b"scroll\n", b"error invalid-command\n"),
        (b"x" * 65, b"error message-too-long\n"),
        (b"st", b"error timeout\n"),
    ]:
        with socket.socket(socket.AF_UNIX) as peer:
            peer.settimeout(4)
            peer.connect(endpoint)
            peer.sendall(message)
            with peer.makefile("rb") as stream:
                assert stream.readline() == reply


def test_recover_stale_socket_after_process_death(desktop, spawn):
    _, env = desktop
    original = spawn()
    wait_for_instance(env)
    endpoint = endpoint_for(env)
    original.kill()
    original.wait(timeout=5)
    assert endpoint.is_socket()
    assert run_cli(env, "status").returncode == 1
    replacement = spawn()
    wait_for_instance(env)
    assert replacement.poll() is None


def test_background_does_not_build_a_window_and_quit_releases_instance(desktop, spawn):
    _, env = desktop
    process = spawn(code="""
from kurocapture import app
from kurocapture.cli import main

def unexpected_window():
    raise AssertionError("Background startup created a window")

app.MainWindow = unexpected_window
raise SystemExit(main(["--foreground", "background"]))
""")
    wait_for_instance(env)
    result = run_cli(env, "background")
    assert result.returncode == 0, result.stderr
    assert "已在后台运行" in result.stdout
    result = run_cli(env, "quit")
    assert result.returncode == 0, result.stderr
    assert "已接收退出请求" in result.stdout
    assert process.wait(timeout=5) == 0
    assert not endpoint_for(env).exists()
    replacement = spawn()
    wait_for_instance(env)
    assert replacement.poll() is None


def test_delay_ipc_validates_repetition_cancels_and_quits(desktop, spawn):
    _, env = desktop
    process = spawn()
    wait_for_instance(env)
    assert run_cli(env, "delay", "--seconds", "0").returncode == 2
    assert run_cli(env, "delay", "--seconds", "30").returncode == 0
    for action in ("capture", "delay"):
        repeated = run_cli(env, action)
        assert repeated.returncode == 1 and "busy" in repeated.stderr
    assert run_cli(env, "cancel-delay").returncode == 0
    assert run_cli(env, "delay", "--seconds", "60").returncode == 0
    assert run_cli(env, "quit").returncode == 0
    assert process.wait(timeout=5) == 0
    assert not endpoint_for(env).exists()


@pytest.mark.parametrize("kind", ["file", "symlink", "listening-socket"])
def test_startup_preserves_unexpected_endpoint(desktop, kind):
    root, env = desktop
    endpoint = endpoint_for(env)
    endpoint.parent.mkdir(mode=0o700)
    target = root / "sentinel"
    target.write_text("untouched")
    with socket.socket(socket.AF_UNIX) as other:
        if kind == "file":
            endpoint.write_text("untouched")
        elif kind == "symlink":
            endpoint.symlink_to(target)
        else:
            other.bind(os.fspath(endpoint))
            other.listen()
        before = endpoint.lstat()
        assert run_cli(env, "show").returncode == 1
        assert endpoint.lstat().st_ino == before.st_ino
        assert target.read_text() == "untouched"


def test_lock_rejects_symlinks(tmp_path):
    target = tmp_path / "other.lock"
    target.touch(mode=0o600)
    link = tmp_path / "instance.lock"
    link.symlink_to(target)
    with pytest.raises(OSError):
        InstanceLock(link)
    assert target.read_bytes() == b""


def test_kapture_paths_are_never_used(desktop, spawn):
    root, env = desktop
    config = root / "config/ScrollShot/ScrollShot.conf"
    launcher = root / "data/applications/kapture.desktop"
    for path in (config, launcher):
        path.parent.mkdir(parents=True)
        path.write_text("Kapture sentinel")
    legacy = root / "scrollshot-single-instance"
    with socket.socket(socket.AF_UNIX) as old_server:
        old_server.bind(os.fspath(legacy))
        old_server.listen()
        old_server.setblocking(False)
        inode = legacy.lstat().st_ino
        spawn()
        wait_for_instance(env)
        assert run_cli(env, "show").returncode == 0
        assert legacy.lstat().st_ino == inode
        with pytest.raises(BlockingIOError):
            old_server.accept()
    assert config.read_text() == launcher.read_text() == "Kapture sentinel"
    assert list(launcher.parent.iterdir()) == [launcher]


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires an X11 desktop")
def test_real_xcb_window_and_secondary_invocation(desktop, spawn):
    _, env = desktop
    assert shutil.which("xprop"), "xprop is needed to verify the mapped X11 window"
    env["DISPLAY"] = os.environ["DISPLAY"]
    env["XAUTHORITY"] = os.environ.get("XAUTHORITY") or str(Path.home() / ".Xauthority")
    del env["QT_QPA_PLATFORM"]
    process = spawn(code="""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from kurocapture.app import MainWindow
from kurocapture.cli import main

present_window = MainWindow.present

def present(window):
    present_window(window)
    if getattr(window, "seen_by_test", False):
        def close_window():
            window.close()
            print("window closed", flush=True)
        QTimer.singleShot(100, close_window)
    else:
        window.seen_by_test = True
        assert QApplication.platformName() == "xcb"
        assert window.isVisible()
        print(hex(window.winId()), flush=True)

MainWindow.present = present
raise SystemExit(main(["--foreground", "background"]))
""")
    wait_for_instance(env)
    assert not select([process.stdout], [], [], 0.15)[0]
    result = run_cli(env, "show")
    assert result.returncode == 0, result.stderr
    window_id = process.stdout.readline().strip()
    assert window_id.startswith("0x")
    window = subprocess.run(
        ["xprop", "-id", window_id, "_NET_WM_PID", "WM_CLASS", "_NET_WM_NAME"],
        env=env,
        capture_output=True,
        text=True,
        timeout=4,
        check=True,
    )
    assert f"= {process.pid}" in window.stdout
    assert '"kurocapture"' in window.stdout
    assert any(line.endswith('= "KuroCapture"') for line in window.stdout.splitlines()
               if line.startswith("_NET_WM_NAME"))
    result = run_cli(env, "show")
    assert result.returncode == 0, result.stderr
    assert "已接收显示请求" in result.stdout
    assert process.stdout.readline().strip() == "window closed"
    assert run_cli(env, "status").returncode == 0
    result = run_cli(env, "quit")
    assert result.returncode == 0, result.stderr
    assert process.wait(timeout=5) == 0
    assert not endpoint_for(env).exists()


@pytest.mark.skipif(os.environ.get("KUROCAPTURE_TEST_X11") != "1", reason="requires X11")
def test_cold_capture_repeat_suppresses_show_and_quit_cleans_up(desktop, spawn):
    _, env = desktop
    env["DISPLAY"] = os.environ["DISPLAY"]
    env["XAUTHORITY"] = os.environ.get("XAUTHORITY") or str(Path.home() / ".Xauthority")
    del env["QT_QPA_PLATFORM"]
    process = spawn(code="""
from kurocapture import app
from kurocapture.capture.controller import CaptureController, State
from kurocapture.cli import main

class ObservedController(CaptureController):
    def _painted(self, started):
        super()._painted(started)
        print("overlay visible", flush=True)

    def start(self):
        accepted = super().start()
        print("started" if accepted else "busy", flush=True)
        return accepted

    def close(self, *, wait=False):
        assert wait
        super().close(wait=wait)
        assert not self.overlays and self.state in (State.IDLE, State.CLEANUP)
        print("clean", flush=True)

def invalid_show():
    raise AssertionError("show interrupted the capture")

app.CaptureController = ObservedController
app.MainWindow = invalid_show
raise SystemExit(main(["--foreground", "capture"]))
""")
    wait_for_instance(env)
    assert select([process.stdout], [], [], 5)[0]
    assert process.stdout.readline().strip() == "started"
    assert process.stdout.readline().strip() == "overlay visible"
    assert run_cli(env, "capture").returncode == 0
    assert process.stdout.readline().strip() == "busy"
    assert run_cli(env, "show").returncode == 0
    assert run_cli(env, "quit").returncode == 0
    assert process.wait(timeout=5) == 0
    assert process.stdout.readline().strip() == "clean"
    assert not endpoint_for(env).exists()
