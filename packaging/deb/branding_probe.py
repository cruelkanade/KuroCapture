"""Verify the installed desktop, X11 window and StatusNotifier icons."""

import re
import struct
import subprocess
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk


def desktop_icon(root, brand):
    share = root / "share"
    desktop = Gio.DesktopAppInfo.new_from_filename(str(share / "applications/kurocapture.desktop"))
    icon = desktop.get_icon()
    assert icon.to_string() == "kurocapture", icon.to_string()
    theme_root = share / "icons"
    theme = Gtk.IconTheme.new()
    theme.set_search_path([str(theme_root)])
    theme.set_custom_theme("hicolor")
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        icon_info = theme.lookup_by_gicon(icon, size, Gtk.IconLookupFlags(0))
        assert icon_info is not None, size
        image = Path(icon_info.get_filename())
        assert image == theme_root / f"hicolor/{size}x{size}/apps/kurocapture.png", image
        assert image.read_bytes() == (brand / f"kurocapture-{size}.png").read_bytes()
    svg = theme_root / "hicolor/scalable/apps/kurocapture.svg"
    assert svg.read_bytes() == (brand / "kurocapture.svg").read_bytes()


def window_pixmaps():
    windows = subprocess.check_output(["xwininfo", "-root", "-tree"], text=True, timeout=4)
    window = re.search(r'^\s*(0x[0-9a-f]+)\s+"KuroCapture".*\("kurocapture" "kurocapture"\)', windows, re.M)
    assert window is not None
    prop = subprocess.check_output(
        ["xprop", "-notype", "-id", window[1], "-f", "_NET_WM_ICON", "32c", "_NET_WM_ICON"],
        text=True, timeout=4,
    )
    values = tuple(map(int, re.findall(r"\d+", prop.partition("=")[2])))
    offset = 0
    while offset + 2 <= len(values):
        width, height = values[offset:offset+2]
        end = offset + 2 + width * height
        assert width and height and end <= len(values)
        yield width, height, values[offset+2:end]
        offset = end


def tray_pixmaps():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)

    def prop(service, path, interface, name):
        reply = bus.call_sync(service, path, "org.freedesktop.DBus.Properties", "Get",
                              GLib.Variant("(ss)", (interface, name)), GLib.VariantType.new("(v)"),
                              Gio.DBusCallFlags.NONE, 1500, None)
        return reply.unpack()[0]

    watcher = "org.kde.StatusNotifierWatcher"
    interface = "org.kde.StatusNotifierItem"
    observed = []
    for item in prop(watcher, "/StatusNotifierWatcher", watcher, "RegisteredStatusNotifierItems"):
        service, _, object_path = item.partition("/")
        path = "/" + (object_path or "StatusNotifierItem")
        try:
            title = prop(service, path, interface, "Title")
            identity = prop(service, path, interface, "Id")
            observed.append((title, identity))
            if "kurocapture" not in title.casefold() and "kurocapture" not in identity.casefold():
                continue
            for width, height, data in prop(service, path, interface, "IconPixmap"):
                yield width, height, struct.unpack(f">{width*height}I", bytes(data))
            return
        except GLib.Error as error:
            observed.append(str(error))
    raise AssertionError(f"No KuroCapture StatusNotifier pixmaps: {observed}")


def check_rendered_icon(icon, pixmaps, label, image_format):
    sizes = []
    for width, height, pixels in pixmaps:
        image = icon.pixmap(width, height).toImage().convertToFormat(image_format)
        assert (image.width(), image.height()) == (width, height)
        assert pixels == struct.unpack(f"={width*height}I", image.constBits()), (label, width, height)
        sizes.append(f"{width}×{height}")
    assert sizes, f"No pixmaps exported by {label}"
    print(f"{label}: matched the V0.1.5 SVG at {', '.join(sizes)}")


def main(root, brand):
    sys.path.insert(0, str(root / "lib/kurocapture/python"))
    from PySide6.QtGui import QIcon, QImage
    from PySide6.QtWidgets import QApplication

    app = QApplication([])
    desktop_icon(root, brand)
    check_rendered_icon(QIcon(str(brand / "kurocapture.svg")), window_pixmaps(),
                        "X11 settings window", QImage.Format.Format_ARGB32)
    check_rendered_icon(QIcon(str(brand / "kurocapture-tray.svg")), tray_pixmaps(),
                        "GNOME StatusNotifier", QImage.Format.Format_ARGB32)
    app.quit()


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
