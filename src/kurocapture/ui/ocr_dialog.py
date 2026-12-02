"""Show editable OCR results without coupling the capture editor to any provider."""

from time import perf_counter

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from ..i18n import tr
from ..preferences import Preferences
from ..services.ocr import MAX_PIXELS, MAX_SIDE, OcrCancelled, OcrError, TesseractEngine
from ..services.ocr_config import OcrConfig, PROVIDERS
from ..services.ocr_providers import make_engine
from .images import bgr_from_image
from .ocr_settings import approved_network
from .scale import FlowLayout, UiScale
from .theme import apply_theme, current_theme

LANGUAGE_CHOICES = (
    ("简体中文＋英文", ("chi_sim", "eng")), ("繁体中文＋英文", ("chi_tra", "eng")),
    ("英文", ("eng",)), ("简体中文", ("chi_sim",)), ("繁体中文", ("chi_tra",)),
    ("日文", ("jpn",)), ("意大利文", ("ita",)),
)


class OcrDialog(QDialog):
    settled = Signal(int, str, object)
    measured = Signal(float)

    def __init__(self, app, image, preferences=None, config=None, vault=None):
        super().__init__()
        self.setWindowTitle(tr("文字识别"))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setProperty("restoreAfterCapture", True)
        self.resize(550, 365)
        self._app, self._image, self.vault = app, image, vault
        self.preferences = preferences or Preferences()
        self.config = getattr(config, "current", config) or OcrConfig()
        self._default_timeout = preferences is not None
        self._engine = None
        self._pending = False
        self._closing = False
        self._cancel_requested = False
        self._epoch = 0
        self.finished.connect(self._stop)
        self.settled.connect(self._done, Qt.ConnectionType.QueuedConnection)
        layout = QVBoxLayout(self)
        self.providers = QComboBox()
        for code, label in PROVIDERS.items():
            self.providers.addItem(tr(label), code)
        self.providers.setCurrentIndex(max(0, self.providers.findData(self.preferences.ocr_provider)))
        layout.addWidget(self.providers)
        self.profiles = QComboBox()
        layout.addWidget(self.profiles)
        row = QWidget()
        scale = UiScale(self.preferences.settings_scale)
        options = FlowLayout(row, (0, 0, 0, 0), scale.px(6))
        self.languages = QComboBox()
        self.enhance = QCheckBox(tr("增强"))
        self.enhance.setChecked(self.preferences.ocr_mode == "enhanced")
        self.recognize = QPushButton(tr("识别"))
        self.recognize.clicked.connect(self._start)
        self.cancel_job = QPushButton(tr("取消识别"))
        self.cancel_job.setEnabled(False)
        self.cancel_job.clicked.connect(self._cancel)
        for widget in (self.languages, self.enhance, self.recognize, self.cancel_job):
            options.addWidget(widget)
        layout.addWidget(row)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText(tr("识别结果可选择、编辑和复制"))
        layout.addWidget(self.text)
        self.copy_text = QPushButton(tr("复制文字"))
        self.copy_text.setEnabled(False)
        self.copy_text.clicked.connect(self._copy)
        self.text.textChanged.connect(lambda: self.copy_text.setEnabled(bool(self.text.toPlainText())))
        layout.addWidget(self.copy_text)
        self.providers.currentIndexChanged.connect(self._select_provider)
        self.profiles.currentIndexChanged.connect(self._prepare_engine)
        apply_theme(self, current_theme(self.preferences.theme, self.preferences.accent_color), scale)
        self._select_provider(autostart=True)

    def _select_provider(self, _index=None, *, autostart=False):
        provider = self.providers.currentData()
        is_api = provider in ("local", "remote")
        self.profiles.blockSignals(True)
        self.profiles.clear()
        if is_api:
            self.profiles.addItem(tr("选择接口"), "")
            for profile in self.config.profiles:
                if profile.kind == provider:
                    self.profiles.addItem(profile.name, profile.uid)
            selected = self.config.api(provider)
            if selected:
                self.profiles.setCurrentIndex(self.profiles.findData(selected.uid))
        self.profiles.blockSignals(False)
        self.profiles.setVisible(is_api)
        self.languages.setVisible(provider == "tesseract")
        self.enhance.setVisible(provider == "tesseract")
        self._prepare_engine(autostart=autostart)

    def _prepare_engine(self, _index=None, *, autostart=False):
        self._epoch += 1
        self.languages.clear()
        self.recognize.setEnabled(False)
        if self._engine:
            self._engine.close(wait=False)
            self._engine = None
        provider = self.providers.currentData()
        try:
            if provider == "tesseract":
                self._engine = (TesseractEngine(timeout=self.preferences.ocr_timeout) if self._default_timeout
                                else TesseractEngine())
                self.status.setText(tr("正在检查本地语言包…"))
                self._relay("initial" if autostart else "languages", self._engine.available_languages())
            else:
                self._engine = make_engine(provider, self.preferences, self.config, self.vault,
                                           self.profiles.currentData())
                self.status.setText("")
                self.recognize.setEnabled(True)
        except (OcrError, ValueError) as error:
            self.status.setText(str(error))

    def _relay(self, kind, future):
        epoch = self._epoch

        def finished(done):
            try:
                self.settled.emit(epoch, kind, done)
            except RuntimeError:
                pass

        future.add_done_callback(finished)

    def _cancel(self):
        if self._engine is None:
            return
        self._cancel_requested = True
        self._engine.cancel()
        self.cancel_job.setEnabled(False)
        self.status.setText(tr("正在取消…"))

    def _start(self):
        provider = self.providers.currentData()
        if self._pending or self._engine is None or provider == "tesseract" and self.languages.currentIndex() < 0:
            return
        if provider in ("local", "remote") and not approved_network(self, self._engine.config, recognition=True):
            return
        started = perf_counter()
        image = self._image
        if max(image.width(), image.height()) > MAX_SIDE or image.width() * image.height() > MAX_PIXELS:
            self.status.setText(tr("选区超过 OCR 像素上限，请缩小选区"))
            return
        try:
            future = self._engine.recognize(bgr_from_image(image),
                                            languages=self.languages.currentData() or (),
                                            mode="enhanced" if self.enhance.isChecked() else "fast")
        except (OcrError, ValueError) as error:
            self.status.setText(str(error))
            return
        self.text.clear()
        self._started = started
        self._cancel_requested = False
        self._pending = True
        self.cancel_job.setEnabled(True)
        for widget in (self.recognize, self.providers, self.profiles):
            widget.setEnabled(False)
        self.status.setText(tr("正在识别…"))
        self._relay("recognize", future)

    @Slot(int, str, object)
    def _done(self, epoch, kind, future):
        if self._closing or epoch != self._epoch:
            return
        try:
            result = future.result()
            if self._cancel_requested:
                raise OcrCancelled(tr("OCR 已取消"))
        except OcrCancelled:
            self.status.setText(tr("已取消识别"))
        except (OcrError, ValueError) as error:
            self.status.setText(str(error))
        else:
            if kind in ("languages", "initial"):
                self._show_languages(result, kind == "initial")
                return
            self.text.setPlainText(result.text)
            self.status.setText(tr("完成 · {v0:.0f} ms", v0=result.elapsed_ms) if result.text.strip() else
                                tr("没有识别到文字"))
            self.measured.emit((perf_counter() - self._started) * 1000)
        self._pending = False
        self._cancel_requested = False
        self.cancel_job.setEnabled(False)
        self.recognize.setEnabled(self.providers.currentData() != "tesseract" or self.languages.count() > 0)
        self.providers.setEnabled(True)
        self.profiles.setEnabled(True)

    def _show_languages(self, result, autostart):
        for label, choice in LANGUAGE_CHOICES:
            if set(choice) <= result:
                self.languages.addItem(tr(label), choice)
        if not self.languages.count():
            self.status.setText(tr("没有可用的 Tesseract 语言包"))
            return
        self.recognize.setEnabled(True)
        self.status.setText("")
        if self.preferences.ocr_language != "auto":
            choice = tuple(self.preferences.ocr_language.split("+"))
            index = next((i for i in range(self.languages.count())
                          if tuple(self.languages.itemData(i)) == choice), -1)
            if index < 0:
                self.status.setText(tr("默认语言包未安装，请选择可用语言"))
                return
            self.languages.setCurrentIndex(index)
        if autostart:
            self._start()

    def _copy(self):
        cursor = self.text.textCursor()
        self._app.clipboard().setText(cursor.selection().toPlainText()
                                      if cursor.hasSelection() else self.text.toPlainText())

    def _stop(self):
        self._closing = True
        self._image = None
        self.text.clear()
        if self._engine:
            self._engine.close(wait=False)

    def shutdown(self):
        self.close()
        if self._engine:
            self._engine.close()
