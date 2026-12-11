"""Resolve the X11 session used by this application instance."""

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING

from ..i18n import tr
from ..geometry import DisplayLayout, DisplayMapping, GeometryError, LogicalRect

if TYPE_CHECKING:
    from mss import MSS
    from PySide6.QtGui import QGuiApplication

    from ..capture.grab import CaptureTopology

QT_PLATFORM = "xcb"


def session_key(env: Mapping[str, str]) -> str:
    session_type = env.get("XDG_SESSION_TYPE")
    if session_type and session_type != "x11":
        raise OSError(tr("需要 X11 会话，当前会话类型为 {v0}", v0=session_type))
    display = env.get("DISPLAY", "").strip()
    if not display:
        raise OSError(tr("需要 X11 会话，请检查 DISPLAY"))

    # Screen suffixes share the same X server and instance.
    address, separator, number = display.rpartition(":")
    match = re.fullmatch(r"([0-9]+)(?:\.[0-9]+)?", number)
    if not separator or match is None:
        raise OSError(tr("无法识别 X11 DISPLAY：{v0}", v0=display))
    if address in ("unix", "unix/"):
        address = ""
    return f"{address}:{match[1].lstrip('0') or '0'}"


def read_mss_monitors(session: "MSS") -> list[dict]:
    """Query fresh XRandR data over the existing MSS 10.2.0 connection."""
    # MSS.monitors caches its first answer. Keep this version-specific call here.
    return session._impl.monitors()


def read_mss_cursor(session: "MSS"):
    """Read the XFixes cursor through the pinned MSS XCB backend."""
    # MSS.grab merges the cursor; the original premultiplied pixels are needed here.
    return session._impl.cursor()


def qt_screen_signature(app):
    primary = app.primaryScreen()
    return (primary.name() if primary else None,
            tuple(sorted((screen.name(), screen.geometry().getRect(), screen.devicePixelRatio())
                         for screen in app.screens())))


def screen_for_mapping(app, display):
    logical = display.logical
    rect = (logical.left, logical.top, logical.right-logical.left, logical.bottom-logical.top)
    return next((screen for screen in app.screens() if screen.geometry().getRect() == rect
                 and screen.devicePixelRatio() == display.dpr), None)


def qt_display_layout(app: "QGuiApplication", topology: "CaptureTopology") -> DisplayLayout:
    """Pair Qt XCB screens with native outputs on the Qt GUI thread."""
    if app.platformName() != QT_PLATFORM:
        raise GeometryError(tr("坐标映射需要 Qt xcb 平台"))
    screens = app.screens()
    if len(screens) != len(topology.monitors):
        raise GeometryError(tr("Qt 与 XRandR 的显示器数量不匹配"))

    mappings = []
    available = list(topology.monitors)
    for screen in screens:
        g = screen.geometry()
        # Qt keeps the native screen origin when scaling an individual screen.
        candidates = [m for m in available
                      if (m.bounds.left, m.bounds.top) == (g.x(), g.y())
                      and (m.output == screen.name()
                           or (len(screens) == 1 and not m.output))]
        if len(candidates) != 1:
            raise GeometryError(tr("无法匹配 Qt 屏幕与 XRandR 输出：{v0}", v0=screen.name()))
        monitor = candidates[0]
        available.remove(monitor)
        logical = LogicalRect(g.x(), g.y(), g.x() + g.width(), g.y() + g.height())
        mappings.append(DisplayMapping(logical, monitor.bounds, screen.devicePixelRatio()))
    return DisplayLayout(tuple(mappings))
