"""Resolve and prepare application-owned XDG directories."""

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .identity import APP_ID


def _absolute_base(env: Mapping[str, str], key: str, default: Path) -> Path:
    value = Path(env.get(key, ""))
    return value if value.is_absolute() else default


def _check_private_directory(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(f"{path} 必须是当前用户拥有的目录")
    if stat.S_IMODE(info.st_mode) != 0o700:
        raise OSError(f"{path} 的权限必须为 0700")


@dataclass(frozen=True)
class AppPaths:
    config: Path
    cache: Path
    state: Path
    runtime: Path

    @classmethod
    def from_environment(
        cls, env: Mapping[str, str], home: Path | None = None, *, app_id: str = APP_ID
    ) -> "AppPaths":
        home = Path.home() if home is None else home
        runtime_base = Path(env.get("XDG_RUNTIME_DIR", ""))
        if not runtime_base.is_absolute():
            raise OSError("XDG_RUNTIME_DIR 必须指向图形会话提供的绝对路径")
        return cls(
            config=_absolute_base(env, "XDG_CONFIG_HOME", home / ".config") / app_id,
            cache=_absolute_base(env, "XDG_CACHE_HOME", home / ".cache") / app_id,
            state=_absolute_base(env, "XDG_STATE_HOME", home / ".local/state") / app_id,
            runtime=runtime_base / app_id,
        )

    def check_runtime(self, *, create: bool = False) -> None:
        _check_private_directory(self.runtime.parent)
        if create:
            self.runtime.mkdir(mode=0o700, exist_ok=True)
        _check_private_directory(self.runtime)

    def prepare_storage(self) -> None:
        for path in (self.config, self.cache, self.state):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            _check_private_directory(path)


def read_regular_text(path: Path, max_bytes: int, *, owned: bool = True) -> str:
    """Read bounded UTF-8 from an opened regular inode without following its final link."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode)
                or owned and (info.st_uid != os.getuid() or info.st_nlink != 1)):
            raise OSError("Expected a regular file owned by the application user" if owned
                          else "Expected a regular file")
        data = stream.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("Text file exceeds the size limit")
        return data.decode("utf-8")


def atomic_text(path: Path, data: str, *, create_only: bool = False) -> None:
    """Replace a text file using a same-directory, private temporary inode."""
    from tempfile import NamedTemporaryFile

    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if create_only:
            os.link(temporary, path, follow_symlinks=False)
        else:
            os.replace(temporary, path)
            temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
