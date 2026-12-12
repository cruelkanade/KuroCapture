"""Versioned, validated desktop preferences and their independent XDG store."""

import json
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .i18n import tr
from .config import atomic_text, read_regular_text

SCHEMA = 3
DEFAULTS_REVISION = 2
DEFAULT_ACCENT = "#e9a1bd"
UI_SCALES = (75, 100, 125, 150, 175, 200)
CHOICES = {
    "settings_scale": UI_SCALES, "toolbar_scale": UI_SCALES,
    "language": ("system", "zh_CN", "en"),
    "theme": ("system", "light", "dark"), "mosaic_mode": ("rectangle", "brush"),
    "pin_close": ("double-click", "menu"), "ocr_mode": ("fast", "enhanced"),
    "pin_position": ("original", "center", "cursor"),
    "ocr_provider": ("tesseract", "rapidocr", "external", "local", "remote"),
    "ocr_language": ("auto", "eng", "chi_sim", "chi_tra", "chi_sim+eng", "chi_tra+eng", "jpn", "ita"),
    "save_format": ("png", "jpg"), "name_rule": ("timestamp", "short"),
    "notifications": ("errors", "simple", "full"),
}
RANGES = {
    "border_width": (1, 8), "mask_opacity": (0, 95), "annotation_width": (1, 100),
    "mosaic_block": (2, 96), "brush_diameter": (2, 300), "pin_size": (20, 100),
    "ocr_timeout": (1, 60), "jpeg_quality": (1, 100),
    "scroll_interval": (60, 300), "scroll_header": (0, 1000), "scroll_footer": (0, 1000),
    "pin_opacity": (20, 100),
    "delay_seconds": (1, 120),
    "gif_fps": (2, 20), "gif_seconds": (1, 60),
    "cache_size_mib": (8, 1024), "cache_days": (1, 90),
    "backup_size_mib": (8, 4096), "backup_days": (1, 365), "backup_count": (1, 500),
}
LOCAL_KEYS = {
    "key_copy": "复制", "key_save": "保存", "key_quick": "快速保存", "key_pin": "贴图",
    "key_ocr": "OCR", "key_undo": "撤销", "key_redo": "重做",
}
GLOBAL_ACTIONS = {
    "global_capture": "capture", "global_restore": "restore-last", "global_scroll": "long-capture",
    "global_pin": "pin-clipboard", "global_recapture": "recapture-last", "global_restore_pin": "restore-pin",
    "global_pass": "toggle-pin-input", "global_delay": "delay",
}
GLOBAL_KEYS = dict(zip(GLOBAL_ACTIONS, ("区域截图", "恢复上一次截图", "手动长截图", "剪贴板贴图",
                                      "重截上一次区域", "恢复已关闭贴图", "切换贴图鼠标穿透", "延时截图")))


@dataclass(frozen=True)
class Preferences:
    theme: str = "system"
    language: str = "system"
    settings_scale: int = 100
    toolbar_scale: int = 100
    accent_color: str = DEFAULT_ACCENT
    border_color: str = ""
    border_width: int = 1
    mask_opacity: int = 57
    handles: bool = True
    magnifier: bool = True
    window_hover: bool = True
    double_click_copy: bool = True
    capture_cursor: bool = False
    annotation_color: str = "#ff535d"
    annotation_width: int = 4
    mosaic_mode: str = "brush"
    mosaic_block: int = 10
    brush_diameter: int = 46
    pin_size: int = 80
    pin_position: str = "original"
    pin_opacity: int = 100
    pin_pass: bool = False
    pin_close: str = "double-click"
    pin_copy_on_create: bool = False
    ocr_provider: str = "tesseract"
    ocr_language: str = "auto"
    ocr_mode: str = "fast"
    ocr_timeout: int = 15
    save_directory: str = ""
    save_format: str = "png"
    name_rule: str = "timestamp"
    jpeg_quality: int = 92
    quick_enabled: bool = True
    remember_save_directory: bool = True
    autostart: bool = False
    cache_directory: str = ""
    backup_directory: str = ""
    cache_size_mib: int = 384
    cache_days: int = 7
    backup_size_mib: int = 256
    backup_days: int = 30
    backup_count: int = 30
    backup_screenshots: bool = False
    gif_fps: int = 10
    gif_seconds: int = 25
    gif_cursor: bool = False
    notifications: str = "errors"
    delay_seconds: int = 5
    scroll_interval: int = 100
    scroll_header: int = 0
    scroll_footer: int = 0
    global_capture: str = "F1"
    global_restore: str = "F2"
    global_scroll: str = ""
    global_pin: str = ""
    global_recapture: str = ""
    global_restore_pin: str = ""
    global_pass: str = ""
    global_delay: str = "F3"
    key_copy: str = "Ctrl+C"
    key_save: str = "Ctrl+S"
    key_quick: str = "Ctrl+Shift+S"
    key_pin: str = "Ctrl+T"
    key_ocr: str = "Shift+C"
    key_undo: str = "Ctrl+Z"
    key_redo: str = "Ctrl+Y"


def settings_payload(preferences):
    # Keep schema 3 readable on rollback. A saved empty key is now an explicit choice.
    return {"schema": SCHEMA, "defaults_revision": DEFAULTS_REVISION, "settings": asdict(preferences)}


def normalize_shortcut(text: str, *, local=False) -> str:
    if not text:
        return ""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence
    sequence = QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)
    modifiers = (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier |
                 Qt.KeyboardModifier.MetaModifier | Qt.KeyboardModifier.ShiftModifier)
    key = Qt.Key
    if sequence.count() != 1 or sequence[0].key() == key.Key_unknown:
        raise ValueError(tr("请输入单组快捷键"))
    if (not sequence[0].keyboardModifiers() & modifiers
            and (local or not key.Key_F1 <= sequence[0].key() <= key.Key_F35)):
        raise ValueError(tr("请输入带修饰键的组合，全局快捷键可使用单个功能键"))
    if sequence[0].toCombined() == QKeySequence("Ctrl+A")[0].toCombined():
        raise ValueError(tr("Ctrl+A 保留给当前屏全选"))
    if local and sequence[0].key() in (key.Key_Left, key.Key_Up, key.Key_Right, key.Key_Down,
                                        key.Key_Enter, key.Key_Return, key.Key_Escape):
        raise ValueError(tr("方向键、Enter 和 Esc 保留给选区操作"))
    return sequence.toString(QKeySequence.SequenceFormat.PortableText)


def _checked(name, value, default):
    if type(value) is not type(default):
        raise ValueError(tr("类型不匹配"))
    if name in CHOICES and value not in CHOICES[name]:
        raise ValueError(tr("选项不受支持"))
    if name in RANGES and not RANGES[name][0] <= value <= RANGES[name][1]:
        raise ValueError(tr("数值超出范围"))
    if name in ("accent_color", "border_color", "annotation_color"):
        if (value or name != "border_color") and not re.fullmatch(r"#[\da-fA-F]{6}", value, re.ASCII):
            raise ValueError(tr("颜色应为 #RRGGBB"))
        return value.lower()
    if name in ("save_directory", "cache_directory", "backup_directory") and value:
        if len(value.encode()) > 4096 or any(ord(char) < 32 for char in value):
            raise ValueError(tr("保存目录无效"))
        path = Path(value).expanduser()
        if not path.is_absolute() or (path.exists() and not path.is_dir()):
            raise ValueError(tr("保存目录须为绝对目录"))
        return str(path)
    if name in LOCAL_KEYS or name in GLOBAL_KEYS:
        return normalize_shortcut(value, local=name in LOCAL_KEYS)
    return value


def validate_preferences(values, *, repair=False):
    default = Preferences()
    data = {}
    notes = []
    used = {}
    for field in fields(default):
        name = field.name
        fallback = getattr(default, name)
        try:
            value = _checked(name, values.get(name, fallback), fallback)
            # An older shortcut takes priority over an implicit delay binding.
            if name == "global_delay" and name not in values and value in used:
                value = ""
            if value and name in (LOCAL_KEYS | GLOBAL_KEYS):
                if value in used:
                    raise ValueError(tr("{v0} 与 {v1} 冲突", v0=value, v1=used[value]))
                used[value] = tr((LOCAL_KEYS | GLOBAL_KEYS)[name])
        except (ValueError, OSError, RuntimeError) as error:
            if not repair:
                label = tr((LOCAL_KEYS | GLOBAL_KEYS).get(name, name))
                raise ValueError(f"{label}: {error}") from error
            notes.append(f"{name}：{error}")
            value = "" if name in (LOCAL_KEYS | GLOBAL_KEYS) and fallback in used else fallback
            if value and name in (LOCAL_KEYS | GLOBAL_KEYS):
                used[value] = tr((LOCAL_KEYS | GLOBAL_KEYS)[name])
        data[name] = value
    return Preferences(**data), notes


class PreferencesStore:
    def __init__(self, path: Path):
        self.path = path
        self.current = Preferences()
        self.warning = ""
        self.reload()

    def reload(self):
        self.warning = ""
        self.current = Preferences()
        try:
            raw = json.loads(read_regular_text(self.path, 65536))
            if not isinstance(raw, dict):
                raise ValueError(tr("配置格式无效"))
            schema = raw.get("schema", 0)
            if type(schema) is not int or schema not in (0, 1, 2, SCHEMA):
                raise ValueError(tr("配置版本不受支持"))
            values = raw if schema == 0 else raw.get("settings")
            if not isinstance(values, dict):
                raise ValueError(tr("设置内容无效"))
            if raw.get("defaults_revision", 1) == 1:
                # Older releases serialized both defaults even when left untouched.
                if values.get("mosaic_mode") == "rectangle":
                    del values["mosaic_mode"]
                if values.get("global_delay") == "":
                    del values["global_delay"]
            # Existing profiles began with a Chinese-only interface.
            if "language" not in values:
                values = {**values, "language": "zh_CN"}
            self.current, notes = validate_preferences(values, repair=True)
            if notes:
                self.warning = tr("部分设置已使用默认值。 ") + "；".join(notes)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, RecursionError) as error:
            self.warning = tr("配置读取失败，正在使用默认值。 {v0}", v0=error)

    def save(self, values):
        verified, _ = validate_preferences(values)
        atomic_text(self.path, json.dumps(settings_payload(verified), ensure_ascii=False, indent=2) + "\n")
        self.current = verified
        self.warning = ""
        return verified
