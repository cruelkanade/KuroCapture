"""Measure real CLI cold and warm capture until X11 shows the overlay."""

import argparse
import json
import os
import re
import socket
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from PySide6.QtCore import QPoint
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kurocapture.config import AppPaths
from kurocapture.platform.windows import WindowQuery
from kurocapture.platform.x11 import session_key
from kurocapture.transport import instance_paths
from kurocapture.ui.tray import tray_status
from selection_probe import _stats, wait_for
from test_capture_x11 import PatternWindow, _native_window_bounds


def invoke(env, action, launcher):
    command = [launcher] if launcher else [sys.executable, "-m", "kurocapture"]
    return subprocess.Popen([*command, action], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def checked(process):
    out, err = process.communicate(timeout=6)
    if process.returncode:
        raise RuntimeError(err or out)


def overlay_id():
    reply = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True, timeout=4, check=False)
    if reply.returncode:
        return None
    for line in reply.stdout.splitlines():
        if ('"选区' in line or '"Selection' in line) and '("kurocapture" "kurocapture")' in line:
            return int(re.match(r"\s*(0x[0-9a-f]+)", line)[1], 16)
    return None


def resident_mib(endpoint):
    with socket.socket(socket.AF_UNIX) as peer:
        peer.connect(str(endpoint))
        pid, _, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    for row in Path(f"/proc/{pid}/status").read_text().splitlines():
        if row.startswith("VmRSS:"):
            return int(row.split()[1]) / 1024
    raise RuntimeError("Kernel did not report process RSS")


def timings(app, window, env, n, launcher=None):
    native = _native_window_bounds(window)
    endpoint = instance_paths(AppPaths.from_environment(env).runtime, session_key(env))[1]
    result = {}
    query = WindowQuery()
    try:
        if overlay_id() is not None:
            raise RuntimeError("Close any pre-existing KuroCapture capture overlay before benchmarking")
        for mode in ("cold", "warm"):
            visible, cli, rss = [], [], []
            for _ in range(n):
                if mode == "warm":
                    checked(invoke(env, "background", launcher))
                try:
                    window.raise_()
                    app.sync()
                    QTest.qWait(20)
                    begin = perf_counter()
                    capture = invoke(env, "capture", launcher)
                    exit_time = None
                    xid = None

                    def exposed():
                        nonlocal xid, exit_time
                        if exit_time is None and capture.poll() is not None:
                            exit_time = perf_counter()
                        xid = xid or overlay_id()
                        if xid is None or not query.is_viewable(xid):
                            return False
                        # Require readable nonuniform pixels in the overlay's own X11 drawable.
                        sample = app.primaryScreen().grabWindow(xid, native.left, native.top + 20, 16, 16).toImage()
                        return not sample.isNull() and sample.pixel(0, 0) != sample.pixel(15, 15)

                    try:
                        wait_for(exposed, seconds=7)
                        visible.append((perf_counter()-begin)*1000)
                        checked(capture)
                        cli.append(((exit_time or perf_counter())-begin)*1000)
                        rss.append(resident_mib(endpoint))
                    finally:
                        if capture.poll() is None:
                            capture.kill()
                            capture.communicate()
                finally:
                    if endpoint.is_socket():
                        checked(invoke(env, "quit", launcher))
                        wait_for(lambda: not endpoint.exists())
            result[mode] = {"cli_to_overlay": _stats(visible), "cli_return": _stats(cli),
                            "rss_mib_mean": round(sum(rss) / n, 2), "rss_mib_max": round(max(rss), 2)}
    finally:
        query.close()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--launcher", type=lambda value: str(Path(value).resolve()))
    args = parser.parse_args()
    app = QApplication(["kurocapture-desktop-probe", "-platform", "xcb"])
    previous = QCursor.pos()
    QCursor.setPos(app.primaryScreen().geometry().bottomRight() - QPoint(20, 20))
    window = PatternWindow(app.primaryScreen().devicePixelRatio())
    window.move(80, 80)
    window.show()
    app.sync()
    QTest.qWait(120)
    try:
        with TemporaryDirectory(prefix="sc-cli-", dir="/tmp") as work:
            folder = Path(work)
            runtime = folder/"run"
            runtime.mkdir(mode=0o700)
            env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime),
                   **{f"XDG_{key}_HOME": str(folder/key.lower()) for key in ("CONFIG", "CACHE", "STATE", "DATA")}}
            print(json.dumps({"tray": tray_status(), **timings(app, window, env, args.count, args.launcher)},
                             ensure_ascii=False))
    finally:
        QCursor.setPos(previous)
        window.close()


if __name__ == "__main__":
    main()
