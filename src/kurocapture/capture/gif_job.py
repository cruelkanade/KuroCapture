"""Record a bounded, variable-rate GIF without retaining raw frames."""

import math
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from os import SEEK_CUR
from threading import Condition, Event
from time import monotonic

import cv2

from ..i18n import tr
from ..services.storage import MIB, available_directory

MAX_PIXELS = 1920 * 1080
MAX_BYTES = 384 * MIB
ENCODER_ADDRESS_SPACE = 768 * MIB
ENCODE_TIMEOUT = 90
ENCODER_LIMITS = """
import os
import resource
import sys

os.umask(0o077)
for resource_id, argument in ((resource.RLIMIT_AS, 1), (resource.RLIMIT_FSIZE, 2)):
    requested = int(sys.argv[argument])
    hard_limit = resource.getrlimit(resource_id)[1]
    limit = requested if hard_limit == resource.RLIM_INFINITY else min(requested, hard_limit)
    resource.setrlimit(resource_id, (limit, limit))
os.execv(sys.argv[3], sys.argv[3:])
"""


@dataclass(frozen=True)
class GifStatus:
    state: str
    seconds: float


@dataclass(frozen=True)
class GifResult:
    lease: object
    seconds: float
    frames: int
    cache_bytes: int

    @property
    def path(self):
        return self.lease.path / "result.gif"

    def close(self):
        self.lease.close()


def frame_delays(timestamps, elapsed):
    """Quantize cumulative boundaries to centiseconds without accumulated drift."""
    end = max(round(elapsed * 100), round(timestamps[-1] * 100) + 2)
    boundaries = [0, *(round(t * 100) for t in timestamps[1:]), end]
    return [last - first for first, last in zip(boundaries, boundaries[1:])]


def _gif_delays(path, delays):
    """Apply the measured GIF clock to the encoder's graphic control extensions."""
    def read(stream, size):
        data = stream.read(size)
        if len(data) != size:
            raise ValueError(tr("GIF 编码结果不完整"))
        return data

    def skip_table(stream, flags):
        if flags & 0x80:
            stream.seek(3 << ((flags & 7) + 1), SEEK_CUR)

    def skip_blocks(stream):
        while size := read(stream, 1)[0]:
            stream.seek(size, SEEK_CUR)

    with path.open("r+b") as stream:
        header = read(stream, 13)
        if header[:6] != b"GIF89a":
            raise ValueError(tr("GIF 编码格式异常"))
        skip_table(stream, header[10])
        frame = 0
        timed = False
        while (tag := read(stream, 1)) != b"\x3b":
            if tag == b"\x21":
                if read(stream, 1) != b"\xf9":
                    skip_blocks(stream)
                    continue
                if timed or frame >= len(delays) or read(stream, 1) != b"\x04":
                    raise ValueError(tr("GIF 帧时序异常"))
                read(stream, 1)
                stream.write(delays[frame].to_bytes(2, "little"))
                read(stream, 2)
                timed = True
            elif tag == b"\x2c" and timed:
                skip_table(stream, read(stream, 9)[8])
                read(stream, 1)
                skip_blocks(stream)
                frame += 1
                timed = False
            else:
                raise ValueError(tr("GIF 帧格式异常"))
        if timed or frame != len(delays):
            raise ValueError(tr("GIF 编码帧数与采集结果不一致"))


class GifJob:
    def __init__(self, storage, prefs, *, ffmpeg, measured=lambda key, ms: None):
        self.storage = storage
        self.prefs = prefs
        self.ffmpeg = ffmpeg
        self.measured = measured
        self._changed = Condition()
        self._cancelled = Event()
        self._state = "ready"
        self._elapsed = 0.0
        self._since = 0.0

    def _time(self):
        elapsed = self._elapsed
        if self._state == "recording":
            elapsed += monotonic() - self._since
        return min(self.prefs.gif_seconds, elapsed)

    def status(self):
        with self._changed:
            return GifStatus(self._state, self._time())

    def request(self, action):
        with self._changed:
            state = self._state
            if action == "cancel":
                self._cancelled.set()
                self._state = "cancelled"
            elif (state, action) in (("ready", "start"), ("paused", "resume")):
                self._since = monotonic()
                self._state = "recording"
            elif state == "recording" and action == "pause":
                self._elapsed = self._time()
                self._state = "paused"
            elif state in ("recording", "paused") and action == "finish":
                self._elapsed = self._time()
                self._state = "encoding"
            self._changed.notify_all()

    def _tick(self, next_frame):
        with self._changed:
            while True:
                when = self._time()
                if self._state in ("cancelled", "encoding"):
                    return self._state, when
                if self._state != "recording":
                    self._changed.wait()
                elif when >= self.prefs.gif_seconds:
                    self._elapsed = when
                    self._state = "encoding"
                elif when >= next_frame:
                    return "recording", when
                else:
                    self._changed.wait(next_frame - when)

    def _ffmpeg(self, lease, args, *, file_limit):
        # Set limits in a fresh child so the threaded Qt parent never runs preexec_fn.
        command = [sys.executable, "-I", "-c", ENCODER_LIMITS, str(ENCODER_ADDRESS_SPACE), str(file_limit),
                   self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *args]
        start = monotonic()
        with subprocess.Popen(command, cwd=lease.path, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              pass_fds=(lease.lock_fd,)) as process:
            try:
                while True:
                    if self._cancelled.is_set():
                        return None
                    if monotonic() - start > ENCODE_TIMEOUT:
                        raise TimeoutError(tr("GIF 编码超时"))
                    try:
                        output, _ = process.communicate(timeout=.1)
                        if process.returncode:
                            raise RuntimeError(tr("FFmpeg 无法编码 GIF，请检查安装、缓存路径和可用空间"))
                        return output
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def _encode(self, lease, timestamps, elapsed, budget, used):
        delays = frame_delays(timestamps, elapsed)
        remaining = budget - used
        available_directory(lease.path, reserve=remaining)
        start = monotonic()
        inputs = ["-threads", "1", "-framerate", str(self.prefs.gif_fps), "-i", "frame-%05d.png"]
        # A small moving cursor can introduce colors absent from the diff palette.
        palette = "palettegen=stats_mode=full" if self.prefs.gif_cursor else "palettegen=stats_mode=diff"
        if self._ffmpeg(lease, [*inputs, "-filter_threads", "1", "-vf", palette,
                                "-frames:v", "1", "-y", "palette.png"], file_limit=min(remaining, MIB)) is None:
            return None
        palette_size = (lease.path / "palette.png").stat().st_size
        with_limits = remaining - palette_size
        progress = self._ffmpeg(lease, [*inputs, "-threads", "1", "-i", "palette.png",
                                        "-filter_complex_threads", "1", "-lavfi",
                                        "paletteuse=dither=sierra2_4a:diff_mode=rectangle", "-vsync", "vfr",
                                        "-loop", "0", "-fs", str(with_limits),
                                        "-progress", "pipe:1", "-y", "result.gif"], file_limit=with_limits)
        if progress is None:
            return None
        frames = [int(line[6:]) for line in progress.splitlines() if line.startswith(b"frame=")]
        output = lease.path / "result.gif"
        size = output.stat().st_size
        if not frames or frames[-1] != len(delays) or size > with_limits:
            raise OSError(tr("GIF 输出超过缓存预算，录制结果未保留"))
        _gif_delays(output, delays)
        self.measured("encode", (monotonic() - start) * 1000)
        return GifResult(lease, sum(delays) / 100, len(delays), used + palette_size + size)

    def run(self, grab):
        """Own the cache lease until it is transferred to a successful preview."""
        lease = result = None
        try:
            next_frame = 0.0
            timestamps = []
            used = 0
            cadence = 1 / self.prefs.gif_fps
            budget = min(self.prefs.cache_size_mib * MIB, MAX_BYTES)
            while True:
                state, timestamp = self._tick(next_frame)
                if state == "cancelled":
                    return None
                if state == "encoding":
                    if not timestamps:
                        raise ValueError(tr("录制尚未采集到任何画面"))
                    result = self._encode(lease, timestamps, timestamp, budget, used)
                    return result
                if lease is None:
                    self.storage.prune("cache", self.prefs)
                    budget -= self.storage.usage("cache", self.prefs).bytes
                    if budget < MIB:
                        raise OSError(tr("GIF 缓存预算不足"))
                    lease = self.storage.create_job(self.prefs)
                start = monotonic()
                pixels = grab()
                captured = monotonic()
                if pixels.shape[0] * pixels.shape[1] > MAX_PIXELS:
                    raise ValueError(tr("GIF 录制选区超过 2,073,600 物理像素"))
                ok, data = cv2.imencode(".png", pixels, [cv2.IMWRITE_PNG_COMPRESSION, 1])
                if not ok:
                    raise RuntimeError(tr("无法写入 GIF 采集帧"))
                used += data.nbytes
                if used > budget // 2:
                    raise OSError(tr("GIF 帧已用尽缓存预算，请降低帧率、缩小选区或增加可用缓存"))
                available_directory(lease.path, reserve=data.nbytes + MIB)
                path = lease.path / f"frame-{len(timestamps):05d}.png"
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                timestamps.append(timestamp)
                self.measured("capture", (captured - start) * 1000)
                self.measured("spool", (monotonic() - captured) * 1000)
                del pixels, data
                next_frame = max(timestamp + .02, (math.floor(timestamp / cadence) + 1) * cadence)
        finally:
            if lease is not None and result is None:
                lease.close()


def ffmpeg_path():
    return shutil.which("ffmpeg")
