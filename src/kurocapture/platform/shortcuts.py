"""GNOME shortcut inventory and ownership-checked custom binding updates."""

import ast
from dataclasses import dataclass
import os
import re
import shlex
import shutil
import subprocess

from ..i18n import tr
from ..desktop_entry import launcher_command
from ..identity import APP_ID, APP_NAME, HOTKEY_ACTIONS, LEGACY_ID
from ..preferences import normalize_shortcut

SCHEMAS = (
    "org.gnome.desktop.wm.keybindings",
    "org.gnome.shell.keybindings",
    "org.gnome.settings-daemon.plugins.media-keys",
)
MEDIA = SCHEMAS[-1]
CUSTOM_SCHEMA = MEDIA + ".custom-keybinding"
BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
MODIFIERS = {"Ctrl": "<Control>", "Shift": "<Shift>", "Alt": "<Alt>", "Meta": "<Super>"}
GTK_KEYS = {"Esc": "Escape", "PgUp": "Page_Up", "PgDown": "Page_Down", "Ins": "Insert",
            "Del": "Delete", "Enter": "Return", "Backspace": "BackSpace", "Space": "space",
            "Left": "Left", "Right": "Right", "Up": "Up", "Down": "Down", "Tab": "Tab"}
KEY_NAMES = {value: key for key, value in GTK_KEYS.items()}


def _command(args):
    result = subprocess.run(["gsettings", *args], text=True, capture_output=True, timeout=2, check=False)
    if result.returncode:
        raise OSError(tr("GNOME 快捷键操作失败：{v0}", v0=result.stderr.strip()[:300]))
    return result.stdout.strip()


def _variant(value):
    try:
        return ast.literal_eval(value.removeprefix("@as "))
    except (ValueError, SyntaxError):
        return None


def _portable(binding):
    mods = {"primary": "Ctrl", "control": "Ctrl", "shift": "Shift", "alt": "Alt",
            "super": "Meta", "meta": "Meta"}
    try:
        if ">" in binding:
            prefix, _, key = binding.rpartition(">")
            text = re.sub(r"<([^>]+)>", lambda match: mods[match[1].lower()] + "+", prefix + ">")
            text += KEY_NAMES.get(key, key)
        else:
            text = binding
        return normalize_shortcut(text)
    except (KeyError, ValueError):
        return ""


def system_bindings():
    """Return canonical bindings. Read only accelerators, never custom commands."""
    found = set()
    for schema in SCHEMAS:
        for line in _command(["list-recursively", schema]).splitlines():
            parts = line.split(maxsplit=2)
            if len(parts) != 3 or parts[1] == "custom-keybindings":
                continue
            values = _variant(parts[2])
            for value in (values if isinstance(values, list) else [values]):
                if isinstance(value, str) and (key := _portable(value)):
                    found.add(key)
    paths = _variant(_command(["get", MEDIA, "custom-keybindings"]))
    for path in (paths or [])[:100]:
        if not isinstance(path, str) or not re.fullmatch(r"/[\w/.-]+/", path):
            continue
        value = _variant(_command(["get", f"{CUSTOM_SCHEMA}:{path}", "binding"]))
        if isinstance(value, str) and (key := _portable(value)):
            found.add(key)
    return found


def accelerator(portable):
    modifiers, _, key = portable.rpartition("+")
    if not key:
        raise ValueError(tr("GNOME 暂不支持此按键"))
    encoded = "".join(MODIFIERS[part] for part in modifiers.split("+") if part)
    if len(key) == 1 and key.isascii() and key.isalnum():
        return encoded + key.lower()
    if key in GTK_KEYS or re.fullmatch(r"F(?:[1-9]|[12][0-9]|3[0-5])", key):
        return encoded + GTK_KEYS.get(key, key)
    raise ValueError(tr("GNOME 暂不支持此按键：{v0}", v0=portable))


def _location(action, app_id=APP_ID):
    return BASE + f"{app_id}-{action}/"


def _name(action):
    return f"{APP_NAME} [{action}]"


class ShortcutConflict(ValueError):
    def __init__(self, names, replaceable):
        super().__init__(tr("系统快捷键冲突：") + "、".join(names))
        self.replaceable = replaceable


@dataclass(frozen=True)
class CustomBinding:
    path: str
    binding: str
    name: str
    index: int


class GnomeShortcuts:
    """Stage private entries, then publish the custom list in one GSettings write."""

    def __init__(self, command=None, *, legacy=False):
        self.command = command or _command
        self.app_id = LEGACY_ID if legacy else APP_ID

    def location(self, action):
        return _location(action, self.app_id)

    @staticmethod
    def supported():
        return "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").casefold() and shutil.which("gsettings")

    def paths(self):
        value = _variant(self.command(["get", MEDIA, "custom-keybindings"]))
        if (not isinstance(value, list) or len(value) > 1024
                or any(not isinstance(path, str) or not re.fullmatch(r"/[\w/.-]+/", path) for path in value)
                or len(set(value)) != len(value)):
            raise OSError(tr("无法读取有效的 GNOME 自定义快捷键列表"))
        return value

    def get(self, path, key):
        return _variant(self.command(["get", f"{CUSTOM_SCHEMA}:{path}", key]))

    def put(self, path, key, value):
        self.command(["set", f"{CUSTOM_SCHEMA}:{path}", key, repr(value)])

    def owned(self, path, action):
        names = (_name(action), f"ScreenCapture [{action}]") if self.app_id == LEGACY_ID else (_name(action),)
        if self.get(path, "name") not in names:
            return False
        try:
            command = shlex.split(self.get(path, "command") or "")
        except ValueError:
            return False
        if len(command) != 4 or not os.path.isabs(command[0]) or command[-1] != f"hotkey-{action}":
            return False
        if not re.fullmatch(r"python(?:[0-9.]*)", os.path.basename(command[0])):
            return False
        if command[1:3] == ["-m", self.app_id]:
            return True
        bootstrap = os.path.normpath(command[2])
        return (self.app_id == APP_ID and command[1] == "-I" and os.path.isabs(command[2])
                and bootstrap.endswith(f"/lib/{APP_ID}/bootstrap.py"))

    def installed(self, paths=None):
        current = set(self.paths() if paths is None else paths)
        return {action: _portable(self.get(path, "binding") or "")
                for action in HOTKEY_ACTIONS if (path := self.location(action)) in current and self.owned(path, action)}

    def change(self, desired, suspended, remember, replacements=(), *, preview=False):
        root = self.paths()
        owned = {self.location(action) for action in self.installed(root)}
        foreign = [path for path in root if path not in owned]
        # Restore previously detached paths before evaluating a new request.
        restored = []
        for item in suspended:
            if (item.path not in foreign and self.get(item.path, "name") == item.name
                    and self.get(item.path, "binding") == item.binding):
                foreign.insert(min(item.index, len(foreign)), item.path)
                restored.append(item.path)
        wanted = set(desired.values())
        conflicts = []
        allowed = []
        if wanted:
            for schema in SCHEMAS:
                for line in self.command(["list-recursively", schema]).splitlines():
                    parts = line.split(maxsplit=2)
                    if len(parts) != 3 or parts[1] == "custom-keybindings":
                        continue
                    values = _variant(parts[2])
                    for value in (values if isinstance(values, list) else [values]):
                        if isinstance(value, str) and _portable(value) in wanted:
                            conflicts.append(f"{_portable(value)} · {parts[0]}/{parts[1]}")
            for index, path in enumerate(foreign):
                binding = self.get(path, "binding")
                if isinstance(binding, str) and _portable(binding) in wanted:
                    name = self.get(path, "name") or path
                    item = CustomBinding(path, binding, name, index)
                    if re.search(r"\bkapture\b", name, re.I):
                        allowed.append(item)
                    else:
                        conflicts.append(f"{_portable(binding)} · {name}")
        acknowledged = {(item.path, item.binding, item.name) for item in replacements}
        if conflicts or any((item.path, item.binding, item.name) not in acknowledged for item in allowed):
            names = [*conflicts, *(f"{_portable(item.binding)} · {item.name}" for item in allowed)]
            raise ShortcutConflict(names, () if conflicts else tuple(allowed))
        if preview:
            return tr("可查询的 GNOME 绑定中未发现新冲突")
        if restored:
            # A different tool may have taken a temporarily suspended key.
            live = {_portable(self.get(path, "binding") or "") for path in foreign if path not in restored}
            if any(_portable(item.binding) in live for item in suspended if item.path in restored):
                raise OSError(tr("暂存的快捷键已有新占用，需先解决冲突再恢复"))
        planned = [path for path in foreign if path not in {item.path for item in allowed}]
        previous = {}
        try:
            for action, key in desired.items():
                path = self.location(action)
                saved = [self.get(path, field) or "" for field in ("name", "command", "binding")]
                if (path in foreign or any(saved)) and not self.owned(path, action):
                    raise OSError(tr("{v0} 快捷键路径已有其他用途：{v1}", v0=APP_NAME, v1=path))
                previous[path] = saved
                self.put(path, "command", launcher_command(f"hotkey-{action}"))
                self.put(path, "binding", accelerator(key))
                self.put(path, "name", _name(action))
                planned.append(path)
            if self.paths() != root:
                raise OSError(tr("系统快捷键列表刚刚改变，请重新检查"))
            remember(tuple(allowed), "pending")
            if planned != root:
                self.command(["set", MEDIA, "custom-keybindings", repr(planned)])
            if self.paths() != planned or self.installed(planned) != desired:
                raise OSError(tr("GNOME 快捷键写回校验失败"))
            remember(tuple(allowed), "done")
        except (OSError, ValueError, subprocess.SubprocessError):
            try:
                if planned != root and self.paths() == planned:
                    self.command(["set", MEDIA, "custom-keybindings", repr(root)])
                for path, values in previous.items():
                    for field, value in zip(("name", "command", "binding"), values):
                        self.put(path, field, value)
                remember(suspended, "rollback")
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                raise OSError(tr("快捷键操作中断，已保留恢复信息：{v0}", v0=error)) from error
            raise

    def remove_owned(self):
        root = self.paths()
        owned = {self.location(action) for action in self.installed(root)}
        if owned:
            self.command(["set", MEDIA, "custom-keybindings", repr([p for p in root if p not in owned])])
