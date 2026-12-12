"""A reusable settings window with sidebar navigation and live appearance preview."""

import os
import json
import shutil
import subprocess
from dataclasses import asdict, replace
from pathlib import Path
from threading import Thread

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QColorDialog, QComboBox, QFileDialog,
    QFormLayout, QHBoxLayout, QKeySequenceEdit, QLabel, QLayout, QLineEdit, QListWidget, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from ..i18n import tr
from ..config import atomic_text, read_regular_text
from ..desktop_entry import launcher_command, set_autostart
from ..identity import APP_NAME, APP_VERSION
from ..platform.shortcuts import system_bindings
from ..preferences import (
    CHOICES, DEFAULT_ACCENT, GLOBAL_ACTIONS, GLOBAL_KEYS, LOCAL_KEYS, RANGES, Preferences,
    _checked, normalize_shortcut, validate_preferences,
)
from ..services.ocr import TesseractEngine
from ..services.ocr_config import OcrConfigStore, PROVIDERS
from ..services.ocr_providers import SecretVault
from ..services.output import default_directory
from ..services.storage import MIB, available_directory
from .scale import FlowLayout, UiScale
from .sky import Brand, Choices, Heading, Restore, Swatch, Tabs
from .ocr_settings import OcrSettingsPanel
from .theme import apply_theme, current_theme, style_widget
from .tray import app_icon, tray_status

PAGES = ("常规", "快捷键", "外观", "截图", "贴图", "OCR", "存储", "长截图", "诊断", "GIF", "关于")
ACCENT_PRESETS = (("樱花粉", DEFAULT_ACCENT), ("雾霾蓝", "#7cabe4"), ("紫罗兰", "#ae99dc"),
                  ("珊瑚橙", "#e7a274"), ("石墨灰", "#a9aeb9"), ("薄荷绿", "#7dc4ae"))
LABELS = {
    "ocr_provider": tuple(PROVIDERS.values()),
    "language": ("跟随系统", "简体中文", "English"),
    "theme": ("跟随系统", "浅色", "深色"), "mosaic_mode": ("矩形", "自由画笔"),
    "pin_close": ("双击关闭", "仅菜单关闭"), "pin_position": ("原截图位置", "屏幕居中", "鼠标当前位置"),
    "ocr_mode": ("快速", "增强"),
    "ocr_language": ("自动", "英文", "简体中文", "繁体中文", "简体中文＋英文",
                     "繁体中文＋英文", "日语", "意大利语"),
    "save_format": ("PNG（无损）", "JPEG（有损）"), "name_rule": ("日期与微秒", "短名与序号"),
    "notifications": ("仅异常", "简洁通知", "完整通知"),
}


class AppearancePreview(QWidget):
    """Use the same motif and settings as the live capture overlay."""

    def __init__(self):
        super().__init__()
        self.values = asdict(Preferences())
        self.setMinimumHeight(155)

    def paintEvent(self, _event):
        v = self.values
        theme = current_theme(v.get("theme"), v.get("accent_color"))
        accent = QColor(v.get("border_color") or theme.selection_accent)
        if not accent.isValid():
            accent = QColor(theme.selection_accent)
        w, h = self.width(), self.height()
        box = QRectF(w*.21, h*.23, w*.55, h*.54)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillRect(self.rect(), QColor(theme.field))
            painter.fillRect(QRectF(12, 12, w - 24, 22), QColor(theme.hover))
            painter.fillRect(QRectF(14, 43, w * .13, h - 55), QColor(theme.active))
            painter.fillRect(box.adjusted(8, 8, -8, -8), QColor(theme.active))
            alpha = round(v.get("mask_opacity", 57)*2.55)
            for outside in (QRectF(0, 0, w, box.top()), QRectF(0, box.bottom(), w, h-box.bottom()),
                            QRectF(0, box.top(), box.left(), box.height()),
                            QRectF(box.right(), box.top(), w-box.right(), box.height())):
                painter.fillRect(outside, QColor(11, 23, 32, alpha))
            painter.setPen(QPen(accent, v.get("border_width", 1)))
            painter.drawRect(box)
            if v.get("handles"):
                painter.setBrush(QColor(theme.field))
                for x, y in ((box.left(), box.top()), (box.right(), box.top()),
                             (box.left(), box.bottom()), (box.right(), box.bottom()),
                             (box.center().x(), box.top()), (box.center().x(), box.bottom()),
                             (box.left(), box.center().y()), (box.right(), box.center().y())):
                    painter.drawRoundedRect(QRectF(x-3.5, y-3.5, 7, 7), 2, 2)
            painter.setPen(QColor(theme.ink))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, tr("选区预览"))
            if v.get("magnifier"):
                side = min(45, w*.19)
                loupe = QRectF(w-side-12, h-side-12, side, side)
                painter.fillRect(loupe, QColor(theme.panel))
                painter.setPen(QPen(accent))
                painter.drawRect(loupe)
                painter.drawLine(loupe.left()+7, loupe.center().y(), loupe.right()-7, loupe.center().y())
                painter.drawLine(loupe.center().x(), loupe.top()+7, loupe.center().x(), loupe.bottom()-7)


class FooterStatus(QLabel):
    def __init__(self):
        super().__init__()
        self.message = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def setText(self, message):
        self.message = message
        self.setToolTip(message)
        self._elide()

    def _elide(self):
        super().setText(self.fontMetrics().elidedText(" ".join(self.message.splitlines()),
                                                     Qt.TextElideMode.ElideRight, max(1, self.width())))

    def resizeEvent(self, event):
        self._elide()
        super().resizeEvent(event)


class SettingsWindow(QWidget):
    applied = Signal(object)
    detected = Signal(object)
    languages = Signal(object)
    maintenance = Signal(str)

    def __init__(self, store, ocr_store=None, vault=None):
        super().__init__()
        self.store = store
        self.ocr_store = ocr_store or OcrConfigStore(store.path.with_name("ocr.json"))
        self.ocr_vault = vault or SecretVault()
        self.controls = {}
        self._languages_engine = None
        self._closed = False
        self._installed = None
        self.shortcuts = None
        self.storage = None
        self._size_path = None
        self._current_scale = None
        self._dirty = set()
        self._saving = False
        self._previewing_color = False
        self._save_timer = QTimer(self, singleShot=True)
        self._save_timer.timeout.connect(self._autosave)
        self._status_timer = QTimer(self, singleShot=True, interval=1800)
        self._status_timer.timeout.connect(self._clear_saved)
        self.setObjectName("settingsWindow")
        self.setProperty("captureVisibleContent", True)
        self.setProperty("restoreAfterCapture", True)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(980, 685)
        self.setMinimumSize(340, 270)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.brand = Brand(self)
        self.brand.close_button.setAccessibleName(tr("关闭设置"))
        self.brand.close_button.setToolTip(tr("关闭设置"))
        root.addWidget(self.brand)
        self.sky_theme = current_theme()
        self.sliders = {}
        self.choices = {}
        self.swatch_rows = {}
        content = QHBoxLayout()
        content.setSpacing(0)
        root.addLayout(content, 1)
        sidebar = QWidget()
        sidebar.setObjectName("settingsSidebar")
        self.sidebar = sidebar
        sidebar.setFixedWidth(166)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 8, 12, 8)
        self.nav = QListWidget()
        self.nav.setItemDelegate(Tabs(self))
        self.nav.setMouseTracking(True)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setWordWrap(True)
        self.nav.addItems([tr(page) for page in PAGES])
        for i in range(self.nav.count()):
            self.nav.item(i).setToolTip(self.nav.item(i).text())
        side.addWidget(self.nav)
        content.addWidget(sidebar)
        self.stack = QStackedWidget()
        content.addWidget(self.stack, 1)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.page_forms = []
        self._build_pages()
        self.nav.setCurrentRow(0)
        self.nav.currentRowChanged.connect(self._page_selected)
        footer = QWidget()
        footer.setObjectName("settingsFooter")
        actions = self.footer_actions = QHBoxLayout(footer)
        actions.setContentsMargins(18, 8, 18, 8)
        actions.setSpacing(6)
        self.status = FooterStatus()
        self.status.setMinimumWidth(54)
        actions.addWidget(self.status, 1)
        reset = Restore(tr("恢复默认"))
        reset.setObjectName("settingsReset")
        reset.clicked.connect(self.restore_defaults)
        actions.addWidget(reset)
        root.addWidget(footer)
        self.detected.connect(self._detected, Qt.ConnectionType.QueuedConnection)
        self.languages.connect(self._languages_done, Qt.ConnectionType.QueuedConnection)
        QApplication.styleHints().colorSchemeChanged.connect(self._refresh)
        self._layout_metrics = [(layout, layout.getContentsMargins(), layout.spacing())
                                for layout in self.findChildren(QLayout)
                                if isinstance(layout, FlowLayout) or layout.metaObject().className() in (
                                    "QVBoxLayout", "QHBoxLayout", "QFormLayout")]
        for label in self.findChildren(QLabel):
            if label.text():
                label.setWordWrap(True)
        self.fill(store.current)
        self._connect_autosave()

    def _connect_autosave(self):
        for key, widget in self.controls.items():
            if isinstance(widget, QLineEdit):
                signal = widget.editingFinished if key.endswith("_directory") else widget.textChanged
                delay = 0 if key.endswith("_directory") else 350
                if key.endswith("_directory"):
                    widget.textChanged.connect(lambda *_args, name=key: self._dirty.add(name))
            elif isinstance(widget, QKeySequenceEdit):
                signal, delay = widget.editingFinished, 0
                widget.keySequenceChanged.connect(lambda *_args, name=key: self._dirty.add(name))
            elif isinstance(widget, QSpinBox):
                signal, delay = widget.valueChanged, 180
            elif isinstance(widget, QComboBox):
                signal, delay = widget.currentIndexChanged, 0
            else:
                signal, delay = widget.toggled, 0
            signal.connect(lambda *_args, name=key, ms=delay: self._queue_save(name, ms))

    def _queue_save(self, key, delay):
        if not self._saving:
            self._dirty.add(key)
            self._save_timer.start(delay)

    def _autosave(self):
        if self._dirty and not self._previewing_color:
            self.save()

    def _clear_saved(self):
        if self.status.message == tr("已保存"):
            self.status.setText("")

    def show_saved(self):
        self.status.setText(tr("已保存"))
        self._status_timer.start()

    def attach_window_state(self, path):
        self._size_path = path
        try:
            data = json.loads(read_regular_text(path, 128))
            width, height = data if isinstance(data, list) and len(data) == 2 else (0, 0)
            if all(type(value) is int and 200 <= value <= 8192 for value in (width, height)):
                screen = self.screen().availableGeometry()
                self.resize(min(width, screen.width()), min(height, screen.height()))
        except (OSError, ValueError, RecursionError):
            pass

    def _remember_size(self):
        if self._size_path is not None and not self.isMinimized() and not self.isMaximized():
            try:
                atomic_text(self._size_path, json.dumps([self.width(), self.height()]) + "\n")
            except OSError:
                pass

    def hideEvent(self, event):
        if not self.property("captureHiding"):
            self._remember_size()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._save_timer.stop()
        if self._dirty and not self._closed and self.save() is False:
            event.ignore()
            return
        super().closeEvent(event)

    def resizeEvent(self, event):
        scale = self._current_scale
        if scale is not None:
            self._fit_window(scale)
        super().resizeEvent(event)

    def _fit_window(self, scale):
        self.sidebar.setFixedWidth(min(scale.px(206), max(94, self.width()//3)))
        self.brand.setVisible(self.height() >= 390)
        x = min(scale.px(18), max(6, self.width()//45)) if self.width() < 500 else scale.px(18)
        y = min(scale.px(8), 6) if self.height() < 390 else scale.px(8)
        self.footer_actions.setContentsMargins(x, y, x, y)

    def present(self, about=False):
        if about:
            self.nav.setCurrentRow(PAGES.index("关于"))
        self.tray_note.setText(tray_status())
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _page(self, title):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        page = QWidget()
        scroll.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(21, 12, 24, 18)
        heading = Heading(title)
        layout.addWidget(heading)
        form = QFormLayout()
        self.page_forms.append(form)
        form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        layout.addLayout(form)
        layout.addStretch()
        self.stack.addWidget(scroll)
        return form

    def _add(self, form, name, label, widget):
        self.controls[name] = widget
        if name in ("theme", "handles", "magnifier", "window_hover", "double_click_copy",
                    "autostart", "pin_pass", "pin_copy_on_create"):
            labels = ([widget.itemText(i) for i in range(widget.count())] if name == "theme"
                      else [tr("开启"), tr("关闭")])
            field = self.choices[name] = Choices(widget, labels)
        elif name in ("mask_opacity", "border_width", "pin_opacity", "pin_size", "jpeg_quality",
                      "gif_fps", "gif_seconds", "annotation_width", "mosaic_block", "brush_diameter"):
            field = QWidget()
            row = QHBoxLayout(field)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(18)
            slider = self.sliders[name] = QSlider(Qt.Orientation.Horizontal)
            slider.setAccessibleName(label)
            slider.setRange(widget.minimum(), widget.maximum())
            slider.valueChanged.connect(widget.setValue)
            widget.valueChanged.connect(slider.setValue)
            row.addWidget(slider, 1)
            row.addWidget(widget)
        else:
            field = widget
        form.addRow(label, field)
        return widget

    def _choice(self, form, name, label):
        combo = QComboBox()
        titles = LABELS.get(name) or [f"{value}%" for value in CHOICES[name]]
        for title, value in zip(titles, CHOICES[name]):
            combo.addItem(title if name == "language" and value == "zh_CN" else tr(title), value)
        return self._add(form, name, label, combo)

    def _flag(self, form, name, label):
        return self._add(form, name, label, QCheckBox())

    def _spin(self, form, name, label, suffix=""):
        box = QSpinBox()
        box.setRange(*RANGES[name])
        box.setSuffix(suffix)
        box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        return self._add(form, name, label, box)

    def _color(self, form, name, label, placeholder=""):
        widget = QWidget()
        row = FlowLayout(widget, (0, 0, 0, 0), 6)
        entry = QLineEdit()
        entry.setPlaceholderText(placeholder or "#RRGGBB")
        self.controls[name] = entry
        if name in ("border_color", "annotation_color"):
            entry.setObjectName("swatchValue")
            entry.setToolTip(placeholder or "#RRGGBB")
            swatches = self.swatch_rows[name] = []
            for color in ("#00baf3", "#ff535d", "#ffcf2d", "#36d995", "#8172fd", "#f58abb", "#34465a"):
                swatch = Swatch(color)
                swatch.clicked.connect(lambda _checked=False, value=color: entry.setText(value))
                swatches.append(swatch)
                row.addWidget(swatch)
            entry.textChanged.connect(lambda _: self._mark_swatches())
        row.addWidget(entry)
        button = QPushButton(tr("选色"))

        def choose():
            theme = current_theme(self.controls["theme"].currentData(), self.controls["accent_color"].text())
            fallback = {"border_color": theme.selection_accent, "accent_color": theme.accent,
                        "annotation_color": Preferences().annotation_color}[name]
            start = entry.text()
            color = QColor(start)
            dialog = QColorDialog(color if color.isValid() else QColor(fallback), self)
            dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog)
            apply_theme(dialog, theme, UiScale(self.controls["settings_scale"].currentData()))
            if name == "accent_color":
                dialog.currentColorChanged.connect(lambda value: entry.setText(value.name()))
            self._previewing_color = True
            try:
                if dialog.exec():
                    entry.setText(dialog.selectedColor().name())
                elif name == "accent_color":
                    entry.setText(start)
            finally:
                self._previewing_color = False
                if self._dirty:
                    self._save_timer.start(350)
            dialog.deleteLater()

        button.clicked.connect(choose)
        row.addWidget(button)
        form.addRow(label, widget)
        return entry

    def _accent_presets(self, form, entry):
        widget = QWidget()
        row = FlowLayout(widget, (0, 0, 0, 0), 6)
        self.accent_presets = QComboBox()
        self.accent_presets.addItem(tr("自定义"), None)
        for label, color in ACCENT_PRESETS:
            self.accent_presets.addItem(tr(label), color)

        def select(index):
            if color := self.accent_presets.itemData(index):
                entry.setText(color)

        self.accent_presets.activated.connect(select)
        reset = QPushButton(tr("恢复默认强调色"))
        reset.clicked.connect(lambda: entry.setText(DEFAULT_ACCENT))
        row.addWidget(self.accent_presets)
        row.addWidget(reset)
        form.addRow(tr("常用颜色"), widget)

    def _note(self, form, text):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setObjectName("settingsNote")
        form.addRow(label)
        return label

    def _button(self, form, title, action):
        button = QPushButton(title)
        button.clicked.connect(action)
        form.addRow(button)
        return button

    def _build_pages(self):
        f = self._page(tr("常规"))
        self._choice(f, "language", tr("界面语言"))
        self._choice(f, "notifications", tr("通知"))
        self._flag(f, "autostart", tr("登录后自动后台启动"))
        self._button(f, tr("清除上一次截图"), lambda: self.maintenance.emit("clear-last"))

        f = self._page(tr("快捷键"))
        for key, title in GLOBAL_KEYS.items():
            self._key(f, key, tr(title) + tr("（全局）"))
        self.shortcuts_note = self._note(f, tr("全局快捷键等待桌面后端"))
        self.shortcuts_on = self._button(f, tr("启用或更新快捷键"), self._register_shortcuts)
        self.shortcuts_on.setToolTip(tr("全局快捷键可能覆盖前台应用的按键。"))
        self.shortcuts_off = self._button(f, tr("禁用快捷键"), self._disable_shortcuts)
        self.replace_shortcut = self._button(f, tr("确认暂时替换冲突的 Kapture 绑定"), self._replace_shortcuts)
        self.replace_shortcut.hide()
        self.check_button = self._button(f, tr("检查 GNOME 冲突"), self._check_conflicts)
        self._note(f, tr("选区内"))
        for key, title in LOCAL_KEYS.items():
            self._key(f, key, tr(title))
        self._button(f, tr("恢复快捷键默认值"), self._restore_keys)

        f = self.appearance_form = self._page(tr("界面显示"))
        mode = self._choice(f, "theme", tr("主题"))
        settings_scale = self._choice(f, "settings_scale", tr("设置界面缩放"))
        toolbar_scale = self._choice(f, "toolbar_scale", tr("截图工具栏缩放"))
        toolbar_scale.setToolTip(tr("下次打开截图时生效。"))
        f.addRow(Heading(tr("截图选区")))
        preview_controls = [mode, settings_scale,
                            self._color(f, "border_color", tr("选区边框颜色"), tr("留空使用默认边框色")),
                            self._spin(f, "mask_opacity", tr("遮罩不透明度"), "%"),
                            self._flag(f, "magnifier", tr("显示放大镜")),
                            self._spin(f, "border_width", tr("边框粗细"), " px"),
                            self._flag(f, "handles", tr("显示八向控制点"))]
        f.addRow(Heading(tr("个性化")))
        accent = self._color(f, "accent_color", tr("主题强调色"))
        preview_controls.append(accent)
        self._accent_presets(f, accent)
        self._button(f, tr("恢复默认缩放"), lambda: self._reset_scales(settings_scale, toolbar_scale))
        self.preview = AppearancePreview()
        f.addRow(self.preview)
        for widget in preview_controls:
            signal = (widget.currentIndexChanged if isinstance(widget, QComboBox) else
                      widget.textChanged if isinstance(widget, QLineEdit) else
                      widget.toggled if isinstance(widget, QCheckBox) else widget.valueChanged)
            signal.connect(self._refresh)

        f = self._page(tr("截图"))
        self._spin(f, "delay_seconds", tr("默认延时"), tr(" 秒"))
        self._flag(f, "window_hover", tr("窗口预选与点选"))
        self._flag(f, "double_click_copy", tr("双击选区复制"))
        self._flag(f, "capture_cursor", tr("截图包含鼠标指针"))
        self._color(f, "annotation_color", tr("默认标注颜色"))
        self._spin(f, "annotation_width", tr("默认标注线宽"), " px")
        self._choice(f, "mosaic_mode", tr("马赛克默认模式"))
        self._spin(f, "mosaic_block", tr("马赛克块大小"), " px")
        self._spin(f, "brush_diameter", tr("画笔直径"), " px")

        f = self._page(tr("贴图"))
        self._choice(f, "pin_position", tr("截图贴图放置位置"))
        self._spin(f, "pin_size", tr("初始尺寸上限（屏幕比例）"), "%")
        self._spin(f, "pin_opacity", tr("初始不透明度"), "%")
        self._flag(f, "pin_pass", tr("新贴图默认鼠标穿透"))
        self._choice(f, "pin_close", tr("关闭方式"))
        self._flag(f, "pin_copy_on_create", tr("贴图时同时复制原图"))
        self._note(f, tr("右键菜单始终可复制、保存原始像素与关闭贴图。"))
        self._note(f, tr("穿透时可用托盘菜单或此页解除。"))
        self.pin_input = QPushButton(tr("单张贴图鼠标穿透"))
        f.addRow(self.pin_input)
        self.pin_input.hide()
        self._button(f, tr("切换全部贴图穿透"), lambda: self.maintenance.emit("toggle-pin-input"))
        self._button(f, tr("解除全部贴图穿透"), lambda: self.maintenance.emit("enable-pin-input"))
        self._button(f, tr("恢复最近关闭的贴图"), lambda: self.maintenance.emit("restore-pin"))
        self._button(f, tr("清除已关闭贴图记录"), lambda: self.maintenance.emit("clear-pins"))

        f = self._page("OCR")
        selector = self._choice(f, "ocr_provider", tr("识别引擎"))
        self._choice(f, "ocr_language", tr("默认识别语言"))
        self._choice(f, "ocr_mode", tr("默认识别模式"))
        self._spin(f, "ocr_timeout", tr("识别超时"), tr(" 秒"))
        self.ocr_note = self._note(f, tr("打开此页时查询系统 Tesseract 语言包"))
        self.ocr_settings = OcrSettingsPanel(self.ocr_store, self.ocr_vault, lambda: self.store.current)
        self._ocr_form = f
        f.addRow(self.ocr_settings)
        selector.currentIndexChanged.connect(self._ocr_visibility)

        f = self._page(tr("存储"))
        self._directory_field(f, "save", tr("截图目录"))
        self._directory_field(f, "cache", tr("缓存父目录"))
        self._directory_field(f, "backup", tr("备份父目录"))
        self._choice(f, "name_rule", tr("文件名规则"))
        self._choice(f, "save_format", tr("默认文件格式"))
        self._spin(f, "jpeg_quality", tr("JPEG 质量"))
        self._flag(f, "quick_enabled", tr("启用快速保存"))
        self._flag(f, "remember_save_directory", tr("记住手动保存位置"))
        self._spin(f, "cache_size_mib", tr("缓存容量"), " MiB")
        self._spin(f, "cache_days", tr("缓存保留"), tr(" 天"))
        self._spin(f, "backup_count", tr("备份数量"))
        self._spin(f, "backup_size_mib", tr("备份容量"), " MiB")
        self._spin(f, "backup_days", tr("备份保留"), tr(" 天"))
        self._flag(f, "backup_screenshots", tr("自动备份合成截图"))
        self._note(f, tr("启用后会额外保存合成图片。请确认备份目录的隐私和磁盘空间。"))
        self.storage_actions = self._note(f, "")
        self._button(f, tr("查看占用"), self._storage_usage).setToolTip(tr("更改路径后旧文件留在原处。"))
        self._button(f, tr("清理缓存"), lambda: self._clear_storage("cache"))
        self._button(f, tr("清理备份"), lambda: self._clear_storage("backup"))
        self._button(f, tr("备份配置"), self._backup_settings)
        self._button(f, tr("恢复配置备份…"), self._restore_backup)

        f = self._page(tr("长截图"))
        self._spin(f, "scroll_interval", tr("采集间隔"), " ms")
        self._spin(f, "scroll_header", tr("固定页眉高度"), " px")
        self._spin(f, "scroll_footer", tr("固定页脚高度"), " px")
        self.controls["scroll_header"].setToolTip(tr("固定栏只保留一次。也可直接框选滚动内容。"))
        self.controls["scroll_footer"].setToolTip(self.controls["scroll_header"].toolTip())

        f = self._page(tr("诊断"))
        self.tray_note = QLabel()
        f.addRow(tr("系统托盘"), self.tray_note)
        self.shortcut_diagnostics = self._note(f, "")
        f.addRow(tr("输入法前端"), QLabel(tr(QApplication.instance().property("screenCaptureInputMethod")
                                        or '由当前 Qt 会话决定')))
        self._button(f, tr("打开配置目录"), lambda: self._open_folder(self.store.path.parent))
        for action, title in (("capture", tr("复制截图命令")), ("pin-clipboard", tr("复制贴图命令"))):
            self._button(f, tr(title), lambda _checked=False, action=action:
                         QApplication.clipboard().setText(launcher_command(action)))
        if shutil.which("gnome-control-center"):
            self._button(f, tr("打开 GNOME 键盘设置"), self._keyboard)

        f = self._page("GIF")
        self._spin(f, "gif_fps", tr("帧率"), " FPS")
        self._spin(f, "gif_seconds", tr("最长录制"), tr(" 秒"))
        self._flag(f, "gif_cursor", tr("GIF 录制包含鼠标指针"))
        self._note(f, tr("在选区工具栏开始录制。录制暂存于缓存目录，不录制声音。"))
        self.gif_note = self._note(f, tr("FFmpeg 可用") if shutil.which("ffmpeg") else tr("未找到 FFmpeg，GIF 录制不可用。"))

        f = self._page(tr("关于 {v0}", v0=APP_NAME))
        self.logo = QLabel()
        f.addRow(self.logo)
        f.addRow(tr("版本"), QLabel(APP_VERSION))
        self._note(f, tr("独立的 Linux/X11 截图、标注、贴图和离线 OCR 工具。"))
        self._note(f, tr("MIT 许可。保留 Kapture 原作者 ycwei5 的版权与许可声明。第三方包括 Qt、MSS、NumPy、OpenCV 与 Tesseract。"))

    def _directory_field(self, form, kind, label):
        wrapper = QWidget()
        row = FlowLayout(wrapper, (0, 0, 0, 0), 6)
        entry = QLineEdit()
        self.controls[f"{kind}_directory"] = entry
        entry.setPlaceholderText(str(default_directory()) if kind == "save" else tr("使用 XDG 默认目录"))
        row.addWidget(entry)
        browse, open_button, reset = (QPushButton(text) for text in (tr("选择…"), tr("打开"), tr("默认")))

        def choose():
            path = QFileDialog.getExistingDirectory(self, label, entry.text() or str(Path.home()))
            if path:
                entry.setText(path)
                self._queue_save(f"{kind}_directory", 0)

        browse.clicked.connect(choose)
        reset.clicked.connect(lambda: (entry.clear(), self._queue_save(f"{kind}_directory", 0)))
        open_button.clicked.connect(lambda: self._open_storage(kind))
        for button in (browse, open_button, reset):
            row.addWidget(button)
        form.addRow(label, wrapper)

    @staticmethod
    def _reset_scales(settings, toolbar):
        settings.setCurrentIndex(settings.findData(100))
        toolbar.setCurrentIndex(toolbar.findData(100))

    def attach_storage(self, storage):
        self.storage = storage
        for kind in ("cache", "backup"):
            self.controls[f"{kind}_directory"].setPlaceholderText(str(storage.path(kind, Preferences())))

    def _open_storage(self, kind):
        prefs = self.store.current
        try:
            if kind == "save":
                path = default_directory(prefs)
                if prefs.save_directory:
                    available_directory(path)
            elif self.storage is not None:
                with self.storage.directory(kind, prefs, create=True) as (path, _):
                    pass
            else:
                return
            self._open_folder(path)
        except OSError as error:
            self.status.setText(str(error))

    def _storage_usage(self):
        if self.storage is None:
            return
        try:
            cache, backup = (self.storage.usage(kind, self.store.current) for kind in ("cache", "backup"))
            self.storage_actions.setText(tr("缓存 {v0:.1f} MiB，备份 {v1:.1f} MiB ({v2} 项)", v0=cache.bytes / MIB, v1=backup.bytes / MIB, v2=backup.files))
        except OSError as error:
            self.status.setText(str(error))

    def _clear_storage(self, kind):
        if self.storage is None:
            return
        label = tr("缓存") if kind == "cache" else tr("备份")
        if QMessageBox.question(self, tr("清理{v0}", v0=label), tr("清理本应用的{v0}文件？", v0=label)) != QMessageBox.StandardButton.Yes:
            return
        try:
            usage = self.storage.prune(kind, self.store.current, clear=True)
            self.status.setText(tr("已清理 {v0} 项，释放 {v1:.1f} MiB", v0=usage.files, v1=usage.bytes / MIB))
            self._storage_usage()
        except OSError as error:
            self.status.setText(str(error))

    def _backup_settings(self):
        if self.storage:
            try:
                self.storage.backup_settings(self.store.current)
                self.status.setText(tr("已备份当前配置"))
                self._storage_usage()
            except OSError as error:
                self.status.setText(str(error))

    def _restore_backup(self):
        if not self.storage:
            return
        prefs = self.store.current
        path, _ = QFileDialog.getOpenFileName(self, tr("选择配置备份"), str(self.storage.path("backup", prefs)), "*.json")
        if not path:
            return
        try:
            restored = self.storage.read_backup(prefs, Path(path))
            if QMessageBox.question(self, tr("恢复配置"), tr("使用这份备份替换当前配置？")) != QMessageBox.StandardButton.Yes:
                return
            verified = self.store.save(asdict(replace(restored, autostart=prefs.autostart)))
            self.fill(verified)
            self.applied.emit(verified)
            self.status.setText(tr("已恢复配置"))
        except (OSError, ValueError) as error:
            self.status.setText(str(error))

    def _key(self, form, key, title):
        field = QKeySequenceEdit()
        field.setMaximumSequenceLength(1)
        field.setClearButtonEnabled(True)
        self._add(form, key, title, field)

    def _restore_keys(self):
        if QMessageBox.question(self, tr("恢复默认"), tr("恢复默认快捷键？")) != QMessageBox.StandardButton.Yes:
            return
        defaults = Preferences()
        for key in (GLOBAL_KEYS | LOCAL_KEYS):
            self.controls[key].setKeySequence(QKeySequence(getattr(defaults, key)))
            self._dirty.add(key)
        self._autosave()

    def attach_shortcuts(self, shortcuts):
        self.shortcuts = shortcuts
        shortcuts.changed.connect(self.refresh_shortcuts)
        self.refresh_shortcuts()

    def attach_pins(self, pins):
        menu = QMenu(self.pin_input)
        menu.aboutToShow.connect(lambda: pins.populate_input_menu(menu))
        self.pin_input.setMenu(menu)
        self.pin_input.show()

    def refresh_shortcuts(self):
        shortcuts = self.shortcuts
        available = shortcuts.supported and not shortcuts.pending
        self.shortcuts_on.setEnabled(available)
        self.shortcuts_off.setEnabled(available)
        self.check_button.setEnabled(available)
        self.replace_shortcut.setVisible(bool(available and shortcuts.conflict and shortcuts.conflict.replaceable))
        saved = shortcuts.desired(self.store.current)
        lines = [(tr("全局键已启用") if shortcuts.enabled else tr("全局键已禁用")), shortcuts.message]
        for field, action in GLOBAL_ACTIONS.items():
            if action not in saved and action not in shortcuts.active:
                continue
            actual = shortcuts.active.get(action, tr("未注册"))
            seen = tr("已收到触发") if action in shortcuts.triggered else tr("等待按键测试")
            lines.append(tr("{v0} · 已保存 {v1} · 系统 {v2} · {v3}", v0=tr(GLOBAL_KEYS[field]),
                            v1=saved.get(action, tr("空")), v2=actual, v3=seen))
        self.shortcuts_note.setText("\n".join(lines))
        self.shortcut_diagnostics.setText(self.shortcuts_note.text())
        self.shortcuts_note.setText(shortcuts.message if shortcuts.conflict or shortcuts.pending else "")

    def _register_shortcuts(self, _checked=False, *, replacements=()):
        if self.shortcuts is None or self.shortcuts.pending:
            return
        try:
            draft = self.values()
            verified = self.store.save({**asdict(self.store.current), **{field: draft[field] for field in GLOBAL_KEYS}})
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
            return
        self.applied.emit(verified)
        self.shortcuts.apply(verified, replacements)

    def _disable_shortcuts(self):
        if self.shortcuts is not None:
            self.shortcuts.disable()

    def _replace_shortcuts(self):
        if self.shortcuts is None or not self.shortcuts.conflict:
            return
        items = self.shortcuts.conflict.replaceable
        if not items:
            return
        names = "\n".join(f"{item.name} · {item.binding}" for item in items)
        confirmed = QMessageBox.question(self, tr("替换全局快捷键"),
                                          tr("暂时从 GNOME 活动列表移除以下绑定？\n{v0}\n禁用 {v1} 快捷键或正常退出时将尝试恢复。", v0=names, v1=APP_NAME),
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
        if confirmed == QMessageBox.StandardButton.Yes:
            self._register_shortcuts(replacements=items)

    def _keyboard(self):
        try:
            subprocess.Popen(["gnome-control-center", "keyboard"], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            self.status.setText(str(error))

    def _open_folder(self, path):
        try:
            folder = Path(path)
            folder.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                self.status.setText(tr("无法打开 {v0}", v0=folder))
        except OSError as error:
            self.status.setText(str(error))

    def _check_conflicts(self):
        if self.shortcuts is not None:
            try:
                self.shortcuts.check(validate_preferences(self.values())[0])
            except ValueError as error:
                self.status.setText(str(error))
            return
        try:
            candidates = {normalize_shortcut(self.controls[key].keySequence().toString(
                QKeySequence.SequenceFormat.PortableText)) for key in GLOBAL_KEYS}
            candidates.discard("")
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.check_button.setEnabled(False)
        self.status.setText(tr("正在查询 GNOME 快捷键…"))

        def run():
            try:
                overlap = sorted(candidates & system_bindings())
                result = (tr("GNOME 已有绑定：") + "、".join(overlap) if overlap else
                          tr("在可查询的 GNOME 绑定中未发现冲突"))
            except (OSError, subprocess.SubprocessError) as error:
                result = tr("无法查询系统占用，请在 GNOME 键盘设置中确认。 {v0}", v0=error)
            try:
                self.detected.emit(result)
            except RuntimeError:
                pass

        Thread(target=run, daemon=True).start()

    @Slot(object)
    def _detected(self, result):
        self.status.setText(result)
        self.check_button.setEnabled(True)

    def _page_selected(self, index):
        if index != 5 or self._languages_engine is not None or self._installed is not None:
            return
        self._languages_engine = TesseractEngine()
        def relay(done):
            try:
                self.languages.emit(done)
            except RuntimeError:
                pass
        self._languages_engine.available_languages().add_done_callback(relay)

    @Slot(object)
    def _languages_done(self, done):
        if self._closed:
            return
        try:
            self._installed = sorted(done.result())
            self.ocr_note.setText(tr("已安装语言：") + "、".join(self._installed))
        except RuntimeError as error:
            self.ocr_note.setText(str(error))
        finally:
            self._languages_engine.close(wait=False)
            self._languages_engine = None

    def _ocr_visibility(self):
        provider = self.controls["ocr_provider"].currentData()
        for field in ("ocr_language", "ocr_mode"):
            self._ocr_form.setRowVisible(self.controls[field], provider == "tesseract")
        self.ocr_note.setVisible(provider == "tesseract")
        self._ocr_form.setRowVisible(self.controls["ocr_timeout"], provider in ("tesseract", "rapidocr", "external"))
        self.ocr_settings.refresh(provider)

    def values(self):
        values = {}
        for key, widget in self.controls.items():
            if isinstance(widget, QComboBox):
                values[key] = widget.currentData()
            elif isinstance(widget, QCheckBox):
                values[key] = widget.isChecked()
            elif isinstance(widget, QSpinBox):
                values[key] = widget.value()
            elif isinstance(widget, QKeySequenceEdit):
                values[key] = widget.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
            else:
                values[key] = widget.text().strip()
        return values

    def fill(self, preferences):
        self._save_timer.stop()
        self._dirty.clear()
        for key, value in asdict(preferences).items():
            widget = self.controls.get(key)
            if widget is None:
                continue
            widget.blockSignals(True)
            if isinstance(widget, QComboBox):
                widget.setCurrentIndex(widget.findData(value))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, QSpinBox):
                widget.setValue(value)
            elif isinstance(widget, QKeySequenceEdit):
                widget.setKeySequence(QKeySequence(value))
            else:
                widget.setText(value)
            widget.blockSignals(False)
        for name, slider in self.sliders.items():
            slider.setValue(self.controls[name].value())
        for choices in self.choices.values():
            choices.sync()
        self.status.setText(self.store.warning)
        self._mark_swatches()
        self._refresh()
        self._ocr_visibility()

    def _mark_swatches(self):
        for name, swatches in self.swatch_rows.items():
            value = self.controls[name].text() or self.sky_theme.selection_accent
            for swatch in swatches:
                swatch.mark(value)

    @Slot()
    def _refresh(self):
        values = self.values()
        self.preview.values = values
        self.preview.update()
        t = current_theme(values["theme"], values["accent_color"])
        scale = UiScale(values["settings_scale"])
        preset = self.accent_presets.findData(values["accent_color"].lower())
        self.accent_presets.setCurrentIndex(max(0, preset))
        if self._current_scale == scale and self.sky_theme == t:
            return
        self.sky_theme = t
        self.brand.sync(t, scale)
        self.controls["border_color"].setPlaceholderText(t.selection_accent.upper())
        self._mark_swatches()
        if self._current_scale != scale:
            for swatches in self.swatch_rows.values():
                for swatch in swatches:
                    swatch.setFixedSize(scale.px(31), scale.px(31))
            self._current_scale = scale
            for layout, margins, gap in self._layout_metrics:
                layout.setContentsMargins(*(scale.px(value) for value in margins))
                if gap >= 0:
                    layout.setSpacing(scale.px(gap))
            for form in self.page_forms:
                form.setVerticalSpacing(scale.px(17))
                form.setHorizontalSpacing(scale.px(30))
            self._fit_window(scale)
            for i in range(self.appearance_form.rowCount()):
                item = self.appearance_form.itemAt(i, QFormLayout.ItemRole.LabelRole)
                if item and item.widget():
                    item.widget().setMinimumWidth(scale.px(140))
            self.nav.doItemsLayout()
            self.preview.setMinimumHeight(scale.px(155))
            self.logo.setPixmap(app_icon().pixmap(scale.px(52), scale.px(52)))
        apply_theme(self, t, scale, f"""
            QWidget#settingsWindow {{ background: {t.panel}; }}
            QWidget#settingsFooter {{ background: {t.panel}; border-top: 1px solid {t.border}; }}
            QWidget#settingsSidebar {{ background: {t.panel}; border-right: 1px solid {t.border}; }}
            QLabel {{ font-size: 15px; font-weight: 600; }}
            QLabel#settingsHeading {{ font-size: 18px; font-weight: 700; min-height: 38px; padding: 0 16px; }}
            QLabel#settingsNote {{ color: {t.muted}; font-size: 13px; font-weight: 400; }}
            QListWidget {{ border: 0; background: {t.panel}; color: {t.ink}; outline: 0; }}
            QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {t.panel}; }}
            QPushButton#settingsReset {{ min-height: 30px; min-width: 90px; padding: 6px 15px;
                                        font-size: 15px; font-weight: bold; }}
            QComboBox {{ min-width: 124px; min-height: 23px; padding-left: 10px; font-weight: 600; }}
            QLineEdit, QSpinBox {{ min-height: 21px; }}
            QLineEdit#swatchValue {{ min-width: 77px; max-width: 80px; }}
            QCheckBox::indicator {{ width: 17px; height: 17px; border-radius: 3px; }}
            QCheckBox::indicator:checked {{ background-color: #00baf3; border-color: #00a0d4;
                image: url("{Path(__file__).with_name('assets')}/check-white.svg"); }}
            QRadioButton {{ color: {t.ink}; font-size: 14px; font-weight: 600; min-width: 112px;
                            spacing: 9px; min-height: 33px; }}
            QRadioButton:hover {{ color: {t.accent_edge}; }}
            QRadioButton:focus {{ color: {t.accent_edge}; }}
            QRadioButton::indicator {{ width: 19px; height: 19px; image: url("{Path(__file__).with_name('assets')}/sky-radio-off.svg"); }}
            QRadioButton::indicator:checked {{ image: url("{Path(__file__).with_name('assets')}/sky-radio-on.svg"); }}
            QSlider:horizontal {{ min-height: 28px; }}
            QSlider::groove:horizontal {{ height: 7px; background: {t.border}; border-radius: 3px; }}
            QSlider::sub-page:horizontal {{ background: #00baf3; border-radius: 3px; }}
            QSlider::handle:horizontal {{ width: 18px; margin: -7px 0; background: white;
                                         border: 2px solid #99abc3; border-radius: 10px; }}
            QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{ border-color: #00baf3; }}
        """)
        self.nav.viewport().update()
        self.status.setMinimumHeight(self.status.fontMetrics().height())
        self.status._elide()

    def restore_defaults(self):
        if QMessageBox.question(self, tr("恢复默认"), tr("恢复默认设置？")) != QMessageBox.StandardButton.Yes:
            return
        self.fill(Preferences())
        self.save(confirmed=True)

    def save(self, *, confirmed=False):
        if self._saving:
            return
        self._save_timer.stop()
        self._saving = True
        try:
            current = self.store.current
            values = asdict(current)
            changed = self.values()
            failures = []
            for name in sorted(self._dirty or changed.keys()):
                try:
                    value = _checked(name, changed[name], values[name])
                    if name in ("save_directory", "cache_directory", "backup_directory") and value and value != values[name]:
                        available_directory(value)
                    values[name] = value
                except (ValueError, OSError, RuntimeError) as error:
                    failures.append(str(error))
            try:
                verified, _ = validate_preferences(values)
            except ValueError as error:
                failures.append(str(error))
                for name in LOCAL_KEYS | GLOBAL_KEYS:
                    values[name] = getattr(current, name)
                verified, _ = validate_preferences(values)
            previous = current.autostart
            directories = [name for name in ("save_directory", "cache_directory", "backup_directory")
                           if getattr(verified, name) != getattr(current, name)]
            if directories and not confirmed and QMessageBox.question(
                    self, tr("更改存储位置"), tr("更新存储位置？已有文件保留在原处。")) != QMessageBox.StandardButton.Yes:
                for name in directories:
                    values[name] = getattr(current, name)
                    self.controls[name].setText(values[name])
                verified, _ = validate_preferences(values)
            if verified.autostart != previous and not confirmed and QMessageBox.question(
                    self, tr("登录时启动"), tr("更改登录时自动启动设置？")) != QMessageBox.StandardButton.Yes:
                values["autostart"] = previous
                self.controls["autostart"].setChecked(previous)
                verified, _ = validate_preferences(values)
            if verified == current and not (confirmed and self.store.warning):
                self._dirty.clear()
                self.status.setText(failures[0] if failures else self.store.warning)
                return True
            if verified.autostart != previous:
                set_autostart(os.environ, verified.autostart)
            try:
                verified = self.store.save(values)
            except (OSError, ValueError):
                if verified.autostart != previous:
                    set_autostart(os.environ, previous)
                raise
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
            return not isinstance(error, OSError)
        finally:
            self._saving = False
        self._dirty.clear()
        self.applied.emit(verified)
        if failures:
            self.status.setText(failures[0])
        else:
            self.show_saved()
        if self.shortcuts is not None:
            self.refresh_shortcuts()
        return True

    def shutdown(self, *, wait=False):
        self._save_timer.stop()
        if self._dirty:
            self.save()
        self._closed = True
        if self._languages_engine:
            self._languages_engine.close(wait=wait)
        self.ocr_settings.shutdown(wait=wait)
        self.close()

    def flush_for_restart(self):
        if self._saving or self.ocr_settings.busy:
            return False
        protected = {"autostart", "save_directory", "cache_directory", "backup_directory"}
        if self._dirty & protected:
            return False
        return not self._dirty or self.save() is True
