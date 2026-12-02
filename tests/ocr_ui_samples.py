"""Render actual Qt OCR settings and a Tesseract result on synthetic content."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kurocapture.i18n import set_language
from kurocapture.preferences import Preferences, PreferencesStore
from kurocapture.services.ocr_config import ApiProfile, OcrConfig, OcrConfigStore
from kurocapture.ui.images import image_from_bgr
from kurocapture.ui.ocr_dialog import OcrDialog
from kurocapture.ui.settings import PAGES, SettingsWindow
from experience_ui_samples import save
from ocr_matrix import draw_document

OUT = Path("docs/images")


def main():
    app = QApplication(["kc-ocr-review", "-platform", "offscreen"])
    app.setQuitOnLastWindowClosed(False)
    set_language("zh_CN", app)
    with TemporaryDirectory() as work:
        path = Path(work)
        store = PreferencesStore(path/"settings.json")
        ocr = OcrConfigStore(path/"ocr.json")
        profile = ApiProfile("Demo Vision", "remote", "https://example.test/v1", "demo-vision")
        ocr.save(OcrConfig((profile,), remote_profile=profile.uid))
        window = SettingsWindow(store, ocr)
        window.fill(replace(Preferences(), language="zh_CN", theme="dark", ocr_provider="remote", settings_scale=125))
        window.resize(980, 690)
        window.nav.setCurrentRow(PAGES.index("OCR"))
        window.show()
        save(window, OUT/"v0.1.6a-ocr-settings.png")

        def capture_profile():
            dialog = app.activeModalWidget()
            if dialog is not None:
                save(dialog, OUT/"v0.1.6a-ocr-profile.png")
                dialog.reject()

        QTimer.singleShot(100, capture_profile)
        window.ocr_settings._edit_api(True)
        window.shutdown()
    set_language("en", app)
    sample = draw_document(["KuroCapture OCR", "Accurate text reproduction."], 150, 34, False)
    recognition = OcrDialog(app, image_from_bgr(sample), replace(Preferences(), theme="light", ocr_language="eng"))
    recognition.resize(620, 390)
    recognition.show()
    for _ in range(60):
        QTest.qWait(50)
        if recognition.text.toPlainText().strip():
            break
    assert "KuroCapture" in recognition.text.toPlainText(), (recognition.status.text(), recognition.text.toPlainText())
    save(recognition, OUT/"v0.1.6a-ocr-result.png")
    recognition.shutdown()


if __name__ == "__main__":
    main()
