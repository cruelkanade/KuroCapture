import ast
from dataclasses import replace

import pytest

from kurocapture.platform.shortcuts import BASE, MEDIA, GnomeShortcuts, ShortcutConflict
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.services.hotkeys import DesktopShortcuts, ShortcutRegistry


class Settings:
    def __init__(self):
        self.root = []
        self.values = {}
        self.system = ""
        self.fail_once = None

    def __call__(self, command):
        operation, schema, *args = command
        if operation == "list-recursively":
            return self.system if schema == MEDIA else ""
        key, *value = args
        path = schema.split(":", 1)[-1]
        if operation == "get":
            return repr(self.root if schema == MEDIA else self.values.get((path, key), ""))
        if self.fail_once == key:
            self.fail_once = None
            raise OSError("injected GNOME error")
        if schema == MEDIA:
            self.root = ast.literal_eval(value[0])
        else:
            self.values[path, key] = ast.literal_eval(value[0])
        return ""

    def custom(self, label, name, key):
        path = BASE + label + "/"
        self.root.append(path)
        self.values[path, "name"] = name
        self.values[path, "binding"] = key
        return path


def test_f1_f2_f3_defaults_and_existing_schema(tmp_path):
    assert DesktopShortcuts.desired(Preferences()) == {"capture": "F1", "restore-last": "F2", "delay": "F3"}
    path = tmp_path / "settings.json"
    path.write_text('{"schema":1,"settings":{"global_capture":"Ctrl+J","global_pin":"Ctrl+P"}}')
    config = PreferencesStore(path).current
    assert (config.global_capture, config.global_restore, config.global_pin) == ("Ctrl+J", "F2", "Ctrl+P")


def test_confirmed_registry_updates_only_its_paths_and_restores_consent(tmp_path):
    settings = Settings()
    unrelated = settings.custom("foreign", "PDF", "F7")
    backend = GnomeShortcuts(settings)
    state = tmp_path / "shortcuts.json"
    registry = ShortcutRegistry(state, backend)
    before = DesktopShortcuts.desired(Preferences())
    registry.apply(before)
    assert backend.installed() == before and unrelated in settings.root
    after = DesktopShortcuts.desired(replace(Preferences(), global_capture="Ctrl+F3", global_restore=""))
    registry.apply(after)
    assert backend.installed() == after
    registry.deactivate(permanent=False)
    assert settings.root == [unrelated]
    restored = ShortcutRegistry(state, backend)
    restored.recover()
    assert backend.installed() == after
    restored.deactivate(permanent=True)
    restored.recover()
    assert not restored.enabled and settings.root == [unrelated]


def test_conflict_confirmation_rollback_and_crash_recovery(tmp_path):
    settings = Settings()
    kapture = settings.custom("existing", "Kapture screenshot", "F1")
    other = settings.custom("unrelated", "VSCode", "F3")
    keys = {"capture": "F1", "restore-last": "F2"}
    backend = GnomeShortcuts(settings)
    path = tmp_path / "shortcuts.json"
    registry = ShortcutRegistry(path, backend)
    original = settings.values.copy()
    with pytest.raises(ShortcutConflict) as error:
        registry.apply(keys)
    assert settings.root == [kapture, other] and not path.exists()
    approval = error.value.replaceable
    assert len(approval) == 1 and approval[0].name == "Kapture screenshot"
    settings.fail_once = "custom-keybindings"
    with pytest.raises(OSError, match="injected"):
        registry.apply(keys, approval)
    assert settings.root == [kapture, other] and not registry.enabled
    registry.apply(keys, approval)
    assert kapture not in settings.root and all(settings.values[key] == value for key, value in original.items())
    after_crash = ShortcutRegistry(path, backend)
    after_crash.recover()
    assert backend.installed() == keys
    after_crash.deactivate(permanent=True)
    assert settings.root == [kapture, other]
    with pytest.raises(ShortcutConflict) as error:
        registry.apply({"capture": "F3"})
    assert not error.value.replaceable and "VSCode" in str(error.value)


def test_builtin_conflict_is_never_replaced(tmp_path):
    settings = Settings()
    settings.system = f"{MEDIA} help ['F1']"
    registry = ShortcutRegistry(tmp_path / "shortcuts.json", GnomeShortcuts(settings))
    with pytest.raises(ShortcutConflict, match="/help") as error:
        registry.apply({"capture": "F1"})
    assert not error.value.replaceable and settings.root == []


def test_migrate_delay_and_mosaic_defaults_once(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"schema":3,"settings":{"global_delay":"","mosaic_mode":"rectangle","delay_seconds":8}}')
    store = PreferencesStore(path)
    assert not store.warning
    assert (store.current.global_delay, store.current.mosaic_mode, store.current.delay_seconds) == ("F3", "brush", 8)
    store.save({"global_delay": "", "mosaic_mode": "rectangle"})
    store.reload()
    assert (store.current.global_delay, store.current.mosaic_mode) == ("", "rectangle")


def test_preserve_delay_customization_and_prior_f3_assignments(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"schema":3,"settings":{"global_delay":"Ctrl+F8"}}')
    assert PreferencesStore(path).current.global_delay == "Ctrl+F8"
    path.write_text('{"schema":3,"settings":{"global_scroll":"F3","global_delay":""}}')
    store = PreferencesStore(path)
    assert not store.warning
    assert (store.current.global_scroll, store.current.global_delay) == ("F3", "")
    with pytest.raises(ValueError):
        store.save({"global_scroll": "F3", "global_delay": "F3"})
