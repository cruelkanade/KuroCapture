"""Verify restart and migration without changing the host's session."""

import ast
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from time import monotonic, sleep

import pytest

from kurocapture.config import AppPaths
from kurocapture.desktop_entry import LEGACY_MARKER, MARKER, autostart_path
from kurocapture.identity import LEGACY_ID
from kurocapture.migration import PROFILE_MARKER, migrate_profile, transfer_integration
from kurocapture.platform import shortcuts
from kurocapture.platform.x11 import session_key
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.services.hotkeys import ShortcutRegistry
from kurocapture.services.ocr_config import ApiProfile, OcrConfig, OcrConfigStore
from kurocapture.transport import InstanceLock, instance_paths, send_command

from test_ipc import desktop, endpoint_for, run_cli, spawn, wait_for_instance


def _profiles(env):
    legacy = AppPaths.from_environment(env, app_id=LEGACY_ID)
    current = AppPaths.from_environment(env)
    for profile in (legacy, current):
        profile.prepare_storage()
    return legacy, current


def test_profile_migration_preserves_preferences_credential_id_and_originals(desktop):
    root, env = desktop
    legacy, current = _profiles(env)
    preferences = replace(Preferences(), language="en", settings_scale=150, toolbar_scale=125,
                          border_color="#123456", global_capture="Ctrl+F10",
                          save_directory=str(root / "images"), autostart=True)
    prefs = legacy.config / "settings.json"
    PreferencesStore(prefs).save(asdict(preferences))
    origin = prefs.read_bytes()
    profile = ApiProfile("Demo", "remote", "https://example.test/v1", "test-model")
    OcrConfigStore(legacy.config / "ocr.json").save(OcrConfig((profile,), remote_profile=profile.uid))
    (legacy.cache / "unused").write_text("synthetic")
    (legacy.state / "last-save-directory").write_text(str(root / "images") + "\n")
    migrate_profile(env, current)
    imported = PreferencesStore(current.config / "settings.json").current
    assert imported == replace(preferences, autostart=False)
    assert OcrConfigStore(current.config / "ocr.json").current.api("remote").credential_id == profile.credential_id
    assert prefs.read_bytes() == origin
    assert not list(current.cache.iterdir()) and not autostart_path(env).exists()
    assert (current.state / "last-save-directory").read_text() == str(root / "images") + "\n"
    PreferencesStore(prefs).save(asdict(Preferences()))
    migrate_profile(env, current)
    assert PreferencesStore(current.config / "settings.json").current == imported


def test_profile_recovers_corruption_without_overwriting_existing_settings(desktop):
    _, env = desktop
    legacy, current = _profiles(env)
    existing = replace(Preferences(), language="en")
    PreferencesStore(current.config / "settings.json").save(asdict(existing))
    PreferencesStore(legacy.config / "settings.json").save(asdict(Preferences()))
    legacy_config = legacy.config / "ocr.json"
    legacy_config.write_text("invalid")
    with pytest.raises(ValueError):
        migrate_profile(env, current)
    assert not (current.config / PROFILE_MARKER).exists()
    OcrConfigStore(legacy_config).save(OcrConfig())
    migrate_profile(env, current)
    assert (current.config / PROFILE_MARKER).is_file()
    assert PreferencesStore(current.config / "settings.json").current == existing


def test_explicit_migration_requires_both_instances_to_be_stopped(desktop):
    _, env = desktop
    legacy, current = _profiles(env)
    assert run_cli(env, "migrate-integration").returncode == 2
    legacy.check_runtime(create=True)
    session = session_key(env)
    path, _ = instance_paths(legacy.runtime, session)
    held = InstanceLock(path)
    try:
        assert held.try_acquire()
        with pytest.raises(OSError, match="退出"):
            transfer_integration(env, current, session)
    finally:
        held.close()


def test_authorized_shortcut_and_autostart_migration_leaves_other_entries(desktop, monkeypatch):
    _, env = desktop
    legacy, current = _profiles(env)
    PreferencesStore(legacy.config / "settings.json").save(asdict(replace(Preferences(), autostart=True)))
    old_start = autostart_path(env, legacy=True)
    old_start.parent.mkdir(parents=True)
    old_start.write_text(f"[Desktop Entry]\n{LEGACY_MARKER}\n")
    unrelated = old_start.with_name("example.desktop")
    unrelated.write_text("sentinel")
    previous = shortcuts._location("capture", LEGACY_ID)
    other = shortcuts.BASE + "custom0/"
    paths = [previous, other]
    fields = {
        previous: {"name": "KuroCapture [capture]", "command": "/usr/bin/python3 -m screencapture hotkey-capture",
                   "binding": "F1"},
        other: {"name": "Another program", "command": "/usr/bin/true", "binding": "F6"},
    }

    def command(args):
        op, spec, *tail = args
        if op == "list-recursively":
            return ""
        key, *value = tail
        if spec == shortcuts.MEDIA:
            if op == "set":
                paths[:] = ast.literal_eval(value[0])
            return repr(paths)
        path = spec.partition(":")[2]
        data = fields.setdefault(path, {})
        if op == "set":
            data[key] = ast.literal_eval(value[0])
        return repr(data.get(key, ""))

    monkeypatch.setattr(shortcuts, "_command", command)
    monkeypatch.setattr(shortcuts.GnomeShortcuts, "supported", staticmethod(lambda: True))
    old_registry = ShortcutRegistry(legacy.state / "shortcuts.json", shortcuts.GnomeShortcuts(legacy=True))
    old_registry._record(True, {"capture": "F1"}, ())
    for _ in range(2):
        transfer_integration(env, current, session_key(env))
    assert paths == [other, shortcuts._location("capture")]
    assert fields[other] == {"name": "Another program", "command": "/usr/bin/true", "binding": "F6"}
    assert not ShortcutRegistry(legacy.state / "shortcuts.json", None).enabled
    assert ShortcutRegistry(current.state / "shortcuts.json", None).enabled
    assert not old_start.exists() and unrelated.read_text() == "sentinel"
    assert MARKER in autostart_path(env).read_text()


def test_cli_restart_coalesces_clients_retains_lock_and_recovers_after_crash(desktop, spawn):
    _, env = desktop
    primary = spawn()
    wait_for_instance(env)
    endpoint = endpoint_for(env)
    lock, _ = instance_paths(endpoint.parent, session_key(env))
    inode = lock.stat().st_ino
    assert run_cli(env, "delay", "--seconds", "30").returncode == 0
    busy = run_cli(env, "restart")
    assert busy.returncode == 1 and "busy" in busy.stderr
    assert run_cli(env, "cancel-delay").returncode == 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: run_cli(env, "restart"), range(4)))
    assert all(result.returncode == 0 for result in results), [result.stderr for result in results]
    assert all("已在后台重启" in result.stdout for result in results)
    assert primary.poll() is None and lock.stat().st_ino == inode
    primary.kill()
    primary.wait(timeout=5)
    assert endpoint.is_socket() and run_cli(env, "status").returncode == 1
    replacement = spawn()
    wait_for_instance(env)
    assert replacement.poll() is None


def test_tray_restart_flushes_debounced_setting_before_exec(desktop, spawn):
    _, env = desktop
    process = spawn(code="""
from kurocapture import app
from kurocapture.cli import main
from PySide6.QtCore import QTimer
class Tray(app.AppTray):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        global restart_action
        restart_action = next(action for action in self.menu.actions() if action.objectName() == "restart")
class Window(app.MainWindow):
    def present(self, **kwargs):
        super().present(**kwargs)
        self.controls["border_color"].setText("#224466")
        assert "border_color" in self._dirty
        QTimer.singleShot(0, self, restart_action.trigger)
app.AppTray, app.MainWindow = Tray, Window
raise SystemExit(main(["--foreground", "background"]))
""")
    wait_for_instance(env)
    assert run_cli(env, "show").returncode == 0
    begun = monotonic()
    while monotonic() - begun < 5:
        args = Path(f"/proc/{process.pid}/cmdline").read_bytes().split(b"\0")
        if args[1:3] == [b"-m", b"kurocapture"]:
            break
        sleep(.025)
    else:
        pytest.fail("The tray did not replace the running image")
    wait_for_instance(env)
    assert PreferencesStore(AppPaths.from_environment(env).config / "settings.json").current.border_color == "#224466"
    assert run_cli(env, "quit").returncode == 0 and process.wait(timeout=5) == 0


def test_failed_restart_reports_error_and_releases_lock(desktop, spawn):
    _, env = desktop
    process = spawn(code="""
from kurocapture import launcher
from kurocapture.cli import main
def failed(*args):
    raise OSError("controlled exec failure")
launcher.os.execve = failed
raise SystemExit(main(["--foreground", "background"]))
""")
    wait_for_instance(env)
    send_command(endpoint_for(env), "restart")
    _, stderr = process.communicate(timeout=6)
    assert process.returncode == 1 and "controlled exec failure" in stderr
    assert not endpoint_for(env).exists()
    replacement = spawn()
    wait_for_instance(env)
    assert replacement.poll() is None
