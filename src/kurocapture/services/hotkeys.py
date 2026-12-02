"""Persist confirmed shortcut consent separately from editable preferences."""

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from PySide6.QtCore import QObject, Signal, Slot

from ..i18n import tr
from ..config import atomic_text, read_regular_text
from ..identity import HOTKEY_ACTIONS
from ..platform.shortcuts import BASE, CustomBinding, GnomeShortcuts, ShortcutConflict
from ..preferences import GLOBAL_ACTIONS, normalize_shortcut


class ShortcutRegistry:
    def __init__(self, path, backend):
        self.path = path
        self.backend = backend
        self.confirmed = {}
        self.enabled = False
        self.suspended = ()
        self.error = ""
        try:
            data = json.loads(read_regular_text(self.path, 65536))
            confirmed = data["bindings"]
            if (data["schema"] != 1 or type(data["enabled"]) is not bool
                    or not isinstance(confirmed, dict) or set(confirmed) - set(HOTKEY_ACTIONS)):
                raise ValueError(tr("快捷键状态格式无效"))
            suspended = tuple(CustomBinding(**row) for row in data["suspended"])
            if any(not isinstance(item.path, str) or not item.path.startswith(BASE)
                   or not re.fullmatch(r"/[\w/.-]+/", item.path)
                   or not isinstance(item.name, str) or not isinstance(item.binding, str)
                   or type(item.index) is not int or item.index < 0 for item in suspended):
                raise ValueError(tr("快捷键恢复记录无效"))
            self.confirmed = {action: normalize_shortcut(key) for action, key in confirmed.items() if key}
            self.suspended = suspended
            self.enabled = data["enabled"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
            self.error = tr("快捷键状态读取失败：{v0}", v0=error)

    def _record(self, enabled, bindings, suspended):
        data = {"schema": 1, "enabled": enabled, "bindings": bindings,
                "suspended": [asdict(item) for item in suspended]}
        atomic_text(self.path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        self.enabled, self.confirmed, self.suspended = enabled, dict(bindings), suspended

    def apply(self, desired, replacements=()):
        self._change(True, desired, desired, replacements)

    def deactivate(self, *, permanent):
        try:
            self._change(self.enabled and not permanent, self.confirmed, {})
        except (OSError, ValueError, subprocess.SubprocessError):
            # Release our owned paths even when an external replacement cannot be restored.
            self.backend.remove_owned()
            if permanent:
                self._record(False, self.confirmed, self.suspended)
            raise

    def _change(self, enabled, confirmed, desired, replacements=()):
        previous = self.enabled, self.confirmed, self.suspended

        def remember(suspended, phase):
            if phase == "rollback":
                self._record(*previous)
                return
            if phase == "pending":
                # Either published list is recoverable after a process crash.
                suspended = tuple({item.path: item for item in (*previous[2], *suspended)}.values())
            self._record(enabled, confirmed, suspended)

        self.backend.change(desired, previous[2], remember, replacements)

    def recover(self):
        if self.error:
            # A damaged recovery journal cannot authorize restoring foreign entries.
            self.backend.remove_owned()
            return
        if not (self.enabled or self.suspended):
            self.backend.remove_owned()
            return
        if self.enabled:
            try:
                self.apply(self.confirmed, self.suspended)
                return
            except ShortcutConflict:
                self.deactivate(permanent=False)
                raise
        self.deactivate(permanent=False)


class DesktopShortcuts(QObject):
    """Keep GSettings subprocesses away from the GUI and serialize writes."""

    changed = Signal()
    _settled = Signal(object)

    def __init__(self, path, parent, backend=None, *, supported=None):
        super().__init__(parent)
        self.backend = backend or GnomeShortcuts()
        self.supported = bool(GnomeShortcuts.supported() if supported is None else supported)
        self.registry = ShortcutRegistry(path, self.backend)
        self.enabled = self.registry.enabled
        self.active = {}
        self.triggered = set()
        self._trigger_keys = {}
        self.message = self.registry.error or tr("全局键尚未注册")
        self.conflict = None
        self.pending = False
        self._closed = False
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gnome-hotkeys")
        self._settled.connect(self._receive)
        if self.supported:
            self._submit(self.registry.recover)

    @staticmethod
    def desired(preferences):
        return {action: getattr(preferences, key) for key, action in GLOBAL_ACTIONS.items()
                if getattr(preferences, key)}

    def apply(self, preferences, replacements=()):
        return self._submit(self.registry.apply, self.desired(preferences), replacements)

    def disable(self):
        return self._submit(self.registry.deactivate, permanent=True)

    def check(self, preferences):
        return self._submit(lambda: self.backend.change(self.desired(preferences), self.registry.suspended,
                                                        None, self.registry.suspended, preview=True))

    def _submit(self, operation, *args, **kwargs):
        if self.pending or self._closed:
            return False
        if not self.supported:
            self.message = tr("当前会话没有可用的 GNOME 系统快捷键后端")
            self.changed.emit()
            return False
        self.pending = True
        self.conflict = None
        self.message = tr("正在读取或更新 GNOME 快捷键…")
        self.changed.emit()

        def run():
            error = None
            note = None
            try:
                note = operation(*args, **kwargs)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                error = exc
            try:
                actual = self.backend.installed()
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                actual, error = None, error or exc
            return self.registry.enabled, actual, error, note

        future = self._worker.submit(run)

        def relay(done):
            try:
                self._settled.emit(done.result())
            except RuntimeError:
                pass

        future.add_done_callback(relay)
        return True

    @Slot(object)
    def _receive(self, result):
        if self._closed:
            return
        self.enabled, active, error, note = result
        self.pending = False
        if active is not None:
            self._trigger_keys = {action: key for action, key in self._trigger_keys.items()
                                  if active.get(action) == key}
            self.triggered = set(self._trigger_keys)
            self.active = active
        self.conflict = error if isinstance(error, ShortcutConflict) else None
        self.message = str(error) if error else note or (tr("已写入 GNOME，请按键验证") if self.active else tr("全局键未注册"))
        self.changed.emit()

    def received(self, action):
        key = self.active.get(action) or (self.registry.confirmed.get(action) if self.accepts(action) else None)
        if key:
            self._trigger_keys[action] = key
            self.triggered.add(action)
            self.changed.emit()

    def accepts(self, action):
        return action in self.active or (self.pending and self.enabled and action in self.registry.confirmed)

    def shutdown(self):
        self._closed = True
        if self.supported and (self.registry.enabled or self.active or self.registry.suspended or self.pending):
            cleanup = self._worker.submit(self.registry.deactivate, permanent=False)
            try:
                cleanup.result()
            except (OSError, ValueError, subprocess.SubprocessError):
                # The journal lets the next process repair a failed cleanup.
                pass
        self._worker.shutdown()
