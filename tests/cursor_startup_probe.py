"""Verify the Qt cursor on each launch path in the isolated GNOME session."""

import argparse
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from desktop_probe import overlay_id
from gnome_probe import Keys, assert_isolated
from scroll_probe import wait_for
from kurocapture.capture.grab import CaptureSession
from kurocapture.config import AppPaths
from kurocapture.desktop_entry import autostart_path, register_desktop, set_autostart
from kurocapture.platform.windows import WindowQuery
from kurocapture.platform.x11 import session_key
from kurocapture.transport import instance_paths


THEME = "KuroCapture-Cursor-Test"
HOTSPOTS = {24: (4, 6), 72: (11, 17)}


def build_theme():
    root = Path.home() / ".icons" / THEME
    cursors = root / "cursors"
    cursors.mkdir(parents=True)
    (root / "index.theme").write_text(f"[Icon Theme]\nName={THEME}\n", encoding="utf-8")
    cross = []
    arrow = []
    for size, (x, y) in HOTSPOTS.items():
        png = root / f"{size}.png"
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(QColor(160, 60, 200))
        assert image.save(str(png))
        cross.append(f"{size} {x} {y} {png}\n")
        arrow.append(f"{size} 1 1 {png}\n")
    for name, config in (("crosshair", cross), ("left_ptr", arrow)):
        subprocess.run(["xcursorgen", "-", str(cursors / name)], input="".join(config),
                       text=True, check=True, timeout=4)
    (cursors / "cross").symlink_to("crosshair")
    (cursors / "default").symlink_to("left_ptr")


def bus(*args, check=True):
    return subprocess.run(["gdbus", "call", "--session", "--timeout", "2", *args],
                          check=check, capture_output=True, text=True, timeout=3).stdout


def item_name():
    watcher = "org.kde.StatusNotifierWatcher"
    reply = bus("--dest", watcher, "--object-path", "/StatusNotifierWatcher", "--method",
                "org.freedesktop.DBus.Properties.Get", watcher, "RegisteredStatusNotifierItems", check=False)
    return next((entry for entry in re.findall(r"'([^']+)'", reply) if "StatusNotifierItem" in entry), None)


def restart_from_tray(item):
    service, _, item_path = item.partition("/")
    prop = bus("--dest", service, "--object-path", "/" + item_path, "--method",
               "org.freedesktop.DBus.Properties.Get", "org.kde.StatusNotifierItem", "Menu")
    menu = re.search(r"'(/[^']+)'", prop)[1]
    target = ("--dest", service, "--object-path", menu, "--method")
    layout = bus(*target, "com.canonical.dbusmenu.GetLayout", "0", "1", "['label']")
    restart = re.search(r"\((\d+), \{[^}]*'label': <'[^']*(?:重启|Restart) KuroCapture'>", layout)
    assert restart is not None, layout
    bus(*target, "com.canonical.dbusmenu.Event", restart[1], "clicked", "<0>", "0")


def set_cursor(size):
    for setting, value in (("cursor-theme", THEME), ("cursor-size", str(size))):
        subprocess.run(["gsettings", "set", "org.gnome.desktop.interface", setting, value], check=True, timeout=4)


def inherited_cursor_size():
    env = os.environ
    _, endpoint = instance_paths(AppPaths.from_environment(env).runtime, session_key(env))
    with socket.socket(socket.AF_UNIX) as peer:
        peer.connect(str(endpoint))
        pid, _, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    raw = Path(f"/proc/{pid}/environ").read_bytes()
    return next((entry.removeprefix(b"XCURSOR_SIZE=") for entry in raw.split(b"\0")
                 if entry.startswith(b"XCURSOR_SIZE=")), None)


def measure(cli, query, keys, size):
    cli("capture")
    window = None

    def mapped():
        nonlocal window
        window = overlay_id()
        return window is not None and query.is_viewable(window)

    wait_for(mapped, seconds=6)
    region = query.owned_bounds(window)
    x, y = region.left + 137, region.top + 153
    keys.focus(window)
    keys.xtst.XTestFakeMotionEvent(keys.conn, -1, x, y, 0)
    keys.x11.XSync(keys.conn, 0)
    expected = (size, size, *HOTSPOTS[size])
    with CaptureSession() as sampler:
        def shown():
            native = sampler.sample_cursor()
            return (native.bounds.width, native.bounds.height, x-native.bounds.left, y-native.bounds.top)

        try:
            wait_for(lambda: shown() == expected)
        except AssertionError as error:
            raise AssertionError(f"Native cursor {shown()}, expected {expected}") from error
    lock = ("--dest", "org.gnome.ScreenSaver", "--object-path", "/org/gnome/ScreenSaver",
            "--method", "org.gnome.ScreenSaver.SetActive")
    bus(*lock, "true")
    try:
        wait_for(lambda: not query.is_viewable(window))
    finally:
        bus(*lock, "false")
    return expected


def run(launcher, desktop):
    assert_isolated()
    assert "XCURSOR_THEME" not in os.environ and "XCURSOR_SIZE" not in os.environ
    build_theme()
    set_cursor(72)
    desktop = desktop or register_desktop(os.environ)
    query = WindowQuery()
    keys = Keys()

    def cli(*args, check=True, **options):
        return subprocess.run([*launcher, *args], check=check, capture_output=True, text=True, timeout=6, **options)

    def stop():
        cli("quit", check=False)
        wait_for(lambda: cli("status", check=False).returncode == 1, seconds=6)

    def launch_entry(path):
        subprocess.run(["gio", "launch", str(path)], check=True, timeout=6)
        wait_for(lambda: cli("status", check=False).returncode == 0, seconds=6)

    try:
        cli("background")
        print("CLI", measure(cli, query, keys, 72), flush=True)

        wait_for(item_name)
        old = item_name()
        set_cursor(24)
        restart_from_tray(old)
        wait_for(lambda: (current := item_name()) is not None and current != old, seconds=8)
        wait_for(lambda: cli("status", check=False).returncode == 0, seconds=6)
        print("Tray restart", measure(cli, query, keys, 24), flush=True)
        stop()

        set_cursor(72)
        launch_entry(desktop)
        print("Application menu", measure(cli, query, keys, 72), flush=True)
        stop()

        set_autostart(os.environ, True)
        launch_entry(autostart_path(os.environ))
        print("Autostart entry", measure(cli, query, keys, 72), flush=True)
        stop()

        cli("background", env={**os.environ, "XCURSOR_SIZE": "24"})
        assert inherited_cursor_size() == b"24"
        print("Explicit size", measure(cli, query, keys, 24), flush=True)
    finally:
        stop()
        set_autostart(os.environ, False)
        keys.close()
        query.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path)
    parser.add_argument("--desktop", type=Path)
    options = parser.parse_args()
    app = QApplication(["kurocapture-cursor-startup-probe", "-platform", "xcb"])
    run((str(options.launcher),) if options.launcher else (sys.executable, "-m", "kurocapture"), options.desktop)
