"""Single-instance locking and bounded local command transport."""

import errno
import fcntl
import hashlib
import os
import re
import socket
import stat
from pathlib import Path
from time import monotonic

from .identity import IPC_COMMANDS

MAX_MESSAGE_BYTES = 64
MAX_CONNECTIONS = 16
TIMEOUT_SECONDS = 2.0
OK = b"ok\n"


class InstanceUnavailable(OSError):
    """No listener accepted a connection."""


class InstanceDisconnected(OSError):
    """The peer disconnected before sending a response."""


class InstanceRejected(OSError):
    """The running instance declined a request."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(f"实例拒绝命令：{reason}")


def instance_paths(runtime: Path, session: str) -> tuple[Path, Path]:
    key = hashlib.blake2s(session.encode(), digest_size=8).hexdigest()
    endpoint = runtime / f"{key}.sock"
    if len(os.fsencode(endpoint)) > 107:
        raise OSError("运行时套接字路径超过 Linux AF_UNIX 的长度限制")
    return runtime / f"{key}.lock", endpoint


def parse_command(frame: bytes) -> str:
    for command in IPC_COMMANDS:
        if frame == command.encode("ascii") + b"\n":
            return command
    if match := re.fullmatch(rb"delay:([1-9][0-9]{0,2})\n", frame):
        if int(match[1]) <= 120:
            return frame[:-1].decode("ascii")
    raise ValueError("invalid-command")


class InstanceLock:
    """Keep the lock inode in place so competing processes share one lock."""

    def __init__(self, path: Path) -> None:
        self._fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(self._fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1
            ):
                raise OSError(f"实例锁文件不符合要求：{path}")
        except BaseException:
            os.close(self._fd)
            raise

    @property
    def fd(self):
        return self._fd

    @classmethod
    def adopt(cls, fd, path):
        info = os.fstat(fd)
        on_disk = path.lstat()
        if (fd < 3 or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or (info.st_dev, info.st_ino) != (on_disk.st_dev, on_disk.st_ino)):
            raise OSError("无法接管启动实例锁")
        result = cls.__new__(cls)
        result._fd = fd
        if not result.try_acquire():
            raise OSError("无法接管启动实例锁")
        os.set_inheritable(fd, False)
        return result

    def try_acquire(self) -> bool:
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def close(self) -> None:
        os.close(self._fd)


def _socket_info(path: Path) -> os.stat_result:
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(f"套接字路径不是当前用户拥有的套接字：{path}")
    return info


def _clear_stale_socket(path: Path) -> None:
    # Called only by the lock holder. A live or ambiguous endpoint is left alone.
    try:
        original = _socket_info(path)
    except FileNotFoundError:
        return
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(TIMEOUT_SECONDS)
        try:
            probe.connect(os.fspath(path))
        except FileNotFoundError:
            return
        except OSError as exc:
            if exc.errno != errno.ECONNREFUSED:
                raise
        else:
            raise OSError(f"套接字仍在监听：{path}")
    try:
        current = _socket_info(path)
    except FileNotFoundError:
        return
    if (original.st_dev, original.st_ino) != (current.st_dev, current.st_ino):
        raise OSError(f"套接字在恢复期间发生变化：{path}")
    path.unlink()


def send_command(path: Path, command: str) -> None:
    payload = command.encode("ascii") + b"\n"
    parse_command(payload)
    deadline = monotonic() + TIMEOUT_SECONDS
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(TIMEOUT_SECONDS)
        try:
            _socket_info(path)
            client.connect(os.fspath(path))
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            raise InstanceUnavailable("未找到正在运行的实例") from exc
        client.sendall(payload)
        response = bytearray()
        while len(response) <= MAX_MESSAGE_BYTES:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("等待实例响应超时")
            client.settimeout(remaining)
            chunk = client.recv(MAX_MESSAGE_BYTES + 1 - len(response))
            if not chunk:
                break
            response.extend(chunk)
            if b"\n" in response:
                break
    if response == OK:
        return
    if not response:
        raise InstanceDisconnected("实例在回执前断开连接")
    if response.startswith(b"error ") and response.endswith(b"\n"):
        detail = bytes(response[6:-1]).decode("ascii", errors="replace")
        raise InstanceRejected(detail)
    raise OSError("实例返回了无效响应")
