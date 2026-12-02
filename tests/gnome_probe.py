"""Use real GNOME accelerator dispatch only in a dedicated nested session."""

import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from time import perf_counter

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QPdfWriter, QWindow
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from kurocapture.identity import APP_VERSION
from kurocapture.capture.grab import CaptureSession
from kurocapture.capture.stitch import ScrollState, VerticalStitcher
from kurocapture.config import AppPaths
from kurocapture.geometry import PixelRect
from kurocapture.platform.shortcuts import GnomeShortcuts
from kurocapture.platform.windows import WindowQuery
from kurocapture.preferences import Preferences
from kurocapture.services.hotkeys import DesktopShortcuts, ShortcutRegistry
from kurocapture.ui.images import image_from_bgr
from kurocapture.ui.tray import tray_status
from desktop_probe import overlay_id
from scroll_probe import NativeWheel, wait_for
from selection_probe import _stats
from test_capture_x11 import _native_window_bounds


class Fixture(QLabel):
    def __init__(self):
        super().__init__("KuroCapture · synthetic application\nF1 and F2 local shortcut test")
        self.keys = []
        self.setWindowTitle("Synthetic foreground fixture")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("background: #e7f2f4; color: #172f39; font-size: 24px;")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.resize(620, 370)

    def keyPressEvent(self, event):
        self.keys.append(event.key())
        event.accept()


class Keys(NativeWheel):
    def __init__(self):
        super().__init__()
        self.x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        self.x11.XStringToKeysym.restype = ctypes.c_ulong
        self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        self.x11.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        self.xtst.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]

    def press(self, *keys):
        codes = [self.x11.XKeysymToKeycode(self.conn, self.x11.XStringToKeysym(name.encode())) for name in keys]
        assert all(codes)
        for code in codes:
            self.xtst.XTestFakeKeyEvent(self.conn, code, 1, 0)
        self.x11.XFlush(self.conn)
        QTest.qWait(16)
        for code in reversed(codes):
            self.xtst.XTestFakeKeyEvent(self.conn, code, 0, 0)
        self.x11.XFlush(self.conn)

    def focus(self, window):
        xid = window if isinstance(window, int) else window.winId()
        self.x11.XSetInputFocus(self.conn, xid, 1, 0)
        self.x11.XFlush(self.conn)

def cli(action):
    return subprocess.run([sys.executable, "-m", "kurocapture", action], text=True,
                          capture_output=True, timeout=6)


def assert_isolated():
    if (os.environ.get("KUROCAPTURE_TEST_GNOME") != "1"
            or not os.environ.get("XDG_RUNTIME_DIR", "").startswith("/tmp/sc-v014-gnome.")
            or os.environ.get("DBUS_SYSTEM_BUS_ADDRESS") != os.environ.get("DBUS_SESSION_BUS_ADDRESS")
            or not os.environ.get("HOME", "").startswith("/tmp/sc-v014-gnome.")):
        raise RuntimeError("GNOME probe requires isolated temporary D-Bus, HOME and XDG directories")


def observed_application():
    from kurocapture import app as application
    from kurocapture.capture.controller import CaptureController
    from kurocapture.cli import main as launch

    class ObservedController(CaptureController):
        def _painted(self, started):
            first = self._paint_pending
            super()._painted(started)
            if first:
                marker = Path(os.environ["HOME"]) / "synthetic-paint-ms"
                marker.write_text(str(perf_counter()))
                session = self._generation
                QTimer.singleShot(600, self, lambda: self._complete_fixture(session))

        def _complete_fixture(self, session):
            if self._generation == session and self.overlays:
                overlay = self.overlays[0]
                overlay.selection.pick(overlay.mapping.physical)
                self._output(overlay, "copy")

        def _show_result(self, snapshot):
            super()._show_result(snapshot)
            QTimer.singleShot(550, self.result, self.result.close)

    application.CaptureController = ObservedController
    raise SystemExit(launch(["--foreground", "background"]))


def foreground_apps(query, keyboard, *, pages_only=False):
    root = Path(os.environ["HOME"]) / "synthetic-docs"
    root.mkdir(exist_ok=True)
    text = root / "synthetic-v014.md"
    text.write_text("# KuroCapture synthetic content\n\n" + "\n\n".join(
        f"Section {i:03d} — synthetic text " + "sample " * (1 + (i*11) % 13) for i in range(100)))
    html = root / "synthetic.html"
    html.write_text("<title>KuroCapture synthetic browser</title><h1>Local synthetic page</h1>"
                    + "".join(f"<p>Synthetic paragraph {i}</p>" for i in range(50)))
    pdf = QPdfWriter(str(root / "synthetic-v014.pdf"))
    pdf.setResolution(96)
    with QPainter(pdf) as painter:
        font = QFont("DejaVu Sans")
        font.setPixelSize(13)
        painter.setFont(font)
        for i in range(3):
            for row, y in enumerate(range(28, 940, 24)):
                figure = row + i*40
                painter.fillRect(85, y-10, 7+figure*19 % 92, 12, QColor.fromHsv(figure*71 % 360, 178, 210))
                painter.drawText(188, y, f"PDF fixture {figure:03d} · " + "Document " * (1+(figure*11) % 4))
            if i != 2:
                pdf.newPage()
    fixtures = {
        "Firefox": ("firefox", ["--no-remote", "--profile", str(root/"firefox"), str(html)], "firefox"),
        "VSCode": ("code", ["--new-window", "--disable-extensions", "--disable-gpu", "--password-store=basic",
                           "--disable-workspace-trust",
                           "--user-data-dir", str(root/"vscode"), str(text)], "code"),
        "Typora": ("typora", ["--password-store=basic", str(text)], "typora"),
        "Evince": ("evince", [str(root/"synthetic-v014.pdf")], "evince"),
        "Ubuntu Terminal": ("gnome-terminal", ["--wait", "--", "sleep", "25"], "terminal"),
        "Nautilus": ("nautilus", ["--new-window", str(root)], "nautilus"),
    }

    def window_for(klass, title=""):
        windows = subprocess.check_output(["xprop", "-root", "_NET_CLIENT_LIST"], text=True, timeout=2)
        for xid in reversed(re.findall(r"0x[0-9a-f]+", windows)):
            reply = subprocess.run(["xprop", "-id", xid, "WM_CLASS", "_NET_WM_NAME"], text=True,
                                   capture_output=True, timeout=2)
            lines = reply.stdout.lower().splitlines()
            if (lines and klass in lines[0] and (not title or len(lines) > 1 and title in lines[1])
                    and query.is_viewable(int(xid, 16))):
                return int(xid, 16)
        return None

    def any_overlay():
        return (xid := overlay_id()) is not None and query.is_viewable(xid)

    result = {}
    for application, (executable, args, klass) in fixtures.items():
        if pages_only and application not in ("VSCode", "Typora", "Evince"):
            continue
        if not shutil.which(executable):
            result[application] = "未找到程序"
            continue
        process = subprocess.Popen([executable, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        stage = "窗口映射"
        try:
            document_title = "synthetic-v014" if application in ("VSCode", "Typora", "Evince") else ""
            wait_for(lambda: window_for(klass, document_title if pages_only else "") is not None
                     or process.poll() not in (0, None), seconds=8)
            xid = window_for(klass, document_title if pages_only else "")
            if xid is None:
                result[application] = "嵌套会话未映射窗口"
                continue
            peer = QWindow.fromWinId(xid)
            peer.requestActivate()
            keyboard.focus(xid)
            stage = "前台 F1"
            QTest.qWait(170)
            if not pages_only:
                keyboard.press("F1")
                wait_for(any_overlay)
                wait_for(lambda: not any_overlay())
            result[application] = "真实应用窗口已映射" if pages_only else "前台窗口 F1 触发"
            if document_title:
                stage = "等待文档加载"
                wait_for(lambda: window_for(klass, document_title) is not None, seconds=8)
                document = QWindow.fromWinId(window_for(klass, document_title))
                result[application] += "，" + real_page(application, document, keyboard)
            if application == "Firefox":
                stage = "浏览器全屏"
                peer.requestActivate()
                keyboard.focus(xid)
                keyboard.press("F11")
                wait_for(lambda: "_NET_WM_STATE_FULLSCREEN" in subprocess.check_output(
                    ["xprop", "-id", hex(xid), "_NET_WM_STATE"], text=True, timeout=2))
                keyboard.press("F1")
                wait_for(any_overlay)
                wait_for(lambda: not any_overlay())
                result[application] += "，浏览器全屏通过"
        except (AssertionError, subprocess.SubprocessError) as error:
            result[application] = result.get(application, "未通过") + f"（{stage}：{error}）"
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
    return result


def real_page(application, window, keyboard):
    """Observe conservative matching for an installed app showing fixture content."""
    window.requestActivate()
    keyboard.focus(window)
    QTest.qWait(500)
    bounds = _native_window_bounds(window)
    if bounds.width < 220 or bounds.height < 270 or bounds.top < 0:
        return "滚动区太小"
    left = {"VSCode": .33, "Typora": .19, "Evince": .30}[application]
    area = PixelRect(bounds.left+round(bounds.width*left), bounds.top+round(bounds.height*.18),
                     bounds.right-round(bounds.width*.12), bounds.bottom-round(bounds.height*.14))
    QCursor.setPos(area.left+area.width//2, area.top+area.height//2)
    QTest.qWait(240)
    with CaptureSession() as sampler:
        topology = sampler.topology()
        if not topology.root.contains(area):
            return "滚动区超出测试显示"
        capture = lambda: sampler.grab_region(area, expected=topology).pixels
        job = VerticalStitcher(capture())
        states = []
        for _ in range(4):
            keyboard.wheel(True)
            QTest.qWait(200)
            states.append(job.feed(capture()))
        appended = sum(update.added is not None for update in states)
        reasons = sorted({update.match.reason for update in states if update.match.reason})
        return (f"真实页面追加 {appended}/4，拒绝 {sum(update.state == ScrollState.GAP for update in states)}/4，"
                f"最终确认 {job.height} 行" + (f"（{'、'.join(reasons)}）" if reasons else ""))


def tray_item():
    watcher = "org.kde.StatusNotifierWatcher"
    command = ["gdbus", "call", "--session", "--timeout", "1"]
    response = subprocess.run([*command, "--dest", watcher, "--object-path", "/StatusNotifierWatcher",
                               "--method", "org.freedesktop.DBus.Properties.Get", watcher,
                               "RegisteredStatusNotifierItems"], capture_output=True, text=True, timeout=2)
    if response.returncode:
        return False
    for item in re.findall(r"'([^']+)'", response.stdout):
        service, _, object_path = item.partition("/")
        for field in ("Title", "Id"):
            prop = subprocess.run([*command, "--dest", service, "--object-path",
                                   "/" + (object_path or "StatusNotifierItem"), "--method",
                                   "org.freedesktop.DBus.Properties.Get", "org.kde.StatusNotifierItem", field],
                                  capture_output=True, text=True, timeout=2)
            if prop.returncode == 0 and "kurocapture" in prop.stdout.casefold() or prop.returncode == 0 and "kurocapture" in prop.stdout.casefold():
                return True
    return False


def main():
    assert_isolated()
    app = QApplication(["kurocapture-gnome-probe", "-platform", "xcb"])
    app.setQuitOnLastWindowClosed(False)
    fixture = Fixture()
    fixture.show()
    query = WindowQuery()
    keyboard = Keys()
    paths = AppPaths.from_environment(os.environ)
    paths.prepare_storage()
    backend = GnomeShortcuts()
    registry = ShortcutRegistry(paths.state / "shortcuts.json", backend)
    desired = DesktopShortcuts.desired(Preferences())
    old_pos = QCursor.pos()
    observed = None

    def foreground():
        fixture.raise_()
        fixture.activateWindow()
        fixture.setFocus()
        wait_for(fixture.isActiveWindow)
        keyboard.focus(fixture)

    def mapped_overlay():
        return (xid := overlay_id()) is not None and query.is_viewable(xid)

    def result_visible(expected):
        response = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True, timeout=3)
        return response.returncode == 0 and any(title in response.stdout for title in ("截图编辑", "Screenshot Editor")) == expected

    def exposed(since):
        xid = overlay_id()
        if xid is None or not query.is_viewable(xid):
            return False
        if observed is not None:
            marker = Path(os.environ["HOME"]) / "synthetic-paint-ms"
            try:
                return float(marker.read_text()) >= since
            except (FileNotFoundError, ValueError):
                return False
        return not app.primaryScreen().grabWindow(xid, 10, 10, 24, 24).isNull()

    def capture_sample():
        QCursor.setPos(fixture.geometry().center())
        start = perf_counter()
        keyboard.press("F1")
        wait_for(lambda: exposed(start), seconds=6)
        return (perf_counter()-start)*1000

    try:
        foreground()
        registry.apply(desired)
        assert backend.installed() == desired
        print("Verified written GNOME bindings F1 and F2", flush=True)
        QTest.qWait(900)
        cold = capture_sample()
        assert cli("quit").returncode == 0
        wait_for(lambda: overlay_id() is None and not backend.installed())
        observed = subprocess.Popen([sys.executable, __file__, "--observed"])
        wait_for(lambda: backend.installed() == desired, seconds=6)
        QTest.qWait(900)
        foreground()
        capture_sample()
        wait_for(lambda: not mapped_overlay())
        foreground()
        restore_start = perf_counter()
        keyboard.press("F2")
        wait_for(lambda: result_visible(True))
        restore_ms = (perf_counter()-restore_start)*1000
        wait_for(lambda: result_visible(False))
        warm = []
        for fullscreen in (False, True):
            if fullscreen:
                fixture.showFullScreen()
                QTest.qWait(220)
            for _ in range(5):
                foreground()
                warm.append(capture_sample())
                wait_for(lambda: not mapped_overlay())
        fixture.showNormal()
        applications = foreground_apps(query, keyboard) if "--applications" in sys.argv else {}
        indicator = tray_status()
        registered_tray = tray_item()
        if "--review-tray" in sys.argv and registered_tray:
            with CaptureSession() as sampler:
                root = sampler.topology().root
                part = PixelRect(root.right-230, root.top, root.right, root.top+30)
                path = Path(__file__).resolve().parents[1] / "docs" / "images" / f"v{APP_VERSION}-gnome-tray.png"
                assert image_from_bgr(sampler.grab_region(part).pixels).save(str(path))
        subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver",
                        "--object-path", "/org/gnome/ScreenSaver", "--method",
                        "org.gnome.ScreenSaver.SetActive", "true"], check=True, capture_output=True, timeout=3)
        refused = cli("capture")
        assert refused.returncode == 1 and "screen-locked" in refused.stderr
        quit_result = cli("quit")
        assert quit_result.returncode == 0, quit_result.stderr
        assert observed.wait(timeout=6) == 0
        wait_for(lambda: not backend.installed())
        subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver",
                        "--object-path", "/org/gnome/ScreenSaver", "--method",
                        "org.gnome.ScreenSaver.SetActive", "false"], check=True, capture_output=True, timeout=3)
        QTest.qWait(900)
        foreground()
        keyboard.press("F1")
        QTest.qWait(100)
        local_f1 = Qt.Key.Key_F1 in fixture.keys
        print(json.dumps({"f1_cold_ms": round(cold, 2), "f1_windowed": _stats(warm[:5]),
                          "f1_fullscreen": _stats(warm[5:]), "f2_restore_ms": round(restore_ms, 2),
                          "local_f1_after_quit": local_f1, "lock_ipc_refused": True, "tray": indicator,
                          "tray_item_registered": registered_tray, "applications": applications}, ensure_ascii=False))
    finally:
        cli("quit")
        if observed is not None and observed.poll() is None:
            observed.terminate()
            observed.wait(timeout=3)
        registry.recover() if not registry.enabled else registry.deactivate(permanent=True)
        QCursor.setPos(old_pos)
        fixture.close()
        keyboard.close()
        query.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--observed"]:
        assert_isolated()
        observed_application()
    elif "--pages-only" in sys.argv:
        assert_isolated()
        app = QApplication(["kurocapture-gnome-probe", "-platform", "xcb"])
        query = WindowQuery()
        keyboard = Keys()
        try:
            print(json.dumps(foreground_apps(query, keyboard, pages_only=True), ensure_ascii=False))
        finally:
            query.close()
            keyboard.close()
    else:
        main()
