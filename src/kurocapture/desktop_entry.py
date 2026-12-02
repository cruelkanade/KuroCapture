"""Explicit, user-level application launcher registration."""

import os
import re
import stat
from pathlib import Path

from .i18n import tr
from .config import atomic_text, read_regular_text
from .identity import APP_ID, APP_NAME, ICON_PATH, LEGACY_ID, application_command

DESKTOP_NAME = f"{APP_ID}.desktop"
MARKER = "X-KuroCapture-Managed=true"
LEGACY_MARKER = "X-ScreenCapture-Managed=true"


def _exec_arg(value):
    # Exec has its own double-quote escaping and desktop values escape backslashes again.
    value = value.replace("%", "%%")
    return '"' + "".join(("\\" + k if k in '\\"$\x60' else k) for k in value).replace("\\", "\\\\") + '"'


def launcher_command(action):
    import shlex
    return shlex.join(application_command(action))


def _desktop_exec(*args):
    arguments = application_command(*args)
    if any(any(ord(character) < 32 for character in arg) for arg in arguments):
        raise ValueError("Invalid launcher path")
    return " ".join(arg if re.fullmatch(r"[A-Za-z0-9._-]+", arg) else _exec_arg(arg) for arg in arguments)


def _try_exec():
    command = application_command()
    if command[1] == "-I":
        entry = Path(command[2]).parents[2] / "bin" / APP_ID
    else:
        entry = Path(command[0]).with_name(APP_ID)
    if not entry.is_file():
        return ""
    escaped = str(entry).replace("\\", "\\\\")
    return f"TryExec={escaped}\n"


def register_desktop(env):
    home = Path(env.get("HOME") or Path.home())
    base = Path(env.get("XDG_DATA_HOME", ""))
    path = (base if base.is_absolute() else home / ".local/share") / "applications" / DESKTOP_NAME
    try:
        existing = read_regular_text(path, 65536)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        raise OSError(tr("已有非本应用管理的入口：{v0}", v0=path)) from error
    else:
        if MARKER not in existing.splitlines():
            raise OSError(tr("已有非本应用管理的入口：{v0}", v0=path))
    execute = _desktop_exec()
    icon = str(ICON_PATH).replace("\\", "\\\\")
    data = (
        f"[Desktop Entry]\nType=Application\nName={APP_NAME}\n"
        "Comment=Screen capture and annotation\nComment[zh_CN]=截图与标注\n"
        f"Exec={execute} show\n{_try_exec()}Icon={icon}\nTerminal=false\n"
        f"StartupWMClass={APP_ID}\nCategories=Graphics;\n{MARKER}\n"
        "Actions=Capture;PinClipboard;\n\n"
        f"[Desktop Action Capture]\nName=Capture region\nName[zh_CN]=区域截图\nExec={execute} capture\n\n"
        f"[Desktop Action PinClipboard]\nName=Pin clipboard image\nName[zh_CN]=剪贴板贴图\n"
        f"Exec={execute} pin-clipboard\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_text(path, data)
    return path


def autostart_path(env, *, legacy=False):
    base = Path(env.get("XDG_CONFIG_HOME", ""))
    if not base.is_absolute():
        base = Path(env.get("HOME") or Path.home())/".config"
    return base/"autostart"/(f"{LEGACY_ID}.desktop" if legacy else DESKTOP_NAME)


def _owned_autostart(path, marker=MARKER):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or marker not in stream.read(4096).splitlines()):
            raise OSError(tr("已有其他程序的自启动入口：{v0}", v0=path))
        return info


def set_autostart(env, enabled, *, legacy=False):
    if legacy and enabled:
        raise ValueError("Only removal of legacy autostart is supported")
    path = autostart_path(env, legacy=legacy)
    try:
        previous = _owned_autostart(path, LEGACY_MARKER if legacy else MARKER)
    except FileNotFoundError:
        previous = None
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        execute = _desktop_exec("background")
        atomic_text(path, (f"[Desktop Entry]\nType=Application\nName={APP_NAME}\n"
                           f"Exec={execute}\n{_try_exec()}Terminal=false\nNoDisplay=true\n"
                           f"X-GNOME-Autostart-enabled=true\n{MARKER}\n"))
    elif previous is not None:
        current = path.lstat()
        if (current.st_dev, current.st_ino) != (previous.st_dev, previous.st_ino):
            raise OSError(tr("自启动入口已改变：{v0}", v0=path))
        path.unlink()
    return path
