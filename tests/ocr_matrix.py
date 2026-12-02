"""Measure real OCR against a deterministic, private-data-free document set."""

import argparse
import json
from pathlib import Path
import resource
import subprocess
import sys
from time import perf_counter

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication

from kurocapture.preferences import Preferences
from kurocapture.services.ocr import TesseractEngine
from kurocapture.services.ocr_config import OcrConfig, LocalOcrConfig
from kurocapture.services.ocr_providers import make_engine
from kurocapture.ui.images import bgr_from_image


def edit_distance(a, b):
    row = list(range(len(b)+1))
    for i, first in enumerate(a, 1):
        next_row = [i]
        for j, second in enumerate(b, 1):
            next_row.append(min(row[j]+1, next_row[-1]+1, row[j-1]+(first != second)))
        row = next_row
    return row[-1]


def draw_document(lines, height, size, dark):
    image = QImage(840, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#18212a" if dark else "#ffffff"))
    with QPainter(image) as painter:
        painter.setPen(QColor("#f5f8fa" if dark else "#18212a"))
        font = QFont("Noto Sans CJK SC")
        font.setPixelSize(size)
        painter.setFont(font)
        y = 16
        for line in lines:
            painter.drawText(QRect(24, y, image.width()-48, size+14), Qt.AlignmentFlag.AlignLeft |
                             Qt.AlignmentFlag.AlignVCenter, line)
            y += size+13
    return bgr_from_image(image)


def dataset():
    return (
        ("english", ("eng",), ["KuroCapture OCR", "Accurate text reproduction."], 150, 34, False),
        ("simplified", ("chi_sim",), ["中文测试：原文字和标点。", "逐行识别截图内容。"], 150, 34, False),
        ("traditional", ("chi_tra",), ["繁體中文：文字辨識。", "逐行保留原始文字。"], 150, 34, False),
        ("japanese", ("jpn",), ["日本語の文章です。", "画像の文字を読みます。"], 150, 34, False),
        ("mixed", ("chi_sim", "eng"), ["数据 Capture 123", "原始文字 Text"], 150, 33, False),
        ("dark-small", ("eng",), ["Small type on a dark background.", "Sample version 1.25"], 105, 16, True),
        ("paper", ("eng",), ["1. Experimental method", "Each input is captured at its native resolution.",
                               "The mean error and runtime are reported."], 220, 25, False),
        ("table", ("eng",), ["Sample     Observations     Mean", "Quartz     12               2.4",
                               "Cobalt     19               3.8"], 190, 25, False),
        ("formula", ("eng",), ["E = mc²", "x² + y² = r²"], 150, 34, False),
        ("long", ("eng",), [f"Section {i+1:02d}: Controlled text for a long image." for i in range(25)],
         1100, 27, False),
    )


def measure(engine, external):
    installed = TesseractEngine()
    try:
        languages_available = installed.available_languages().result(timeout=17)
    finally:
        installed.close()
    report = []
    for case, languages, lines, height, size, dark in dataset():
        if not set(languages) <= languages_available or external and languages != ("eng",):
            report.append({"case": case, "missing_or_disabled": list(languages)})
            continue
        image = draw_document(lines, height, size, dark)
        target = "".join("".join(lines).split())
        for mode in ("fast",) if external else ("fast", "enhanced"):
            runs, metrics = [], None
            before = resource.getrusage(resource.RUSAGE_CHILDREN)
            for _ in range(3):
                result = engine.recognize(image, languages=languages, mode=mode).result(timeout=42)
                normalized = "".join(result.text.split())
                metrics = edit_distance(target, normalized) / len(target)
                runs.append(result.elapsed_ms)
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            cpu_seconds = after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime
            report.append({"case": case, "mode": mode, "size": list(image.shape[:2][::-1]),
                           "cer": round(metrics*100, 2), "first_ms": round(runs[0], 1),
                           "repeat_ms": round(sum(runs[1:])/2, 1),
                           "child_cpu_percent": round(cpu_seconds*100000/sum(runs), 1),
                           "child_peak_rss_kib": after.ru_maxrss, "reported_load_ms": result.load_ms})
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--external", action="store_true")
    args = parser.parse_args()
    app = QApplication(["ocr-matrix", "-platform", "offscreen"])
    options = dict(ocr_timeout=40)
    prefs = Preferences(**options)
    if args.external:
        adapter = Path(__file__).resolve().parents[1]/"examples/ocr_adapter.py"
        config = OcrConfig(external=LocalOcrConfig(program=str(adapter), python=sys.executable))
        provider = make_engine("external", prefs, config)
    else:
        provider = TesseractEngine(timeout=40)
    try:
        print(json.dumps(measure(provider, args.external), ensure_ascii=False))
    finally:
        provider.close()
