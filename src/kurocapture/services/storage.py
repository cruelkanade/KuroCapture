"""Own a small storage namespace and keep live capture jobs leased."""

import fcntl
import json
import os
import re
import shutil
import stat
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from time import time_ns
from uuid import uuid4

from ..i18n import tr
from ..config import AppPaths, read_regular_text

MIB = 1024**2
OWNER = ".kurocapture-owner"
JOB = re.compile(r"gif-[0-9a-f]{32}")
PART = re.compile(r"(?:frame-[0-9]{5}\.png|palette\.png|result\.gif|\.lease)")
BACKUP = re.compile(r"(?:config-[0-9a-f]{32}\.json|capture-[0-9a-f]{32}\.png)")
RECORD_LIMIT = 65536


@dataclass(frozen=True)
class Usage:
    files: int
    bytes: int


def available_directory(path, *, reserve=0):
    """Validate a concrete destination without recreating a missing mount."""
    path = Path(path)
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise OSError(tr("目录不可用或不可写：{v0}", v0=path))
    if shutil.disk_usage(path).free < reserve:
        raise OSError(tr("磁盘空间不足：{v0}", v0=path))
    return path


def _regular(st):
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1


def _safe_info(folder, name):
    try:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return info if _regular(info) else None


def _write(folder, name, data):
    descriptor = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    created = os.fstat(descriptor)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
    except BaseException:
        if (info := _safe_info(folder, name)) and (info.st_dev, info.st_ino) == (created.st_dev, created.st_ino):
            os.unlink(name, dir_fd=folder)
        raise


def _assert_private(folder):
    info = os.fstat(folder)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise OSError(tr("应用存储子目录必须属于当前用户且权限为 0700"))


@contextmanager
def _directory(path, *, part=None):
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    fd = os.open(part if part is not None else path, flags, dir_fd=path if part is not None else None)
    try:
        _assert_private(fd)
        yield fd
    finally:
        os.close(fd)


def _owned(folder, label, create=False):
    try:
        fd = os.open(OWNER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        if not create or os.listdir(folder):
            return False
        _write(folder, OWNER, label.encode())
        return True
    with os.fdopen(fd, "rb") as stream:
        return _regular(os.fstat(stream.fileno())) and stream.read(80) == label.encode()


class Lease:
    def __init__(self, path, lock):
        self.path = path
        self._lock = lock

    @property
    def lock_fd(self):
        return self._lock

    def close(self):
        if self._lock is not None:
            name, root = self.path.name, self.path.parent
            try:
                with _directory(root) as folder:
                    _remove_job(folder, name, own_lock=self._lock)
            except OSError:
                # The selected volume may have been disconnected mid-session.
                pass
            finally:
                os.close(self._lock)
                self._lock = None


def _job_info(parent, name):
    try:
        with _directory(parent, part=name) as folder:
            if not _owned(folder, name):
                return None
            entries = os.listdir(folder)
            files = [key for key in entries if key != OWNER and PART.fullmatch(key)]
            if len(files) != len(entries)-1 or ".lease" not in files:
                return None
            stats = [_safe_info(folder, key) for key in files]
            if any(info is None for info in stats):
                return None
            return Usage(len(files)-1, sum(info.st_size for info in stats)), max(info.st_mtime_ns for info in stats)
    except OSError:
        return None


def _remove_job(parent, name, own_lock=None):
    item = _job_info(parent, name)
    if item is None:
        return None
    try:
        with _directory(parent, part=name) as folder:
            fd = os.open(".lease", os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            try:
                info = os.fstat(fd)
                if not _regular(info):
                    return None
                if own_lock is None:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                elif (info.st_dev, info.st_ino) != (os.fstat(own_lock).st_dev, os.fstat(own_lock).st_ino):
                    return None
                # Check again under the lease. Never unlink symlinks or foreign entries.
                data = [key for key in os.listdir(folder) if key not in (OWNER, ".lease")]
                if (not _owned(folder, name) or not all(PART.fullmatch(key) and _safe_info(folder, key) for key in data)):
                    return None
                for key in data:
                    os.unlink(key, dir_fd=folder)
                os.unlink(OWNER, dir_fd=folder)
                os.unlink(".lease", dir_fd=folder)
                os.rmdir(name, dir_fd=parent)
                return item[0]
            finally:
                os.close(fd)
    except (FileNotFoundError, BlockingIOError):
        return None


class Storage:
    """Resolve save, cache and backup destinations independently."""

    def __init__(self, paths=None, env=None):
        self.env = os.environ if env is None else env
        home = Path(self.env.get("HOME") or Path.home())
        self.paths = paths or AppPaths.from_environment(self.env, home)

    def path(self, kind, prefs):
        if kind == "cache":
            return Path(prefs.cache_directory) / "kurocapture-cache" if prefs.cache_directory else self.paths.cache/"work"
        base = Path(self.env.get("XDG_DATA_HOME", ""))
        base = base if base.is_absolute() else Path(self.env.get("HOME") or Path.home())/".local/share"
        return Path(prefs.backup_directory) / "kurocapture-backups" if prefs.backup_directory else base/"kurocapture/backups"

    @contextmanager
    def directory(self, kind, prefs, *, create=False):
        path = self.path(kind, prefs)
        configured = getattr(prefs, f"{kind}_directory")
        if create:
            if configured:
                available_directory(path.parent)
            else:
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.mkdir(mode=0o700, exist_ok=True)
        with _directory(path) as folder:
            if not _owned(folder, f"kurocapture-{kind}-v1", create=create):
                raise OSError(tr("目录缺少本应用的所有权标记：{v0}", v0=path))
            yield path, folder

    def create_job(self, prefs):
        with self.directory("cache", prefs, create=True) as (path, folder):
            available_directory(path, reserve=MIB)
            name = f"gif-{uuid4().hex}"
            os.mkdir(name, mode=0o700, dir_fd=folder)
            try:
                with _directory(folder, part=name) as inner:
                    descriptor = os.open(".lease", os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600,
                                         dir_fd=inner)
                    try:
                        fcntl.flock(descriptor, fcntl.LOCK_EX)
                        # Publish the cleanup marker only after the lease is held.
                        _write(inner, OWNER, name.encode())
                        return Lease(path/name, descriptor)
                    except BaseException:
                        os.close(descriptor)
                        os.unlink(".lease", dir_fd=inner)
                        raise
            except BaseException:
                os.rmdir(name, dir_fd=folder)
                raise

    def _entries(self, folder, kind):
        for name in os.listdir(folder):
            if kind == "cache" and JOB.fullmatch(name):
                if item := _job_info(folder, name):
                    yield name, *item
            elif kind == "backup" and BACKUP.fullmatch(name):
                if info := _safe_info(folder, name):
                    yield name, Usage(1, info.st_size), info.st_mtime_ns

    def usage(self, kind, prefs):
        try:
            with self.directory(kind, prefs) as (_, folder):
                values = [usage for _, usage, _ in self._entries(folder, kind)]
        except FileNotFoundError:
            if getattr(prefs, f"{kind}_directory"):
                available_directory(getattr(prefs, f"{kind}_directory"))
            return Usage(0, 0)
        return Usage(sum(u.files for u in values), sum(u.bytes for u in values))

    def prune(self, kind, prefs, *, clear=False, keep=None):
        freed = files = 0
        try:
            with self.directory(kind, prefs) as (_, folder):
                entries = sorted(self._entries(folder, kind), key=lambda item: (item[0] == keep, item[2]))
                budget = getattr(prefs, f"{kind}_size_mib") * MIB
                oldest = time_ns() - getattr(prefs, f"{kind}_days") * 86_400_000_000_000
                count = len(entries)
                size = sum(usage.bytes for _, usage, _ in entries)
                for name, usage, stamp in entries:
                    over_count = kind == "backup" and count > prefs.backup_count
                    if not (clear or over_count or size > budget or stamp < oldest):
                        continue
                    if kind == "cache":
                        if _remove_job(folder, name) is None:
                            continue
                    elif _safe_info(folder, name):
                        os.unlink(name, dir_fd=folder)
                    else:
                        continue
                    count -= 1
                    size -= usage.bytes
                    files += usage.files
                    freed += usage.bytes
        except FileNotFoundError:
            if getattr(prefs, f"{kind}_directory"):
                available_directory(getattr(prefs, f"{kind}_directory"))
        return Usage(files, freed)

    def _backup(self, prefs, name, payload):
        if len(payload) > prefs.backup_size_mib*MIB:
            raise OSError(tr("该备份超过备份容量上限"))
        with self.directory("backup", prefs, create=True) as (path, folder):
            available_directory(path, reserve=len(payload))
            _write(folder, name, payload)
        self.prune("backup", prefs, keep=name)
        return path/name

    def backup_settings(self, prefs):
        from ..preferences import SCHEMA

        payload = json.dumps({"schema": SCHEMA, "settings": asdict(prefs)}, ensure_ascii=False).encode()
        return self._backup(prefs, f"config-{uuid4().hex}.json", payload)

    def backup_image(self, prefs, image):
        from .output import encode_image

        return self._backup(prefs, f"capture-{uuid4().hex}.png", encode_image(image, b"png"))

    def read_backup(self, prefs, path):
        from ..preferences import SCHEMA, validate_preferences

        with self.directory("backup", prefs) as (parent, folder):
            if path.parent != parent or not BACKUP.fullmatch(path.name) or not path.name.endswith(".json"):
                raise ValueError(tr("请选择此应用备份目录中的配置备份"))
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            with os.fdopen(fd, "rb") as stream:
                if not _regular(os.fstat(stream.fileno())):
                    raise ValueError(tr("备份文件无效"))
                data = json.loads(stream.read(RECORD_LIMIT+1))
        if not isinstance(data, dict) or data.get("schema") not in (1, 2, SCHEMA) or not isinstance(data.get("settings"), dict):
            raise ValueError(tr("备份配置格式无效"))
        return validate_preferences(data["settings"])[0]

    @property
    def _last_path(self):
        return self.paths.state/"last-save-directory"

    def last_save(self, prefs):
        if not prefs.remember_save_directory:
            return None
        try:
            data = read_regular_text(self._last_path, 4097)
            path = Path(data.removesuffix("\n"))
            return path if path.is_absolute() and path.is_dir() else None
        except (OSError, ValueError):
            return None

    def record_save(self, parent):
        from ..config import atomic_text

        self.paths.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_text(self._last_path, str(parent) + "\n")
