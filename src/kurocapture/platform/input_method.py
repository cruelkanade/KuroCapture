"""Resolve the user's X11 input method without changing the session environment."""

import os
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QLibrary, QLibraryInfo, QPluginLoader
from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage

FCITX = "org.fcitx.Fcitx5"
PORTAL = "org.freedesktop.portal.IBus"


def _qt_frontend(keys, env):
    version = QLibraryInfo.version()
    abi = version.majorVersion(), version.minorVersion()
    paths = [QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath),
             *env.get("QT_PLUGIN_PATH", "").split(os.pathsep)]
    for base in filter(None, paths):
        for path in (Path(base) / "platforminputcontexts").glob("*.so"):
            loader = QPluginLoader(str(path.absolute()))
            metadata = loader.metaData()
            built = metadata.get("version", 0)
            plugin_abi = built >> 16, (built >> 8) & 255
            if (plugin_abi[0] == abi[0] and plugin_abi[1] <= abi[1]
                    and keys.intersection(metadata.get("MetaData", {}).get("Keys", []))):
                loader.setLoadHints(QLibrary.LoadHint.ResolveAllSymbolsHint | QLibrary.LoadHint.PreventUnloadHint)
                if loader.load():
                    return True
    return False


def _pid(service):
    bus = QDBusConnection.sessionBus()
    if bus.isConnected():
        message = QDBusMessage.createMethodCall("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                                "org.freedesktop.DBus", "GetConnectionUnixProcessID")
        message.setArguments([service])
        reply = bus.call(message, QDBus.CallMode.Block, 300)
        if reply.type() == QDBusMessage.MessageType.ReplyMessage and reply.arguments():
            return reply.arguments()[0]
    return None


def prepare_input_method(platform, env):
    """Keep explicit Qt preferences and use only a verified protocol fallback."""
    if platform != "xcb" or env.get("QT_IM_MODULES"):
        return "由当前 Qt 会话决定"
    requested = env.get("QT_IM_MODULE", "").lower()
    if not requested:
        hint = env.get("XMODIFIERS", "").lower().removeprefix("@im=")
        # Native IBus runs on its private bus, not the session bus queried for Fcitx5.
        if hint == "ibus" or (hint in ("fcitx", "fcitx5") and _pid(FCITX)):
            requested = hint
    if not requested:
        return "普通键盘 · Qt 默认"
    if requested in ("fcitx", "fcitx5"):
        if _qt_frontend({requested}, env):
            if not env.get("QT_IM_MODULE"):
                env["QT_IM_MODULE"] = requested
            return "Fcitx5 · Qt 6 原生前端"
        owner = _pid(FCITX)
        if owner and _pid(PORTAL) == owner and _qt_frontend({"ibus"}, env):
            env["QT_IM_MODULE"] = "ibus"
            env["IBUS_USE_PORTAL"] = "1"
            return "Fcitx5 · Qt 6 Portal 接口"
        return "Fcitx5 · 缺少可用的 Qt 6 输入法前端"
    if requested == "compose":
        return "由当前 Qt 会话决定"
    if _qt_frontend({requested}, env):
        if not env.get("QT_IM_MODULE"):
            env["QT_IM_MODULE"] = requested
        if requested == "ibus":
            return "IBus · Qt 前端"
        return f"{requested} · Qt 前端"
    if requested == "ibus":
        return "IBus · 缺少可用的 Qt 6 输入法前端"
    return f"{requested} · 缺少可用的 Qt 6 输入法前端"


@contextmanager
def input_method_environment(platform):
    """Apply the frontend choice while Qt initializes and restore inherited variables."""
    original = {key: os.environ.get(key) for key in ("QT_IM_MODULE", "IBUS_USE_PORTAL")}
    try:
        yield prepare_input_method(platform, os.environ)
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
