"""Local OCR with asynchronous, bounded image jobs."""

import csv
import os
import subprocess
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from math import isfinite, sqrt
from selectors import DefaultSelector, EVENT_READ, EVENT_WRITE
import signal
from threading import BoundedSemaphore, Event
from time import perf_counter
from typing import Literal, Protocol, TypeVar

import cv2
import numpy as np

from ..i18n import tr
from ..geometry import PixelRect

OcrMode = Literal["fast", "enhanced"]
LANGUAGES = frozenset({"eng", "chi_sim", "chi_tra", "jpn", "ita"})
MAX_PIXELS = 8_000_000
MAX_SIDE = 8192
MAX_REQUEST = 34 * 1024**2
MAX_RESPONSE = 2 * 1024**2
T = TypeVar("T")


class OcrError(RuntimeError):
    """The OCR request could not be completed."""


class OcrTimeout(OcrError):
    """The OCR deadline expired."""


class OcrCancelled(OcrError):
    """The active local job was cancelled."""


def communicate_ocr(command, payload, deadline, stop, *, env=None, keep_diagnostic=False):
    """Bound child pipes and reap its process group on success, failure and cancellation."""
    if len(payload) > MAX_REQUEST:
        raise OcrError(tr("OCR 请求超过容量上限"))

    def remaining():
        if stop.is_set():
            raise OcrCancelled(tr("OCR 已取消"))
        seconds = deadline - perf_counter()
        if seconds <= 0:
            raise OcrTimeout(tr("OCR 请求超时"))
        return seconds

    remaining()
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE if keep_diagnostic else subprocess.DEVNULL,
                          start_new_session=True, env=env) as process:
        sent = 0
        output, diagnostic = bytearray(), bytearray()
        try:
            with DefaultSelector() as selector:
                for pipe, mode in ((process.stdin, EVENT_WRITE), (process.stdout, EVENT_READ),
                                   (process.stderr, EVENT_READ)):
                    if pipe is not None:
                        os.set_blocking(pipe.fileno(), False)
                        selector.register(pipe, mode)
                while selector.get_map() or process.poll() is None:
                    for key, mode in selector.select(min(remaining(), .05)):
                        pipe = key.fileobj
                        try:
                            if mode == EVENT_WRITE:
                                sent += os.write(pipe.fileno(), payload[sent:sent+65536])
                                if sent < len(payload):
                                    continue
                            else:
                                chunk = os.read(pipe.fileno(), 65536)
                                if chunk and pipe is process.stderr:
                                    diagnostic[:] = (diagnostic + chunk)[-500:]
                                elif chunk:
                                    if len(output) + len(chunk) > MAX_RESPONSE:
                                        raise OcrError(tr("识别响应超过容量上限。"))
                                    output.extend(chunk)
                                if chunk:
                                    continue
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            pass
                        selector.unregister(pipe)
                        pipe.close()
            return process.returncode, bytes(output), bytes(diagnostic)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@dataclass(frozen=True)
class OcrWord:
    text: str
    bounds: PixelRect
    confidence: float


@dataclass(frozen=True)
class OcrResult:
    text: str
    words: tuple[OcrWord, ...]
    confidence: float | None
    elapsed_ms: float
    load_ms: float | None = None
    provider: str = "tesseract"


class OcrEngine(Protocol):
    """A GUI-independent asynchronous OCR interface."""

    def available_languages(self) -> Future[frozenset[str]]: ...

    def probe(self) -> Future: ...

    def recognize(
        self, image: np.ndarray, *, languages: tuple[str, ...] = ("eng",),
        mode: OcrMode = "fast", psm: int = 3,
    ) -> Future[OcrResult]: ...

    def close(self, *, wait: bool = True) -> None: ...

    def cancel(self) -> None: ...


def _validate_image(image: np.ndarray) -> None:
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or (
        image.ndim != 3 or image.shape[2] != 3
    ):
        raise OcrError(tr("OCR 输入必须是 BGR uint8 图像"))
    height, width = image.shape[:2]
    if not width or not height:
        raise OcrError(tr("OCR 图像为空"))
    if max(height, width) > MAX_SIDE or height * width > MAX_PIXELS:
        raise OcrError(tr("OCR 输入超出尺寸或像素上限"))


def _enhance(image: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    scale = min(2., sqrt(MAX_PIXELS / (h * w)), MAX_SIDE / max(h, w))
    if scale > 1:
        gray = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    border = np.concatenate((binary[0], binary[-1], binary[:, 0], binary[:, -1]))
    return cv2.bitwise_not(binary) if border.mean() < 127.5 else binary


def _words_from_tsv(
    payload: bytes, original: tuple[int, int], processed: tuple[int, int]
) -> tuple[OcrWord, ...]:
    reader = csv.DictReader(_decode_output(payload).splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE)
    required = {"level", "left", "top", "width", "height", "conf", "text"}
    if not reader.fieldnames or not required.issubset(reader.fieldnames):
        raise OcrError(tr("Tesseract 返回的 TSV 格式无效"))
    src_h, src_w = original
    dst_h, dst_w = processed
    words = []
    try:
        for row in reader:
            if row["level"] != "5" or not row["text"]:
                continue
            x, y = int(row["left"]), int(row["top"])
            right, bottom = x + int(row["width"]), y + int(row["height"])
            confidence = float(row["conf"])
            if not (0 <= x < right <= dst_w and 0 <= y < bottom <= dst_h and 0 <= confidence <= 100):
                raise ValueError("Invalid Tesseract word bounds or confidence")
            bounds = PixelRect(x * src_w // dst_w, y * src_h // dst_h,
                               -(-right * src_w // dst_w), -(-bottom * src_h // dst_h))
            words.append(OcrWord(row["text"], bounds, confidence))
    except (ValueError, TypeError) as exc:
        raise OcrError(tr("Tesseract 返回的文字边界或置信度无效")) from exc
    return tuple(words)


def _decode_output(payload: bytes) -> str:
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OcrError(tr("Tesseract 输出不是有效的 UTF-8")) from exc


class AsyncOcrEngine:
    """Run at most one OCR job per engine on its dedicated worker."""

    def __init__(self, timeout: float = 15.0) -> None:
        if not isfinite(timeout) or not 0 < timeout <= 60:
            raise OcrError(tr("OCR 超时限值须在 0 到 60 秒之间"))
        self._timeout = timeout
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kurocapture-ocr")
        self._slot = BoundedSemaphore(1)
        self._stop = Event()

    def _submit(
        self, task: Callable[..., T], *args: object, image: np.ndarray | None = None
    ) -> Future[T]:
        if not self._slot.acquire(blocking=False):
            raise OcrError(tr("OCR 引擎正在处理任务"))
        self._stop.clear()

        def run() -> T:
            try:
                return task(*args)
            finally:
                self._slot.release()

        try:
            if image is not None:
                # The worker owns a stable copy even if the caller edits its image.
                args = (image.copy(order="C"), *args)
            future = self._executor.submit(run)
        except BaseException:
            self._slot.release()
            raise

        def release_if_cancelled(completed: Future[T]) -> None:
            if completed.cancelled():
                self._slot.release()

        future.add_done_callback(release_if_cancelled)
        return future

    def cancel(self) -> None:
        self._stop.set()

    def close(self, *, wait: bool = True) -> None:
        self.cancel()
        self._executor.shutdown(wait=wait, cancel_futures=True)


class TesseractEngine(AsyncOcrEngine):
    def __init__(self, executable: str = "tesseract", timeout: float = 15.0) -> None:
        super().__init__(timeout)
        self._executable = executable
        self._languages: frozenset[str] | None = None

    def probe(self):
        return self.available_languages()

    def available_languages(self) -> Future[frozenset[str]]:
        return self._submit(self._detect_languages, perf_counter() + self._timeout)

    def recognize(
        self, image: np.ndarray, *, languages: tuple[str, ...] = ("eng",),
        mode: OcrMode = "fast", psm: int = 3,
    ) -> Future[OcrResult]:
        _validate_image(image)
        if not languages or any(lang not in LANGUAGES for lang in languages):
            raise OcrError(tr("OCR 语言参数无效"))
        if mode not in ("fast", "enhanced") or type(psm) is not int or psm not in (3, 6, 7, 11):
            raise OcrError(tr("OCR 模式或页面分割参数无效"))
        return self._submit(self._recognize, tuple(languages), mode, psm, image=image)

    def _run(self, args: list[str], deadline: float, payload: bytes | None = None) -> bytes:
        try:
            code, stdout, stderr = communicate_ocr([self._executable, *args], memoryview(payload or b""),
                                                  deadline, self._stop, keep_diagnostic=True,
                                                  env={**os.environ, "OMP_THREAD_LIMIT": "1"})
        except OSError as exc:
            raise OcrError(tr("无法启动 Tesseract：{v0}", v0=exc)) from exc
        if code:
            detail = stderr.decode("utf-8", errors="replace").strip()
            raise OcrError(tr("Tesseract 退出码 {v0}：{v1}", v0=code, v1=detail))
        return stdout

    def _detect_languages(self, deadline: float) -> frozenset[str]:
        if self._languages is None:
            stdout = self._run(["--list-langs"], deadline)
            self._languages = frozenset(_decode_output(stdout).splitlines()[1:])
        return self._languages

    def _recognize(
        self, image: np.ndarray, languages: tuple[str, ...], mode: OcrMode, psm: int
    ) -> OcrResult:
        start = perf_counter()
        deadline = start + self._timeout
        missing = set(languages) - self._detect_languages(deadline)
        if missing:
            raise OcrError(tr("缺少 Tesseract 语言包：") + ", ".join(sorted(missing)))
        try:
            data = _enhance(image) if mode == "enhanced" else image
            ok, png = cv2.imencode(".png", data, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        except cv2.error as exc:
            raise OcrError(tr("OCR 图像预处理或编码失败")) from exc
        if not ok:
            raise OcrError(tr("OCR 图像编码失败"))
        payload = png.tobytes()
        args = ["stdin", "stdout", "-l", "+".join(languages), "--psm", str(psm)]
        # Separate renderers preserve the TXT layout without ambiguous stream framing.
        text = _decode_output(self._run([*args, "txt"], deadline, payload)).removesuffix("\f")
        words = ()
        if text.strip():
            words = _words_from_tsv(self._run([*args, "tsv"], deadline, payload),
                                    image.shape[:2], data.shape[:2])
        confidence = sum(w.confidence for w in words) / len(words) if words else None
        return OcrResult(text, words, confidence, (perf_counter() - start) * 1000)

    def __enter__(self) -> "TesseractEngine":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
