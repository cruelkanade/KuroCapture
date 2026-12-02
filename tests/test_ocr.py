import os
import re
import shutil
import sys
from pathlib import Path
from statistics import mean

import numpy as np
import pytest
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter

from kurocapture.geometry import PixelRect
from kurocapture.services.ocr import OcrError, OcrTimeout, TesseractEngine


def _image(text, family, size, dark):
    line_height = round(size * 1.65)
    lines = text.split("\n")
    image = QImage(max(len(line) for line in lines) * size + 38,
                   len(lines) * line_height + 36, QImage.Format.Format_BGR888)
    image.fill(QColor("#191c20" if dark else "#ffffff"))
    painter = QPainter(image)
    font = QFont(family)
    font.setPixelSize(size)
    painter.setFont(font)
    painter.setPen(QColor("#f8f8f8" if dark else "#101010"))
    for i, line in enumerate(lines):
        painter.drawText(16, 16 + size + i * line_height, line)
    painter.end()
    return np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())[
        :, :image.width() * 3
    ].reshape(image.height(), image.width(), 3).copy()


def _error_rate(expected, actual):
    row = list(range(len(actual) + 1))
    for i, a in enumerate(expected, 1):
        new_row = [i]
        for j, b in enumerate(actual, 1):
            new_row.append(min(row[j] + 1, new_row[-1] + 1, row[j - 1] + (a != b)))
        row = new_row
    return row[-1] / len(expected)


def _words(text):
    return re.findall(r"[a-z]+(?:'[a-z]+)?", text.lower(), flags=re.ASCII)


@pytest.mark.parametrize(("name", "text", "languages", "font", "size", "dark", "psm"), [
    ("english", "The quick brown fox.\n\nPixel bounds are exact.", ("eng",), "DejaVu Sans", 32, False, 3),
    ("simplified", "简体中文识别。\n截图保留原始像素。", ("chi_sim",), "Noto Sans CJK SC", 40, False, 6),
    ("traditional", "繁體中文辨識。\n截圖保留原始像素。", ("chi_tra",), "Noto Sans CJK TC", 40, False, 6),
    ("mixed", "中文测试 Screen capture.\nEnglish and 中文。", ("chi_sim", "eng"), "Noto Sans CJK SC", 36, False, 6),
    ("dark", "Dark background.\nWhite text stays readable.", ("eng",), "DejaVu Sans", 25, True, 6),
    ("small", "Small text, exact pixels!\nA second line of text.", ("eng",), "DejaVu Sans", 11, False, 6),
])
def test_synthetic_text_quality(qt_app, name, text, languages, font, size, dark, psm):
    if not shutil.which("tesseract"):
        pytest.skip("Tesseract is not installed")
    if font not in QFontDatabase.families():
        pytest.skip(f"Missing test font: {font}")
    sample = _image(text, font, size, dark)
    original = sample.copy()
    repeat = int(os.environ.get("KUROCAPTURE_OCR_REPEAT", "1"))
    with TesseractEngine() as engine:
        missing = set(languages) - engine.available_languages().result(timeout=6)
        if missing:
            pytest.skip(f"Missing OCR languages: {sorted(missing)}")
        for mode in ("fast", "enhanced"):
            results = [engine.recognize(sample, languages=languages, mode=mode, psm=psm).result(timeout=16)
                       for _ in range(repeat)]
            for result in results:
                root = PixelRect(0, 0, sample.shape[1], sample.shape[0])
                assert result.words and 0 <= result.confidence <= 100
                assert all(root.contains(word.bounds) for word in result.words)
                assert "\n" in result.text and result.elapsed_ms > 0
                if name == "english":
                    assert "\n\n" in result.text and "." in result.text
            cer = mean(_error_rate(text, r.text.rstrip("\n")) for r in results)
            expected_words = _words(text)
            wer = (f"{mean(_error_rate(expected_words, _words(r.text)) for r in results):.3f}"
                   if expected_words else "n/a")
            print(f"OCR {name} {mode} n={repeat} CER={cer:.3f} WER={wer} "
                  f"mean_ms={mean(r.elapsed_ms for r in results):.1f} "
                  f"mean_confidence={mean(r.confidence for r in results):.1f}")
            assert cer <= 0.30
    np.testing.assert_array_equal(sample, original)


@pytest.fixture
def fake_tesseract(tmp_path):
    path = tmp_path / "fake_tesseract"
    path.write_text(f"#!{sys.executable}\n" + r"""
import os, sys, time
from pathlib import Path
args = sys.argv[1:]
if args == ["--list-langs"]:
    print("List of available languages (1):\neng")
    sys.exit(0)
assert args[:2] == ["stdin", "stdout"]
assert sys.stdin.buffer.read().startswith(b"\x89PNG")
if "7" in args:
    Path(__file__).with_suffix(".pid").write_text(str(os.getpid()))
    time.sleep(20)
if "11" in args:
    print("synthetic process failure", file=sys.stderr)
    sys.exit(4)
if args[-1] == "txt":
    result = "\f" if "3" in args else "Hello,  world!\n\nNext line.\n\f"
    sys.stdout.write(result)
else:
    print("level\tleft\ttop\twidth\theight\tconf\ttext")
    print("5\t3\t5\t11\t9\t92.5\tHello,")
""", encoding="utf-8")
    path.chmod(0o700)
    return path


def test_ocr_preserves_raw_txt_and_maps_word_edges(fake_tesseract):
    source = np.full((30, 40, 3), 255, np.uint8)
    with TesseractEngine(str(fake_tesseract)) as engine:
        result = engine.recognize(source, mode="enhanced", psm=6).result(timeout=4)
        assert result.text == "Hello,  world!\n\nNext line.\n"
        assert result.words[0].bounds == PixelRect(1, 2, 7, 7)
        assert result.words[0].text == "Hello,"
        assert result.confidence == 92.5
        empty_result = engine.recognize(source, psm=3).result(timeout=4)
        assert not empty_result.text and not empty_result.words and empty_result.confidence is None


def test_missing_language_exception_timeout_and_worker_reuse(fake_tesseract):
    source = np.full((30, 40, 3), 255, np.uint8)
    with TesseractEngine(str(fake_tesseract), timeout=1.0) as engine:
        assert engine.available_languages().result(timeout=3) == {"eng"}
        with pytest.raises(OcrError, match="ita"):
            engine.recognize(source, languages=("eng", "ita")).result(timeout=3)
        with pytest.raises(OcrError, match="synthetic process failure"):
            engine.recognize(source, psm=11).result(timeout=3)
        pending = engine.recognize(source, psm=7)
        assert not pending.done()
        with pytest.raises(OcrError, match="正在处理"):
            engine.recognize(source)
        with pytest.raises(OcrTimeout):
            pending.result(timeout=3)
        pid = int(fake_tesseract.with_suffix(".pid").read_text())
        assert not Path(f"/proc/{pid}").exists()
        assert engine.recognize(source, psm=6).result(timeout=3).words


def test_real_ocr_blank_frame_has_no_results():
    if not shutil.which("tesseract"):
        pytest.skip("Tesseract is not installed")
    blank = np.full((100, 160, 3), 255, np.uint8)
    with TesseractEngine() as engine:
        if "eng" not in engine.available_languages().result(timeout=6):
            pytest.skip("Missing English Tesseract data")
        for mode in ("fast", "enhanced"):
            result = engine.recognize(blank, mode=mode).result(timeout=16)
            assert not result.text.strip() and not result.words and result.confidence is None


@pytest.mark.parametrize("image", [
    np.empty((0, 8, 3), np.uint8), np.empty((4, 4), np.uint8),
    np.empty((4, 4, 3), np.float32), np.empty((1, 8193, 3), np.uint8),
    np.broadcast_to(np.zeros((1, 1, 3), np.uint8), (3000, 3000, 3)),
])
def test_rejects_bad_images_without_ocr(image):
    with TesseractEngine() as engine:
        with pytest.raises(OcrError):
            engine.recognize(image)


def test_missing_executable_is_reported(tmp_path):
    with TesseractEngine(str(tmp_path / "missing")) as engine:
        with pytest.raises(OcrError, match="无法启动"):
            engine.available_languages().result(timeout=3)


def test_cancel_reaps_active_tesseract_and_allows_restart(fake_tesseract):
    from time import monotonic, sleep

    from kurocapture.services.ocr import OcrCancelled

    source = np.full((30, 40, 3), 255, np.uint8)
    with TesseractEngine(str(fake_tesseract), timeout=5) as engine:
        pending = engine.recognize(source, psm=7)
        marker = fake_tesseract.with_suffix(".pid")
        limit = monotonic() + 2
        while not marker.exists() and monotonic() < limit:
            sleep(0.01)
        pid = int(marker.read_text())
        engine.cancel()
        with pytest.raises(OcrCancelled):
            pending.result(timeout=2)
        assert not Path(f"/proc/{pid}").exists()
        assert engine.recognize(source, psm=6).result(timeout=3).words
