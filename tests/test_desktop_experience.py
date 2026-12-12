import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from time import monotonic, sleep
import os
import pty
import signal
import subprocess
import sys

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from kurocapture.desktop_entry import register_desktop
from kurocapture import launcher
from kurocapture.platform import shortcuts
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.ui.settings import SettingsWindow
from kurocapture.ui.tray import AppTray
from kurocapture.transport import InstanceUnavailable
from test_ipc import desktop, endpoint_for, run_cli


def test_settings_validation_migration_atomic_write_and_reset(qt_app, tmp_path, monkeypatch):
    file = tmp_path / "settings.json"
    store = PreferencesStore(file)
    assert store.current == Preferences()
    file.write_text('{"theme":"dark","border_color":"#FF5511","mosaic_block":-1}', encoding="utf-8")
    store.reload()
    assert store.current.theme == "dark"
    assert store.current.border_color == "#ff5511" and store.current.mosaic_block == 10
    assert "默认值" in store.warning
    valid = asdict(replace(store.current, brush_diameter=90, save_directory=str(tmp_path / "output")))
    store.save(valid)
    old = file.read_bytes()
    assert json.loads(old)["schema"] == 3
    assert file.stat().st_mode & 0o777 == 0o600
    for changes in ({"border_color": "bad"}, {"handles": 1}, {"save_directory": "relative"},
                    {"key_save": Preferences().key_copy}, {"key_copy": "Shift+Left"},
                    {"brush_diameter": 1000}):
        with pytest.raises(ValueError):
            store.save({**valid, **changes})
        assert file.read_bytes() == old
    real = os.replace

    def fail(_source, _dest):
        raise OSError("injected replacement error")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        store.save(asdict(Preferences()))
    assert file.read_bytes() == old and list(tmp_path.iterdir()) == [file]
    monkeypatch.setattr(os, "replace", real)
    file.write_text("invalid", encoding="utf-8")
    store.reload()
    assert store.current == Preferences() and "读取失败" in store.warning
    store.save(asdict(Preferences()))
    assert PreferencesStore(file).current == Preferences()


def test_settings_preview_save_close_reopen(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr("kurocapture.ui.settings.tray_status", lambda: "测试宿主")
    store = PreferencesStore(tmp_path / "settings.json")
    window = SettingsWindow(store)
    assert len(window.controls) == len(asdict(Preferences()))
    window.present()
    window.nav.setCurrentRow(2)
    window.controls["border_color"].setText("#a13670")
    window.controls["border_width"].setValue(5)
    assert window.preview.values["border_color"] == "#a13670"
    assert window.preview.values["border_width"] == 5
    window.save()
    assert store.current.border_width == 5
    window.close()
    assert not window.isVisible()
    window.present(about=True)
    assert window.isVisible() and window.nav.currentRow() == window.nav.count() - 1
    assert window.stack.currentWidget().isAncestorOf(window.logo)
    window.restore_defaults()
    window.save()
    assert store.current == Preferences()
    window.shutdown()


def test_tray_menu_routes_actions_to_owner(qt_app):
    requests = []
    tray = AppTray(qt_app, requests.append)
    assert not tray.icon.icon().isNull()
    assert tray.icon.isVisible()
    def trigger(menu):
        for action in menu.actions():
            if action.menu():
                trigger(action.menu())
            elif action.objectName():
                action.trigger()
    trigger(tray.menu)
    assert requests == ["capture", "restore-last", "delay:3", "delay:5", "delay:10", "cancel-delay",
                        "recapture-last", "pin-clipboard", "restore-pin", "enable-pin-input",
                        "toggle-hotkeys", "show", "restart", "quit"]
    tray.close()
    assert not tray.icon.isVisible()
    QTest.qWait(8)


def test_gnome_conflict_inventory_reads_bindings_only(monkeypatch, qt_app):
    commands = []
    custom = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"

    def read(args):
        commands.append(args)
        if args[-1] == "custom-keybindings":
            return f"['{custom}']"
        if args[-1] == "binding":
            return "'<Primary>j'"
        return f"{args[-1]} launch ['<Super><Shift>m', 'Print', '<Bogus>k']"

    monkeypatch.setattr(shortcuts, "_command", read)
    assert shortcuts.system_bindings() == {"Ctrl+J", "Meta+Shift+M"}
    assert not any("command" in invocation for invocation in commands)
    assert all(invocation[0] in ("get", "list-recursively") for invocation in commands)


def test_desktop_registration_is_explicit_and_namespaced(tmp_path):
    env = {"HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "data")}
    area = tmp_path / "data/applications"
    area.mkdir(parents=True)
    sentinel = area / "kapture.desktop"
    sentinel.write_text("unrelated", encoding="utf-8")
    ours = register_desktop(env)
    assert ours == area / "kurocapture.desktop"
    text = ours.read_text()
    assert "Terminal=false" in text and "-m kurocapture show" in text
    assert "Actions=Capture;PinClipboard;" in text and "kurocapture.svg" in text
    assert register_desktop(env).read_text() == text
    assert sentinel.read_text() == "unrelated"
    ours.write_text("foreign", encoding="utf-8")
    with pytest.raises(OSError):
        register_desktop(env)
    assert ours.read_text() == "foreign"


def _pid(endpoint):
    import socket
    import struct

    with socket.socket(socket.AF_UNIX) as connection:
        connection.connect(os.fspath(endpoint))
        return struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]


def wait_gone(path):
    deadline = monotonic() + 5
    while path.exists() and monotonic() < deadline:
        sleep(0.02)
    assert not path.exists()


def test_detached_multi_launch_does_not_hold_pipes(desktop):
    _, env = desktop
    endpoint = endpoint_for(env)
    try:
        started = monotonic()
        with ThreadPoolExecutor(max_workers=4) as pool:
            clients = list(pool.map(lambda _: run_cli(env, "background"), range(4)))
        assert all(client.returncode == 0 for client in clients), [c.stderr for c in clients]
        assert monotonic() - started < 5
        pid = _pid(endpoint)
        assert _pid(endpoint) == pid == os.getsid(pid)
        assert (Path(f"/proc/{pid}/fd/0").readlink()) == Path("/dev/null")
        assert run_cli(env, "status").returncode == 0
    finally:
        if endpoint.is_socket():
            run_cli(env, "quit")
            wait_gone(endpoint)


def test_terminal_hangup_does_not_end_primary(desktop):
    _, env = desktop
    endpoint = endpoint_for(env)
    master, slave = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, "-c", """
import fcntl, os, sys, termios
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
from kurocapture.cli import main
raise SystemExit(main(["background"]))
"""], env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
    )
    os.close(slave)
    try:
        assert process.wait(timeout=6) == 0
        pid = _pid(endpoint)
        os.close(master)
        master = None
        assert run_cli(env, "status").returncode == 0 and _pid(endpoint) == pid
    finally:
        if master is not None:
            os.close(master)
        if process.poll() is None:
            process.kill()
            process.wait()
        if endpoint.is_socket():
            run_cli(env, "quit")
            wait_gone(endpoint)


def test_bad_backend_reports_failure_unlocks_and_recovers(desktop):
    _, env = desktop
    invalid = run_cli({**env, "QT_QPA_PLATFORM": "missing-kurocapture-plugin"}, "background")
    assert invalid.returncode != 0 and "--foreground" in invalid.stderr
    endpoint = endpoint_for(env)
    assert not endpoint.exists()
    assert run_cli(env, "background").returncode == 0
    os.kill(_pid(endpoint), signal.SIGKILL)
    assert run_cli(env, "background").returncode == 0
    try:
        assert run_cli(env, "status").returncode == 0
    finally:
        run_cli(env, "quit")
        wait_gone(endpoint)


def test_cold_start_timeout_stops_only_its_child(tmp_path, monkeypatch):
    env = {"HOME": str(tmp_path), "XDG_RUNTIME_DIR": str(tmp_path), "DISPLAY": ":1"}
    ticks = iter((0, launcher.STARTUP_TIMEOUT + 1))
    processes = []

    class HungProcess:
        def __init__(self, _args, **kwargs):
            assert kwargs["start_new_session"] and len(kwargs["pass_fds"]) == 1
            processes.append(self)
            self.returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -signal.SIGTERM

        def wait(self, *, timeout):
            return self.returncode

    def unavailable(*_args):
        raise InstanceUnavailable

    monkeypatch.setattr(launcher, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(launcher.subprocess, "Popen", HungProcess)
    monkeypatch.setattr(launcher, "send_command", unavailable)
    with pytest.raises(TimeoutError, match="超时"):
        launcher.dispatch("background", env)
    assert len(processes) == 1 and processes[0].returncode == -signal.SIGTERM


def test_quit_followed_by_concurrent_relaunch(desktop):
    _, env = desktop
    endpoint = endpoint_for(env)
    try:
        assert run_cli(env, "background").returncode == 0
        old = _pid(endpoint)
        assert run_cli(env, "quit").returncode == 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: run_cli(env, "background"), range(2)))
        # A request reaching a still-draining endpoint can explicitly fail.
        assert all(result.returncode == 0 or "shutting-down" in result.stderr for result in results)
        assert run_cli(env, "background").returncode == 0
        assert _pid(endpoint) != old and run_cli(env, "status").returncode == 0
    finally:
        if endpoint.is_socket():
            run_cli(env, "quit")
            wait_gone(endpoint)
