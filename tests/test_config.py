import os
from pathlib import Path

import pytest

from kurocapture.config import AppPaths
from kurocapture.platform.x11 import session_key


def test_xdg_defaults_and_relative_overrides(tmp_path):
    env = {"XDG_RUNTIME_DIR": "/run/user/1000", "XDG_CONFIG_HOME": "relative"}
    paths = AppPaths.from_environment(env, home=tmp_path)
    assert paths.config == tmp_path / ".config/kurocapture"
    assert paths.cache == tmp_path / ".cache/kurocapture"
    assert paths.state == tmp_path / ".local/state/kurocapture"
    assert paths.runtime == Path("/run/user/1000/kurocapture")


def test_absolute_xdg_paths_are_prepared_with_private_permissions(tmp_path):
    env = {f"XDG_{key}_HOME": str(tmp_path / key) for key in ("CONFIG", "CACHE", "STATE")}
    runtime_base = tmp_path / "run"
    runtime_base.mkdir(mode=0o700)
    paths = AppPaths.from_environment({**env, "XDG_RUNTIME_DIR": str(runtime_base)})
    assert paths.config == tmp_path / "CONFIG/kurocapture"
    assert paths.cache == tmp_path / "CACHE/kurocapture"
    assert paths.state == tmp_path / "STATE/kurocapture"
    paths.check_runtime(create=True)
    paths.prepare_storage()
    for path in (paths.config, paths.cache, paths.state, paths.runtime):
        assert path.stat().st_mode & 0o777 == 0o700
        assert path.stat().st_uid == os.getuid()


def test_runtime_requires_absolute_private_directory(tmp_path):
    with pytest.raises(OSError, match="XDG_RUNTIME_DIR"):
        AppPaths.from_environment({"XDG_RUNTIME_DIR": "relative"})
    tmp_path.chmod(0o755)
    paths = AppPaths.from_environment({"XDG_RUNTIME_DIR": str(tmp_path)})
    with pytest.raises(OSError, match="0700"):
        paths.check_runtime(create=True)
    assert not paths.runtime.exists()


def test_app_directory_symlinks_are_rejected(tmp_path):
    paths = AppPaths.from_environment({"XDG_RUNTIME_DIR": str(tmp_path)}, home=tmp_path)
    target = tmp_path / "existing"
    target.mkdir(mode=0o700)
    paths.config.parent.mkdir()
    paths.config.symlink_to(target, target_is_directory=True)
    with pytest.raises(OSError, match="目录"):
        paths.prepare_storage()
    paths.runtime.symlink_to(target, target_is_directory=True)
    with pytest.raises(OSError, match="目录"):
        paths.check_runtime(create=True)
    assert not list(target.iterdir())


@pytest.mark.parametrize("display", [":7", ":7.1", "unix:07", "unix/:7.0"])
def test_x11_screen_suffixes_share_instance(display):
    assert session_key({"DISPLAY": display, "XDG_SESSION_TYPE": "x11"}) == ":7"


@pytest.mark.parametrize("env", [
    {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"},
    {"XDG_SESSION_TYPE": "x11"},
    {"DISPLAY": "bad-display"},
])
def test_x11_rejects_unsupported_sessions(env):
    with pytest.raises(OSError):
        session_key(env)
