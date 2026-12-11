import os
import subprocess
from types import SimpleNamespace

import pytest

from kurocapture import app, launcher, migration
from kurocapture.identity import RESTARTED
from kurocapture.platform.cursor import gnome_cursor_defaults


GNOME = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}


@pytest.mark.parametrize("given, queried, expected", [
    ({}, ("cursor-theme", "cursor-size"), {"XCURSOR_THEME": "Example Cursor", "XCURSOR_SIZE": "72"}),
    ({"XCURSOR_THEME": "Override"}, ("cursor-size",), {"XCURSOR_SIZE": "72"}),
    ({"XCURSOR_SIZE": "48"}, ("cursor-theme",), {"XCURSOR_THEME": "Example Cursor"}),
    ({"XCURSOR_THEME": "", "XCURSOR_SIZE": "24"}, (), {}),
])
def test_missing_cursor_values_are_independent(monkeypatch, given, queried, expected):
    env = {**GNOME, **given}
    calls = []

    def get(command, **options):
        assert command[:3] == ["gsettings", "get", "org.gnome.desktop.interface"]
        assert options["check"] and 0 < options["timeout"] <= 1
        assert options["env"] is env
        setting = command[-1]
        calls.append(setting)
        values = {"cursor-theme": "'Example Cursor'\n", "cursor-size": "72\n"}
        return SimpleNamespace(stdout=values[setting])

    monkeypatch.setattr(subprocess, "run", get)
    assert gnome_cursor_defaults("xcb", env) == expected
    assert env == {**GNOME, **given} and tuple(calls) == queried


@pytest.mark.parametrize("platform, env", [("offscreen", GNOME), ("xcb", {"XDG_CURRENT_DESKTOP": "KDE"}), ("xcb", {})])
def test_cursor_settings_are_only_read_in_gnome_xcb(monkeypatch, platform, env):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("unexpected gsettings call"))
    assert gnome_cursor_defaults(platform, env) == {}


@pytest.mark.parametrize("failure", [
    FileNotFoundError(),
    subprocess.CalledProcessError(1, ["gsettings"]),
    subprocess.TimeoutExpired(["gsettings"], .5),
])
def test_gsettings_failure_is_nonfatal(monkeypatch, failure):
    def get(*args, **kwargs):
        raise failure

    monkeypatch.setattr(subprocess, "run", get)
    assert gnome_cursor_defaults("xcb", GNOME) == {}


@pytest.mark.parametrize("size", ["0", "-1", "'72'", "True", "broken"])
def test_invalid_size_does_not_discard_valid_theme(monkeypatch, size):
    def get(command, **options):
        return SimpleNamespace(stdout="'Example Cursor'" if command[-1] == "cursor-theme" else size)

    monkeypatch.setattr(subprocess, "run", get)
    assert gnome_cursor_defaults("xcb", GNOME) == {"XCURSOR_THEME": "Example Cursor"}


def test_cursor_defaults_apply_before_qt_and_are_removed_only_from_restart_env(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setenv("XCURSOR_THEME", "User theme")
    monkeypatch.delenv("XCURSOR_SIZE", raising=False)
    monkeypatch.setattr(launcher, "gnome_cursor_defaults", lambda platform, env: {"XCURSOR_SIZE": "72"})
    monkeypatch.setattr(migration, "migrate_profile", lambda env, paths: None)
    handoff = {}

    def execve(command, arguments, env):
        handoff.update(env)
        raise OSError("test replaced execve")

    def run_qt(endpoint, platform, command, restart):
        assert platform == "xcb"
        assert os.environ["XCURSOR_SIZE"] == "72" and os.environ["XCURSOR_THEME"] == "User theme"
        with pytest.raises(OSError, match="test replaced execve"):
            restart()
        assert os.environ["XCURSOR_SIZE"] == "72"
        return 0

    monkeypatch.setattr(app, "_run_application", run_qt)
    monkeypatch.setattr(launcher.os, "execve", execve)
    with (tmp_path / "lock").open("w") as lock:
        assert launcher._run(None, SimpleNamespace(prepare_storage=lambda: None), os.environ, "show",
                             SimpleNamespace(fd=lock.fileno())) == 0
        assert handoff[launcher.LOCK_FD] == str(lock.fileno())
        assert not os.get_inheritable(lock.fileno())
    assert handoff[RESTARTED] == "1"
    assert handoff["XCURSOR_THEME"] == os.environ["XCURSOR_THEME"] == "User theme"
    assert "XCURSOR_SIZE" not in handoff and "XCURSOR_SIZE" not in os.environ
