"""Migrate private development profiles and explicitly authorized registration."""

import json
import os
import re
from contextlib import ExitStack
from dataclasses import asdict, replace
from pathlib import Path

from .config import AppPaths, _check_private_directory, atomic_text, read_regular_text
from .identity import HOTKEY_ACTIONS, LEGACY_ID
from .transport import InstanceLock, instance_paths

PROFILE_MARKER = "development-profile-v1.json"
INTEGRATION_MARKER = "development-integration-v1.json"


def _publish(path, text):
    try:
        atomic_text(path, text, create_only=True)
    except FileExistsError:
        return False
    return True


def _profile(env, paths):
    from .preferences import PreferencesStore, SCHEMA
    from .services.ocr_config import OcrConfigStore
    from .services.output import pictures_directory

    marker = paths.config / PROFILE_MARKER
    if marker.is_file():
        return
    legacy = AppPaths.from_environment(env, app_id=LEGACY_ID)
    pending = {}
    previous_autostart = False
    settings_name = paths.config / "settings.json"
    if os.path.lexists(legacy.config):
        _check_private_directory(legacy.config)
        settings = legacy.config / "settings.json"
        if os.path.lexists(settings) and not os.path.lexists(settings_name):
            old = PreferencesStore(settings)
            if old.warning:
                raise ValueError("旧版设置未通过校验，请修复后重新启动")
            previous_autostart = old.current.autostart
            prefs = replace(old.current, autostart=False)
            if not prefs.save_directory:
                previous = pictures_directory() / "ScreenCapture"
                if previous.is_dir():
                    prefs = replace(prefs, save_directory=str(previous))
            pending[settings_name] = json.dumps(
                {"schema": SCHEMA, "settings": asdict(prefs)}, ensure_ascii=False) + "\n"
        ocr = legacy.config / "ocr.json"
        if os.path.lexists(ocr) and not os.path.lexists(paths.config / ocr.name):
            store = OcrConfigStore(ocr)
            if store.damaged:
                raise ValueError("旧版 OCR 配置未通过校验，请修复后重新启动")
            pending[paths.config / ocr.name] = json.dumps(
                {"schema": 1, **asdict(store.current)}, ensure_ascii=False) + "\n"
    if os.path.lexists(legacy.state):
        _check_private_directory(legacy.state)
        last = legacy.state / "last-save-directory"
        if os.path.lexists(last) and not os.path.lexists(paths.state / last.name):
            value = read_regular_text(last, 4097)
            if Path(value.removesuffix("\n")).is_absolute():
                pending[paths.state / last.name] = value
    copied_settings = False
    # Publish settings after the other independent inputs have passed validation.
    for path in sorted(pending, key=lambda path: path == settings_name):
        if _publish(path, pending[path]) and path == settings_name:
            copied_settings = True
    _publish(marker, json.dumps({"imported_settings": copied_settings,
                                 "previous_autostart": previous_autostart}) + "\n")


def migrate_profile(env, paths):
    """Import validated data once. The existing destination always wins."""
    if (paths.config / PROFILE_MARKER).is_file():
        return
    lock = InstanceLock(paths.config / "profile-migration.lock")
    try:
        if not lock.try_acquire():
            return
        _profile(env, paths)
    finally:
        lock.close()


def _stopped_instances(paths, session, stack):
    paths.check_runtime(create=True)
    current, _endpoint = instance_paths(paths.runtime, session)
    files = {current, *(path for path in paths.runtime.iterdir()
                       if re.fullmatch(r"[a-f0-9]{16}\.lock", path.name))}
    for path in sorted(files):
        lock = InstanceLock(path)
        stack.callback(lock.close)
        if not lock.try_acquire():
            raise OSError("请先退出所有正在运行的新旧 KuroCapture 实例")


def transfer_integration(env, paths, session):
    """Move only owned legacy registrations after the user's explicit confirmation."""
    from .desktop_entry import LEGACY_MARKER, _owned_autostart, autostart_path, set_autostart
    from .platform.shortcuts import GnomeShortcuts
    from .preferences import PreferencesStore, normalize_shortcut
    from .services.hotkeys import ShortcutRegistry

    legacy = AppPaths.from_environment(env, app_id=LEGACY_ID)
    paths.prepare_storage()
    with ExitStack() as locks:
        for profile in (legacy, paths):
            _stopped_instances(profile, session, locks)
        migrate_profile(env, paths)
        marker = paths.config / INTEGRATION_MARKER
        try:
            plan = json.loads(read_regular_text(marker, 16384))
        except FileNotFoundError:
            plan = None
        except (ValueError, RecursionError) as error:
            raise ValueError("系统集成迁移记录无效") from error
        if plan is not None and not isinstance(plan, dict):
            raise ValueError("系统集成迁移记录无效")
        if plan is not None and plan.get("done") is True:
            return

        old_backend = GnomeShortcuts(legacy=True)
        old = ShortcutRegistry(legacy.state / "shortcuts.json", old_backend)
        new_path = paths.state / "shortcuts.json"
        if old.error or old.suspended:
            raise OSError("请先在旧版中解除第三方快捷键替换或修复快捷键状态")
        old_start = autostart_path(env, legacy=True)
        has_autostart = os.path.lexists(old_start)
        if has_autostart:
            _owned_autostart(old_start, LEGACY_MARKER)

        if plan is None:
            imported = json.loads(read_regular_text(paths.config / PROFILE_MARKER, 1024))
            plan = {"bindings": old.confirmed if old.enabled and not os.path.lexists(new_path) else {},
                    "autostart": bool(imported["imported_settings"] and
                                      (has_autostart or imported.get("previous_autostart")))}
            atomic_text(marker, json.dumps(plan) + "\n")

        bindings = plan.get("bindings")
        if (not isinstance(bindings, dict) or set(bindings) - set(HOTKEY_ACTIONS)
                or not all(isinstance(key, str) and normalize_shortcut(key) == key for key in bindings.values())
                or type(plan.get("autostart")) is not bool):
            raise ValueError("系统集成迁移记录无效")
        supported = old_backend.supported()
        if (old.enabled or bindings) and not supported:
            raise OSError("请在 GNOME 会话内迁移旧版快捷键")
        if supported and (old.enabled or old_backend.installed()):
            old.deactivate(permanent=True)
        if bindings and not os.path.lexists(new_path):
            new = ShortcutRegistry(new_path, GnomeShortcuts())
            new.apply(bindings)
        if plan["autostart"]:
            settings = PreferencesStore(paths.config / "settings.json")
            if settings.warning:
                raise OSError("现有设置无效，无法迁移自启动")
            target = autostart_path(env)
            existed = os.path.lexists(target)
            set_autostart(env, True)
            try:
                settings.save(asdict(replace(settings.current, autostart=True)))
            except BaseException:
                if not existed:
                    set_autostart(env, False)
                raise
        if has_autostart:
            set_autostart(env, False, legacy=True)
        atomic_text(marker, '{"done": true}\n')
