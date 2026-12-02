"""Measure GIF workers and idle KuroCapture on a private native X11 display."""

import argparse
import json
import os
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter, sleep

from PySide6.QtCore import QRect, QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from kurocapture.capture.gif_job import GifJob
from kurocapture.capture.grab import CaptureSession
from kurocapture.preferences import Preferences
from kurocapture.services.storage import Storage
from selection_probe import _stats
from test_capture_x11 import _native_window_bounds


class Sample(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.X11BypassWindowManagerHint)
        self.setGeometry(80, 90, 800, 450)
        self.offset = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.timer.start(83)

    def advance(self):
        self.offset = (self.offset+23) % 700
        self.update()

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#192639"))
            for x in range(0, self.width(), 22):
                painter.fillRect(QRect(x, 0, 10, 450), QColor.fromHsv(x % 360, 140, 171))
            painter.fillRect(QRect(self.offset, 70, 80, 230), QColor("#e68fb5"))


def rss(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])/1024
    except FileNotFoundError:
        pass
    return 0


def children():
    ids = set()
    for path in Path("/proc/self/task").glob("*/children"):
        try:
            ids.update(path.read_text().split())
        except FileNotFoundError:
            pass
    return ids


def run(seconds, n, ffmpeg):
    app = QApplication(["kc-gif-benchmark", "-platform", "xcb"])
    sample = Sample()
    sample.show()
    app.sync()
    QTest.qWait(120)
    bounds = _native_window_bounds(sample)
    storage = Storage()
    prefs = replace(Preferences(), gif_seconds=seconds)
    values = {key: [] for key in ("capture", "spool", "encode", "total_rss", "encoder_rss", "cache", "bytes")}
    summaries = []
    for _ in range(n):
        job = GifJob(storage, prefs, ffmpeg=ffmpeg, measured=lambda key, ms: values[key].append(ms))
        rss_high = encoder_high = 0.0

        def worker():
            with CaptureSession() as session:
                return job.run(lambda: session.grab_region(bounds).pixels)

        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(worker)
            job.request("start")
            try:
                while not future.done():
                    QTest.qWait(30)
                    aux = sum(rss(pid) for pid in children())
                    encoder_high = max(encoder_high, aux)
                    rss_high = max(rss_high, rss(os.getpid())+aux)
                result = future.result()
            finally:
                job.request("cancel")
        values["total_rss"].append(rss_high)
        values["encoder_rss"].append(encoder_high)
        values["cache"].append(result.cache_bytes)
        values["bytes"].append(result.path.stat().st_size)
        summaries.append((result.seconds, result.frames))
        result.close()
    print(json.dumps({"roi": [bounds.width, bounds.height], "fps": prefs.gif_fps, "seconds": seconds,
                      "runs": n, "playback_seconds_and_frames": summaries, "parent_child_rss_mib": values["total_rss"],
                      "encoder_rss_mib": values["encoder_rss"], "cache_peak_bytes": values["cache"],
                      "output_bytes": values["bytes"], "after_cleanup_bytes": storage.usage("cache", prefs).bytes,
                      **{key: _stats(values[key]) for key in ("capture", "spool", "encode")}}))


def idle():
    command = [sys.executable, "-m", "kurocapture"]
    tick = os.sysconf("SC_CLK_TCK")

    def ticks():
        stats = Path(f"/proc/{process.pid}/stat").read_text().rsplit(")", 1)[1].split()
        return int(stats[11])+int(stats[12])

    with subprocess.Popen([*command, "--foreground", "background"], stdout=subprocess.DEVNULL) as process:
        try:
            deadline = perf_counter()+4
            while perf_counter() < deadline:
                assert process.poll() is None, "KuroCapture exited before the idle measurement"
                if subprocess.run([*command, "status"], capture_output=True, timeout=3).returncode == 0:
                    break
                sleep(.08)
            else:
                raise TimeoutError("KuroCapture did not answer the idle probe")
            sleep(.4)
            before, start = ticks(), perf_counter()
            readings = []
            for _ in range(25):
                sleep(.2)
                readings.append(rss(process.pid))
            print(json.dumps({"idle_s": round(perf_counter()-start, 2), "idle_rss_mib": readings,
                              "one_core_percent": round(100*(ticks()-before)/tick/(perf_counter()-start), 3)}))
        finally:
            if process.poll() is None:
                subprocess.run([*command, "quit"], check=True, capture_output=True, timeout=5)
                assert process.wait(timeout=5) == 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=3)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--idle", action="store_true")
    args = parser.parse_args()
    assert os.environ.get("KUROCAPTURE_TEST_X11") == "1"
    if args.idle:
        idle()
    else:
        encoder = shutil.which("ffmpeg")
        if not encoder:
            raise SystemExit("FFmpeg is missing")
        run(args.seconds, args.samples, encoder)


if __name__ == "__main__":
    main()
