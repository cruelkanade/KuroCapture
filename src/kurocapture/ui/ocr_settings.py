"""Configure OCR backends and explicitly test them with a synthetic image."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from ..i18n import tr
from ..services.ocr import OcrError
from ..services.ocr_config import ApiProfile
from ..services.ocr_providers import make_engine, safe_key
from .images import bgr_from_image
from .scale import FlowLayout, UiScale
from .theme import apply_theme, current_theme


def approved_network(parent, profile, *, recognition):
    host = profile.base_url
    if profile.kind == "remote":
        template = ("识别将发送合成图像到 {v0}，服务商可能收费。继续？" if recognition else
                    "连接测试将向 {v0} 发送认证信息并查询模型列表。继续？")
    else:
        template = "将连接 {v0}。本地服务仍可能转发数据。继续？"
    dialog = QMessageBox(QMessageBox.Icon.Question, tr("确认接口访问"), tr(template, v0=host),
                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, parent)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setDefaultButton(QMessageBox.StandardButton.No)
    try:
        return dialog.exec() == QMessageBox.StandardButton.Yes
    finally:
        dialog.deleteLater()


def sample_image():
    image = QImage(420, 120, QImage.Format.Format_RGB32)
    image.fill(QColor("#ffffff"))
    with QPainter(image) as painter:
        painter.setPen(QColor("#172638"))
        painter.setFont(QFont("DejaVu Sans", 24))
        painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, "KuroCapture OCR\nSample 123")
    return bgr_from_image(image)


def edit_fields(parent, heading, fields, read, **preferences):
    dialog = QDialog(parent)
    dialog.setWindowTitle(heading)
    form = QFormLayout(dialog)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    for title, widget in fields:
        form.addRow(title, widget)
    feedback = QLabel()
    feedback.setWordWrap(True)
    form.addRow(feedback)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    form.addRow(buttons)
    result = []

    def accept():
        try:
            result.append(read())
        except (ValueError, TypeError):
            feedback.setText(tr("请检查地址、路径和字段格式。远程接口须使用 HTTPS。"))
            return
        dialog.accept()

    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    apply_theme(dialog, current_theme(preferences["theme"], preferences["accent_color"]),
                UiScale(preferences["settings_scale"]))
    dialog.exec()
    dialog.deleteLater()
    return result[0] if result else None


class OcrSettingsPanel(QWidget):
    resolved = Signal(object)
    changed = Signal()

    def __init__(self, store, vault, preferences):
        super().__init__()
        self.store, self.vault, self.preferences = store, vault, preferences
        self.provider = "tesseract"
        self.engine = self.executor = None
        self.busy = False
        self.closed = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        root.addWidget(self.note)
        self.profiles = QComboBox()
        self.profiles.currentIndexChanged.connect(self._select)
        root.addWidget(self.profiles)
        row = QWidget()
        buttons = FlowLayout(row, (0, 0, 0, 0), 6)
        self.new = self._button(buttons, tr("新增接口"), lambda: self._edit_api(False))
        self.edit = self._button(buttons, tr("编辑接口"), lambda: self._edit_api(True))
        self.delete = self._button(buttons, tr("删除接口"), self._delete)
        self.local_edit = self._button(buttons, tr("配置推理环境"), self._edit_local)
        self.probe = self._button(buttons, tr("检查连接或环境"), lambda: self._test(False))
        self.recognize = self._button(buttons, tr("测试合成图片"), lambda: self._test(True))
        self.cancel = self._button(buttons, tr("取消识别"), self._cancel)
        root.addWidget(row)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.status)
        self.resolved.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        self.refresh("tesseract")

    def _button(self, layout, title, action):
        button = QPushButton(title)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def _appearance(self):
        prefs = self.preferences()
        return dict(theme=prefs.theme, accent_color=prefs.accent_color, settings_scale=prefs.settings_scale)

    def refresh(self, provider):
        if provider != self.provider and self.engine:
            self.engine.close(wait=False)
        self.provider = provider
        api = provider in ("local", "remote")
        local = provider in ("external", "rapidocr")
        config = self.store.current
        selected = config.api(provider) if api else None
        self.profiles.blockSignals(True)
        self.profiles.clear()
        if api:
            self.profiles.addItem(tr("选择接口"), "")
            for profile in config.profiles:
                if profile.kind == provider:
                    self.profiles.addItem(profile.name, profile.uid)
            if selected:
                self.profiles.setCurrentIndex(self.profiles.findData(selected.uid))
        self.profiles.blockSignals(False)
        for widget in (self.profiles, self.new, self.edit, self.delete):
            widget.setVisible(api)
        self.local_edit.setVisible(local)
        self.probe.setVisible(api or local)
        self.recognize.setVisible(api or local)
        self.cancel.setVisible(self.busy and (api or local))
        self.note.setVisible(api or local)
        self.status.setVisible(api or local)
        local_config = getattr(config, provider) if local else None
        has_backend = selected is not None or bool(local_config and (local_config.program or local_config.manifest))
        self.note.setText(selected.base_url if selected else
                          (local_config.program or local_config.manifest) if has_backend else tr("尚未配置"))
        if self.store.damaged:
            self.status.setText(tr("OCR 配置读取失败。"))
        for widget in (self.edit, self.delete, self.probe, self.recognize):
            widget.setEnabled(not self.busy and has_backend)
        self.new.setEnabled(not self.busy)
        self.local_edit.setEnabled(not self.busy)
        self.profiles.setEnabled(not self.busy)

    def _save(self, config, *, message=True):
        try:
            self.store.save(config)
        except (OSError, ValueError):
            self.status.setText(tr("无法保存 OCR 配置。"))
            return False
        self.refresh(self.provider)
        self.changed.emit()
        if message:
            self.status.setText(tr("已保存"))
        return True

    def _select(self):
        uid = self.profiles.currentData() or ""
        self._save(replace(self.store.current, **{f"{self.provider}_profile": uid}))

    def _edit_local(self):
        if self.provider not in ("rapidocr", "external"):
            return
        existing = getattr(self.store.current, self.provider)
        names = (("directory", "模型目录"), ("manifest", "模型清单"), ("python", "Python 解释器")) if self.provider == "rapidocr" else (
            ("program", "推理程序"), ("python", "Python 解释器"), ("parameters", "模型参数 JSON"))
        entries = {name: QLineEdit(getattr(existing, name)) for name, _ in names}
        fields = [(tr(label), entries[name]) for name, label in names]
        device = QComboBox()
        if self.provider == "rapidocr":
            for value, label in (("auto", "自动"), ("cpu", "CPU"), ("gpu", "GPU（CUDA）")):
                device.addItem(tr(label), value)
            device.setCurrentIndex(device.findData(existing.device))
            fields.append((tr("推理设备"), device))
        else:
            fields.append(("", QLabel(tr("识别时将运行此程序，请仅授权信任的适配器。"))))

        def read():
            updated = replace(existing, **{key: widget.text().strip() for key, widget in entries.items()})
            if device.count():
                updated = replace(updated, device=device.currentData())
            return updated.validate(self.provider)

        if config := edit_fields(self, tr("配置推理环境"), fields, read, **self._appearance()):
            self._save(replace(self.store.current, **{self.provider: config}))

    def _edit_api(self, existing):
        old = self.store.current.api(self.provider) if existing else None
        title = QLineEdit(old.name if old else "")
        address = QLineEdit(old.base_url if old else "")
        address.setPlaceholderText("http://127.0.0.1:11434/v1" if self.provider == "local" else "https://example.com/v1")
        model = QLineEdit(old.model if old else "")
        timeout = QSpinBox()
        timeout.setRange(1, 60)
        timeout.setValue(old.timeout if old else 20)
        key = QLineEdit()
        key.setEchoMode(QLineEdit.EchoMode.Password)
        key.setPlaceholderText(tr("留空保留现有密钥"))
        clear_key = QCheckBox(tr("清除已保存的密钥"))
        session = QCheckBox(tr("密钥仅用于当前会话"))
        fields = [(tr("配置名称"), title), ("API Base URL", address), (tr("模型名称"), model),
                  (tr("识别超时"), timeout), ("API Key", key), ("", clear_key), ("", session)]
        kind = self.provider

        def read():
            value, clear = safe_key(key.text()), clear_key.isChecked()
            options = {"uid": old.uid} if old and not (value or clear) else {}
            profile = ApiProfile(title.text(), kind, address.text(), model.text(), timeout.value(), **options).validate()
            return profile, value, clear, not session.isChecked()

        result = edit_fields(self, tr("编辑接口") if old else tr("新增接口"), fields, read, **self._appearance())
        if result is None:
            return
        profile, value, clear, persist = result
        replacing_credential = old is not None and old.credential_id != profile.credential_id
        if old is not None and old.base_url != profile.base_url and QMessageBox.question(
                                             self, tr("更改服务地址"), tr("旧密钥不会发送到新地址。确认更改？"),
                                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                             QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        config = self.store.current
        profiles = tuple(p for p in config.profiles if old is None or p.uid != old.uid)+(profile,)
        if self._save(replace(config, profiles=profiles, **{f"{kind}_profile": profile.uid})) and (value or replacing_credential):
            self._credential_task(old if replacing_credential else None, profile, value if not clear else "", persist)

    def _delete(self):
        profile = self.store.current.api(self.provider)
        if profile and QMessageBox.question(self, tr("删除接口"), tr("删除此接口及对应的密钥？")) == QMessageBox.StandardButton.Yes:
            config = self.store.current
            if self._save(replace(config, profiles=tuple(p for p in config.profiles if p.uid != profile.uid),
                                  **{f"{profile.kind}_profile": ""})):
                self._credential_task(profile, None, "", False)

    def _credential_task(self, remove, profile, key, persist):
        def task():
            cleanup_failed = False
            if remove:
                try:
                    self.vault.delete(remove)
                except OcrError:
                    cleanup_failed = True
            if profile and key and not self.vault.set(profile, key, persistent=persist) and not cleanup_failed:
                return tr("密钥仅保存在当前会话。")
            return tr("系统密钥环不可用，无法确认旧密钥已删除。") if cleanup_failed else tr("已保存")

        if self.executor is None:
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr-credentials")
        self._relay(self.executor.submit(task))

    def _test(self, recognize):
        provider = self.provider
        if self.busy:
            return
        config = self.store.current
        if provider in ("local", "remote"):
            profile = config.api(provider)
            if profile is None or not approved_network(self, profile, recognition=recognize):
                return
        try:
            self.engine = make_engine(provider, self.preferences(), config, self.vault)
            future = self.engine.recognize(sample_image()) if recognize else self.engine.probe()
        except (OcrError, ValueError) as error:
            self.status.setText(str(error))
            return
        self._relay(future)

    def _relay(self, future):
        self.busy = True
        self.refresh(self.provider)
        self.status.setText(tr("正在检查…"))

        def complete(done):
            try:
                self.resolved.emit(done)
            except RuntimeError:
                pass

        future.add_done_callback(complete)

    def _cancel(self):
        if self.engine:
            self.engine.cancel()

    def _finish(self, done):
        if self.closed:
            return
        try:
            result = done.result()
            if isinstance(result, str):
                text = result
            elif hasattr(result, "text"):
                text = (tr("合成图片识别完成 · {v0:.0f} ms", v0=result.elapsed_ms)+"\n"+result.text
                        if result.text.strip() else tr("接口响应正常，但没有识别到文字。"))
            elif "model_listed" in result:
                text = (tr("接口可访问，模型已列出。图像能力请用识别测试确认。") if result["model_listed"] else
                        tr("接口可访问，但模型未出现在列表中。"))
            elif "device" in result:
                text = tr("模型可加载 · {v0}", v0=result["device"])
            else:
                text = tr("推理协议可用。")
        except OcrError as error:
            text = str(error)
        except (ValueError, TypeError):
            text = tr("检查失败，请核对 OCR 配置。")
        if self.engine:
            self.engine.close(wait=False)
            self.engine = None
        self.busy = False
        self.refresh(self.provider)
        self.status.setText(text)

    def shutdown(self, *, wait=False):
        self.closed = True
        if self.engine:
            self.engine.close(wait=wait)
        if self.executor:
            self.executor.shutdown(wait=wait, cancel_futures=True)
