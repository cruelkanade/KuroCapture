"""Two-layer, grouped selection toolbar with themeable SVG icons."""

from PySide6.QtCore import QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFontComboBox, QFrame, QScrollArea,
                               QLabel, QLineEdit, QMenu, QPushButton, QSpinBox, QStyle, QToolButton, QWidget)

from ..i18n import tr
from ..annotation.document import Style
from .icons import icon
from .sky import Swatch, WidthButton
from .scale import FlowLayout, UiScale
from .theme import GAP, GROUP_SIZE, TOOL_SIZE, apply_theme, current_theme

TOOLS = {
    "region": "选区调整", "object": "选择／移动对象", "rect": "矩形", "ellipse": "椭圆",
    "line": "直线", "arrow": "箭头", "pen": "画笔", "highlight": "荧光笔", "mosaic": "马赛克",
    "solid": "纯色遮挡 · 更适合敏感信息", "text": "文字", "number": "序号", "erase": "删除对象",
    "undo": "撤销 Ctrl+Z", "redo": "重做 Ctrl+Y", "clear": "清除标注", "reset": "重新选区 R",
    "copy": "复制并完成 Ctrl+C / Enter", "cancel": "取消 Esc", "save": "保存 Ctrl+S",
    "quick": "快速保存 Ctrl+Shift+S", "pin": "贴图 Ctrl+T", "ocr": "OCR Shift+C",
    "scroll": "手动长截图", "gif": "录制 GIF", "qr": "识别二维码",
}
GROUPS = {
    "geometry": ("形状", ("rect", "ellipse", "line", "arrow")),
    "strokes": ("笔触", ("pen", "highlight")),
    "privacy": ("隐私遮挡", ("mosaic", "solid")),
    "labels": ("文字与序号", ("text", "number")),
}
DEFAULT_ORDER = ("region", "object", "geometry", "strokes", "privacy", "labels", "erase", "undo",
                 "redo", "clear", "reset", "scroll", "gif", "ocr", "qr", "save", "quick", "pin", "copy", "cancel")


class Toolbar(QWidget):
    """Build buttons from identifiers so callers can order or hide them."""

    style_changed = Signal(object)

    def __init__(self, owner, actions, *, order=DEFAULT_ORDER):
        super().__init__(owner)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.owner = owner
        self.actions = {key: (callback, toggle) for key, callback, toggle in actions}
        self.buttons = {}
        self.menu_actions = {}
        self._active_member = {}
        self._tool = "region"
        self._theme = current_theme(owner.preferences.theme, owner.preferences.accent_color)
        self._loading = False
        self.scale = UiScale()
        self._surface = QWidget()
        self._viewport = QScrollArea(self)
        self._viewport.setFrameShape(QFrame.Shape.NoFrame)
        self._viewport.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._viewport.setWidget(self._surface)
        self.main = QFrame(self._surface)
        self.main.setObjectName("captureToolbar")
        px = self.scale.px
        self._main_flow = FlowLayout(self.main, (px(6),)*4, px(3))
        for key in order:
            grouped = key in GROUPS and any(item in self.actions for item in GROUPS[key][1])
            if grouped or key in self.actions:
                self._main_flow.addWidget(self._button(key, grouped))
        self._layout_key = None
        self.more = QToolButton(self.main)
        self.more.setText("⋯")
        self.more.setToolTip(tr("更多功能"))
        self.more.setAccessibleName(tr("更多功能"))
        self.more.setFixedSize(px(TOOL_SIZE), px(TOOL_SIZE))
        self.more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._overflow = QMenu(self.more)
        self.more.setMenu(self._overflow)
        self._spill_actions = {}
        self.more.hide()
        self._overflow.aboutToShow.connect(self._sync_overflow)

        self.properties = QFrame(self._surface)
        self.properties.setObjectName("captureProperties")
        self._properties_flow = FlowLayout(self.properties, (px(8), px(5), px(8), px(5)), px(5))
        self.tool_label = QLabel()
        self.color = QWidget()
        colors = self._color_flow = FlowLayout(self.color, (0, 0, 0, 0), px(3))
        self.swatches = {}
        for value in ("#ff535d", "#ffae42", "#ffdd42", "#24b880", "#328afe", "#f182bc", "#ffffff", "#181818"):
            swatch = Swatch(value)
            swatch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            swatch.clicked.connect(lambda _checked=False, value=value: self._set_color(value))
            colors.addWidget(swatch)
            self.swatches[value] = swatch
        self.hex = QLineEdit()
        self.hex.setMaxLength(7)
        self.hex.setFixedWidth(px(78))
        self.hex.setToolTip(tr("输入 HEX 颜色"))
        self.hex.textEdited.connect(self._color_input)
        self.hex.editingFinished.connect(lambda: self.hex.setText(self._color.upper()))
        colors.addWidget(self.hex)
        sample = QPushButton(tr("取色"))
        sample.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        sample.clicked.connect(owner.begin_color_pick)
        colors.addWidget(sample)
        self.line_width = self._spin(1, 100, tr("线宽 "))
        self.opacity = self._spin(0, 100, tr("不透明度 "), "%")
        self.fill = QCheckBox(tr("填充"))
        self.font_choice = QFontComboBox()
        self.font_choice.setFixedWidth(px(134))
        self.font_choice.setToolTip(tr("字体"))
        self.font_size = self._spin(6, 200, tr("字号 "))
        self.block = self._spin(2, 96, tr("块 "))
        self.area_mode = QComboBox()
        self.area_mode.addItem(tr("矩形"), "rectangle")
        self.area_mode.addItem(tr("自由画笔"), "brush")
        self.diameter = self._spin(2, 300, tr("直径 "))
        self.apply = QPushButton(tr("更新对象"))
        self.apply.clicked.connect(owner.apply_style)
        self.text_flags = QWidget()
        font_flags = self._flags_flow = FlowLayout(self.text_flags, (0, 0, 0, 0), px(5))
        self.bold, self.italic, self.underline = (QCheckBox(label) for label in (tr("粗体"), tr("斜体"), tr("下划线")))
        for widget in (self.bold, self.italic, self.underline):
            font_flags.addWidget(widget)
        self.text_done = QPushButton(tr("确认文字"))
        self.text_done.clicked.connect(owner.confirm_text)
        self.controls = (self.color, self.line_width, self.opacity, self.fill,
                         self.font_choice, self.font_size, self.block, self.apply, self.area_mode, self.diameter,
                         self.text_flags, self.text_done)
        self.width_buttons = [WidthButton(self.line_width, w) for w in (1, 3, 5, 8)]
        for control in (self.tool_label, *self.controls):
            if control is self.line_width:
                for preset in self.width_buttons:
                    self._properties_flow.addWidget(preset)
            self._properties_flow.addWidget(control)
        self._color = "#ff535d"
        self._kind = None
        self.configure("region")
        self.area_mode.currentIndexChanged.connect(self._area_changed)
        self.diameter.valueChanged.connect(lambda: self.owner.update())
        for spin in (self.line_width, self.opacity, self.font_size, self.block, self.diameter):
            spin.valueChanged.connect(self._notify_style)
        for flag in (self.fill, self.bold, self.italic, self.underline):
            flag.toggled.connect(self._notify_style)
        self.font_choice.currentFontChanged.connect(self._notify_style)
        self.set_scale(owner.preferences.toolbar_scale)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._refresh_theme)

    def set_scale(self, percent):
        self.scale = UiScale(percent)
        px = self.scale.px
        for key, button in self.buttons.items():
            button.setFixedSize(px(GROUP_SIZE if key in GROUPS else TOOL_SIZE), px(TOOL_SIZE))
            button.setIconSize(QSize(px(22), px(22)))
        self.more.setFixedSize(px(TOOL_SIZE), px(TOOL_SIZE))
        for swatch in self.swatches.values():
            swatch.setFixedSize(px(24), px(24))
            swatch.mark(self._color)
        for preset in self.width_buttons:
            preset.setFixedSize(px(32), px(24))
        self.hex.setFixedWidth(px(78))
        self.hex.setStyleSheet(f"border-bottom: {px(3)}px solid {self._color}")
        self.font_choice.setFixedWidth(px(134))
        self._main_flow.setContentsMargins(*(px(6),)*4)
        self._main_flow.setSpacing(px(3))
        self._properties_flow.setContentsMargins(px(8), px(5), px(8), px(5))
        self._properties_flow.setSpacing(px(5))
        self._color_flow.setSpacing(px(3))
        self._flags_flow.setSpacing(px(5))
        self._refresh_theme()

    def _button(self, key, grouped):
        button = QToolButton(self.main)
        button.setObjectName(f"tool-{key}")
        px = self.scale.px
        button.setFixedSize(px(GROUP_SIZE if grouped else TOOL_SIZE), px(TOOL_SIZE))
        button.setIconSize(QSize(px(22), px(22)))
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.buttons[key] = button
        if grouped:
            name, members = GROUPS[key]
            menu = QMenu(button)
            self._active_member[key] = next(member for member in members if member in self.actions)
            button.setMenu(menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            button.setCheckable(True)
            for member in members:
                if member not in self.actions:
                    continue
                group_action = menu.addAction(tr(TOOLS[member]))
                group_action.setCheckable(True)
                self.menu_actions[member] = group_action
                group_action.triggered.connect(lambda _checked=False, g=key, k=member: self._invoke_group(g, k))
            button.clicked.connect(lambda _checked=False, group=key: self._invoke_group(
                group, self._active_member[group]))
            button.setAccessibleName(tr(name))
        else:
            action, toggle = self.actions[key]
            button.setAccessibleName(tr(TOOLS[key]))
            shortcut = getattr(self.owner.preferences, f"key_{key}", None)
            label = tr(TOOLS[key]).split(" Ctrl+", 1)[0].split(" Shift+", 1)[0]
            button.setToolTip(f"{label} · {shortcut}" if shortcut else label)
            button.setCheckable(toggle)
            button.clicked.connect(action)
        return button

    def _invoke_group(self, group, member):
        self._active_member[group] = member
        self.actions[member][0]()
        self._icons()

    def _icons(self):
        dpr = self.owner.mapping.dpr
        for key, button in self.buttons.items():
            name = self._active_member.get(key, key)
            if key in GROUPS:
                button.setToolTip(tr("{v0} · {v1} · 展开选择", v0=tr(GROUPS[key][0]), v1=tr(TOOLS[name])))
            ink = "#ffffff" if button.isChecked() or key == "copy" else self._theme.ink
            button.setIcon(icon(name, ink, dpr, self.scale.px(22)))
        for key, action in self.menu_actions.items():
            action.setIcon(icon(key, self._theme.ink, dpr, self.scale.px(22)))
            action.setChecked(key == self._tool)

    @Slot()
    def _refresh_theme(self):
        prefs = self.owner.preferences
        self._theme = current_theme(prefs.theme, prefs.accent_color)
        apply_theme(self, self._theme, self.scale)
        self._layout_key = None
        self._icons()
        self.place()

    def _sync_overflow(self):
        for key, action in self._spill_actions.items():
            action.setEnabled(self.buttons[key].isEnabled())
            action.setChecked(self.buttons[key].isChecked())
            name = self._active_member.get(key, key)
            action.setIcon(icon(name, self._theme.ink, self.owner.mapping.dpr, self.scale.px(22)))

    def _adapt_main(self, width, height):
        key = (width, height, self.scale.percent)
        if self._layout_key == key:
            return
        self._layout_key = key
        px = self.scale.px
        # Leave room to work on the image when the logical screen is small.
        rows = 1 if height < px(230) else 2
        room = width-2*px(6)-self._frame_inset(self.main)[0]

        def fits(keys, reserve):
            used = line = 0
            widths = [self.buttons[name].width() for name in keys]
            for value in widths + ([self.more.width()] if reserve else []):
                if value > room:
                    return False
                if used and used+px(3)+value > room:
                    used = 0
                    line += 1
                used += value + (px(3) if used else 0)
            return line < rows

        names = list(self.buttons)
        shown = names
        if not fits(names, False):
            selected = set()
            first = ("cancel", "copy", "save", "region", "object")
            for name in (*first, *names):
                if name not in self.buttons or name in selected:
                    continue
                candidates = [item for item in names if item in selected or item == name]
                if fits(candidates, True):
                    selected.add(name)
            shown = [name for name in names if name in selected]

        while self._main_flow.count():
            self._main_flow.takeAt(0)
        self._overflow.clear()
        self._spill_actions.clear()
        for name, button in self.buttons.items():
            button.setVisible(name in shown)
            if name in shown:
                self._main_flow.addWidget(button)
            elif name in GROUPS:
                menu = button.menu()
                menu.setTitle(tr(GROUPS[name][0]))
                self._spill_actions[name] = self._overflow.addMenu(menu)
            else:
                action = self._overflow.addAction(button.icon(), tr(TOOLS[name]))
                action.setCheckable(button.isCheckable())
                action.triggered.connect(button.click)
                self._spill_actions[name] = action
        self.more.setVisible(bool(self._spill_actions))
        if self._spill_actions:
            self._main_flow.addWidget(self.more)
        self._main_flow.invalidate()
        self._icons()

    def _spin(self, low, high, prefix, suffix=""):
        box = QSpinBox()
        box.setRange(low, high)
        box.setPrefix(prefix)
        box.setSuffix(suffix)
        return box

    def _color_input(self, value):
        if len(value) == 7 and value.startswith("#") and QColor.fromString(value).isValid():
            self._set_color(value.lower())

    def _notify_style(self, *_):
        if not self._loading:
            self.style_changed.emit(self.style())

    def _set_color(self, name):
        self._color = name
        for swatch in self.swatches.values():
            swatch.mark(name)
        if self.hex.text().casefold() != name.casefold():
            self.hex.setText(name.upper())
        self.hex.setStyleSheet(f"border-bottom: {self.scale.px(3)}px solid {name}")
        self._notify_style()

    def set_style(self, style: Style):
        self._loading = True
        self._set_color(style.color)
        self.line_width.setValue(style.width)
        self.opacity.setValue(round(style.opacity * 100 / 255))
        self.fill.setChecked(style.fill)
        self.font_choice.setCurrentFont(QFont(style.font))
        self.font_size.setValue(style.size)
        self.block.setValue(style.block)
        self.area_mode.setCurrentIndex(self.area_mode.findData(style.mode))
        self.diameter.setValue(style.diameter)
        self.bold.setChecked(style.bold)
        self.italic.setChecked(style.italic)
        self.underline.setChecked(style.underline)
        self._loading = False

    def style(self):
        return Style(self._color, self.line_width.value(), round(self.opacity.value()*255/100),
                     self.fill.isChecked(), self.font_choice.currentFont().family(),
                     self.font_size.value(), self.block.value(), self.area_mode.currentData(), self.diameter.value(),
                     self.bold.isChecked(), self.italic.isChecked(), self.underline.isChecked())

    def _area_changed(self):
        if not self._loading:
            self.configure(self._tool, self._kind)
            self.owner.update()

    def configure(self, tool, kind=None):
        self._tool = tool
        self._kind = kind
        for key, button in self.buttons.items():
            members = GROUPS.get(key, ("", ()))[1]
            if tool in members:
                self._active_member[key] = tool
            if button.isCheckable():
                button.setChecked(key == tool or tool in members)
        self._icons()
        selected = kind or tool
        allowed = {
            "rect": (0, 1, 2, 3), "ellipse": (0, 1, 2, 3), "line": (0, 1, 2),
            "arrow": (0, 1, 2), "pen": (0, 1, 2), "highlight": (0, 2),
            "mosaic": (6, 8), "solid": (0, 8), "text": (0, 2, 4, 5, 10), "number": (0, 2, 4, 5, 10),
        }.get(selected, ())
        if selected in ("mosaic", "solid") and self.area_mode.currentData() == "brush":
            allowed = (*allowed, 9)
        inline = self.owner._dialog is not None
        for preset in self.width_buttons:
            preset.setVisible(1 in allowed)
        for index, control in enumerate(self.controls):
            control.setVisible(index in allowed or (index == 7 and kind is not None and not inline)
                               or (index == 11 and inline))
        self.tool_label.setText(tr(TOOLS.get(selected, "")).split(" ·", 1)[0])
        self._show_properties = bool(allowed)
        self.properties.setVisible(self._show_properties)
        self.place()

    def place(self):
        selected = self.owner.selection.rect
        if selected is None:
            self.hide()
            return
        scale = self.owner.mapping.dpr
        local = self.owner.local_rect(selected)
        gap = self.scale.px(GAP)
        available = max(1, getattr(self.owner, "toolbar_width", self.owner.width()) - 2*gap)
        display_height = self.owner.window().height() if self.owner.docked else self.owner.height()
        max_height = max(1, round(display_height*.60)-2*gap)
        bar = self._viewport.verticalScrollBar()
        extent = bar.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, bar)
        self._adapt_main(available, display_height)
        width = self._preferred_width(available)
        main_h, props_h = self._heights(width)
        scroll = main_h + props_h > max_height
        if scroll:
            self._adapt_main(max(1, available-extent), display_height)
            width = min(available, self._preferred_width(max(1, available-extent)) + extent)
            inner = max(1, width-extent)
            main_h, props_h = self._heights(inner)
        else:
            inner = width
        policy = Qt.ScrollBarPolicy.ScrollBarAlwaysOn if scroll else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        self._viewport.setVerticalScrollBarPolicy(policy)
        bar.setValue(0)
        self._surface.resize(inner, main_h+props_h)
        self.main.setGeometry(0, 0, inner, main_h)
        self._main_flow.setGeometry(self.main.contentsRect())
        if self._show_properties:
            offset = self.scale.px(4)
            self.properties.setGeometry(0, main_h+offset, inner, props_h-offset)
            self._properties_flow.setGeometry(self.properties.contentsRect())
        height = min(max_height, main_h+props_h)
        self.resize(width, height)
        self._viewport.setGeometry(self.rect())
        if self.owner.docked:
            self.setFixedSize(width, height)
            self.show()
            return
        x = max(gap, min(self.owner.width()-width-gap, round(local.right()/scale)-width))
        below, above = round(local.bottom()/scale)+gap, round(local.top()/scale)-height-gap
        y = below if below+height < self.owner.height() else above
        y = max(gap, min(self.owner.height()-height-gap, y if y >= 0 else round(local.bottom()/scale)-height-gap))
        self.move(x, y)
        self.show()
        self.raise_()

    def _preferred_width(self, available):
        main = self._main_flow.sizeHint().width() + self._frame_inset(self.main)[0]
        props = (self._properties_flow.sizeHint().width() + self._frame_inset(self.properties)[0]
                 if self._show_properties else 0)
        return min(available, max(main, props))

    @staticmethod
    def _frame_inset(panel):
        margin = panel.contentsMargins()
        return margin.left()+margin.right(), margin.top()+margin.bottom()

    def _heights(self, width):
        x, y = self._frame_inset(self.main)
        main = self._main_flow.heightForWidth(max(1, width-x)) + y
        x, y = self._frame_inset(self.properties)
        props = (self.scale.px(4)+self._properties_flow.heightForWidth(max(1, width-x))+y
                 if self._show_properties else 0)
        return main, props
