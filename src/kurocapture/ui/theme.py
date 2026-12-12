"""Shared visual tokens for the capture surface and its transient controls."""

import os
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, Slot
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QComboBox

from ..preferences import DEFAULT_ACCENT


@dataclass(frozen=True)
class Theme:
    panel: str
    field: str
    ink: str
    muted: str
    border: str
    hover: str
    selection_accent: str
    accent: str = DEFAULT_ACCENT
    active: str = ""
    accent_edge: str = ""
    accent_ink: str = ""

    def qss(self) -> str:
        assets = Path(__file__).with_name("assets")
        chevron = assets / "chevron.svg"
        tick = assets / ("check-white.svg" if self.accent_ink == "#ffffff" else "check-black.svg")
        return f"""
        QFrame#captureToolbar, QFrame#captureProperties, QDialog, QMessageBox,
        QWidget#mainWindow, QWidget#scrollPanel, QWidget#gifPanel, QWidget#resultWindow {{
            color: {self.ink}; background: {self.panel}; border-radius: {PANEL_RADIUS}px;
        }}
        QFrame#captureToolbar, QFrame#captureProperties {{ border: 1px solid {self.border}; }}
        QScrollArea#resultViewport {{ background: {self.field}; border: 1px solid {self.border}; border-radius: 6px; }}
        QScrollArea {{ background: {self.panel}; border: 0; }}
        QScrollBar {{ background: {self.field}; border: 0; }}
        QScrollBar:vertical {{ width: 10px; }}
        QScrollBar:horizontal {{ height: 10px; }}
        QScrollBar::handle {{ background: {self.border}; border-radius: 5px; min-height: 18px; min-width: 18px; }}
        QScrollBar::handle:hover {{ background: {self.accent_edge}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{
            width: 0; height: 0;
        }}
        QPushButton, QComboBox, QAbstractSpinBox, QLineEdit, QPlainTextEdit, QTextEdit, QMenu {{
            background: {self.field}; color: {self.ink}; border: 1px solid {self.border};
            border-radius: 6px; padding: 4px;
            selection-background-color: {self.active}; selection-color: {self.ink};
        }}
        QPushButton:hover, QComboBox:hover, QSpinBox:hover {{ background: {self.hover}; }}
        QPushButton:disabled, QComboBox:disabled {{ color: {self.muted}; }}
        QLineEdit:focus, QPlainTextEdit:focus, QAbstractSpinBox:focus, QComboBox:focus,
        QPushButton:focus {{ border-color: {self.accent_edge}; }}
        QLabel, QCheckBox {{ color: {self.ink}; }}
        QCheckBox::indicator {{
            width: 14px; height: 14px; border: 1px solid {self.border};
            background: {self.field}; border-radius: 4px;
        }}
        QCheckBox::indicator:checked {{
            background: {self.accent}; border-color: {self.accent_edge}; image: url("{tick}");
        }}
        QComboBox QAbstractItemView {{
            color: {self.ink}; background: {self.field}; border: 0; outline: 0; padding: 3px;
            selection-background-color: {self.active}; selection-color: {self.ink};
        }}
        QComboBoxPrivateContainer {{ background: {self.field}; border: 1px solid {self.border}; }}
        QComboBox {{ padding-right: 23px; }}
        QComboBox::drop-down {{
            subcontrol-origin: padding; subcontrol-position: top right;
            width: 19px; border: 0; border-left: 1px solid {self.border};
            border-top-right-radius: 6px; border-bottom-right-radius: 6px;
            background: {self.field};
        }}
        QToolButton {{
            color: {self.ink}; background: transparent; border: 1px solid transparent;
            border-radius: 7px; padding: 3px;
        }}
        QToolButton:hover {{ background: {self.hover}; }}
        QToolButton:checked, QToolButton:pressed, QPushButton:checked, QPushButton:pressed {{
            background: {self.active}; border-color: {self.accent_edge};
        }}
        QFrame#captureToolbar QToolButton {{ border-radius: 4px; padding: 2px; }}
        QFrame#captureToolbar QToolButton:checked {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0.22, stop:0 #ffe328, stop:0.13 #ffe328,
                                        stop:0.14 #2e496b, stop:1 #2e496b);
            border-color: #2e496b;
        }}
        QToolButton#tool-copy {{ background: #00baf3; border-color: #00baf3; }}
        QToolButton#tool-copy:hover {{ background: #009aca; }}
        QToolButton#tool-cancel:hover {{ background: #ffc4cb; }}
        QFrame#captureProperties QLabel {{ font-weight: 600; }}
        QToolButton::menu-button {{ width: 12px; border-left: 1px solid {self.border}; }}
        QToolButton::menu-arrow, QComboBox::down-arrow {{
            image: url("{chevron}"); width: 9px; height: 6px;
        }}
        QSpinBox::up-button, QSpinBox::down-button {{ width: 0; height: 0; }}
        QMenu {{ padding: 4px; }}
        QMenu::item {{ min-width: 116px; padding: 5px 16px 5px 25px; border-radius: 5px; }}
        QMenu::item:selected {{ background: #2e496b; color: white; border-left: 3px solid #ffe328; }}
        QMenu::item:disabled {{ color: {self.muted}; }}
        QMenu::separator {{ height: 1px; margin: 3px 8px; background: {self.border}; }}
        QToolTip {{ color: {self.ink}; background: {self.panel}; border: 1px solid {self.border}; }}
        """


def contrast(first, second):
    def luminance(value):
        rgb = QColor(value).getRgbF()[:3]
        linear = (x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in rgb)
        return sum(weight*x for weight, x in zip((.2126, .7152, .0722), linear))

    lower, upper = sorted((luminance(first), luminance(second)))
    return (upper + .05) / (lower + .05)


def _mix(base, color, strength):
    rgb = [round(a + (b-a)*strength) for a, b in zip(QColor(base).getRgb()[:3], QColor(color).getRgb()[:3])]
    return QColor(*rgb).name()


@lru_cache(maxsize=64)
def _with_accent(base, accent):
    for strength in (.52, .43, .34, .25, .16, 0):
        active = _mix(base.field, accent, strength)
        if contrast(active, base.ink) >= 4.5:
            break
    for strength in (0, .16, .32, .48, .64, .80, 1):
        edge = _mix(accent, base.ink, strength)
        if min(contrast(edge, base.field), contrast(edge, base.panel)) >= 3:
            break
    ink = max(("#000000", "#ffffff"), key=lambda shade: contrast(shade, accent))
    return replace(base, accent=accent, active=active, accent_edge=edge, accent_ink=ink)


_DARK = Theme("#202e45", "#22344c", "#ecf5ff", "#c3d6e5", "#475b73", "#355979", "#38d8ff")
_LIGHT = Theme("#ffffff", "#ffffff", "#243957", "#637890", "#c2cfdd", "#e5f8ff", "#00baf3")
DARK = _with_accent(_DARK, DEFAULT_ACCENT)
LIGHT = _with_accent(_LIGHT, DEFAULT_ACCENT)
PANEL_RADIUS = 9
TOOL_SIZE = 32
GROUP_SIZE = 44
GAP = 7
HANDLE_SIZE = 7
HIT_RADIUS = 7


def current_theme(mode=None, accent=None) -> Theme:
    app = QGuiApplication.instance()
    environment_mode = os.environ.get("KUROCAPTURE_THEME") if mode in (None, "system") else None
    preference = (environment_mode or mode
                  or (app.property("screenCaptureTheme") if app else None) or "system").lower()
    base = _DARK if preference == "dark" else _LIGHT
    if preference not in ("light", "dark") and app is not None:
        scheme = app.styleHints().colorScheme()
        if (scheme == Qt.ColorScheme.Dark or scheme == Qt.ColorScheme.Unknown
                and app.palette().color(QPalette.ColorRole.Window).lightness() < 128):
            base = _DARK
    if accent is None and app is not None:
        accent = app.property("screenCaptureAccent")
    if not isinstance(accent, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        accent = DEFAULT_ACCENT
    return _with_accent(base, accent.lower())


class _ThemeBinding(QObject):
    def __init__(self, widget):
        super().__init__(widget)
        self.refresh()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.refresh)
        QGuiApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        if (watched is QGuiApplication.instance() and event.type() == QEvent.Type.DynamicPropertyChange
                and event.propertyName().data() in (b"screenCaptureTheme", b"screenCaptureAccent")):
            self.refresh()
        return False

    @Slot()
    def refresh(self):
        widget = self.parent()
        apply_theme(widget, current_theme(), getattr(widget, "_ui_scale", None))


def apply_theme(widget, theme, scale=None, extra=""):
    palette = QPalette(widget.palette())
    roles = QPalette.ColorRole
    for role, color in ((roles.Window, theme.panel), (roles.Base, theme.field), (roles.AlternateBase, theme.hover),
                        (roles.Button, theme.field), (roles.WindowText, theme.ink), (roles.Text, theme.ink),
                        (roles.ButtonText, theme.ink), (roles.PlaceholderText, theme.muted), (roles.Mid, theme.border),
                        (roles.Dark, theme.border), (roles.Highlight, theme.active), (roles.HighlightedText, theme.ink),
                        (roles.ToolTipBase, theme.panel), (roles.ToolTipText, theme.ink), (roles.Light, theme.border)):
        palette.setColor(role, QColor(color))
    for role in (roles.Text, roles.WindowText, roles.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(theme.muted))
    widget.setPalette(palette)
    if scale is not None:
        scale.font(widget)
    qss = theme.qss() + extra
    if scale is not None and widget.font().pointSizeF() > 0:
        qss += f"\nQToolTip {{ font-size: {widget.font().pointSizeF():g}pt; }}"
    widget.setStyleSheet(scale.stylesheet(qss) if scale is not None else qss)
    for combo in widget.findChildren(QComboBox):
        view = combo.view()
        popup = view.window()
        popup.setAttribute(Qt.WidgetAttribute.WA_WindowPropagation)
        popup.setObjectName("comboPopup")
        # A QComboBox popup is a separate Qt window with its own frame and palette.
        popup_qss = f"""
            QFrame#comboPopup {{ background: {theme.field}; color: {theme.ink}; border: 1px solid {theme.border}; }}
            QFrame#comboPopup QAbstractItemView {{
                background: {theme.field}; color: {theme.ink}; border: 0; outline: 0;
                selection-background-color: {theme.active}; selection-color: {theme.ink};
            }}
        """
        popup.setStyleSheet(scale.stylesheet(popup_qss) if scale is not None else popup_qss)
        popup.setPalette(palette)
        popup.setAutoFillBackground(True)
        view.setPalette(palette)


def style_widget(widget) -> None:
    if binding := getattr(widget, "_theme_binding", None):
        binding.refresh()
    else:
        widget._theme_binding = _ThemeBinding(widget)
