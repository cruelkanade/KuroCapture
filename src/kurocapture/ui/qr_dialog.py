"""Display and copy decoded text without following it."""

from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from ..i18n import tr
from ..services.qr import MAX_PIXELS, MAX_SIDE, decode_qr
from .images import bgr_from_image
from .theme import style_widget


class QrDialog(QDialog):
    settled = Signal(object)

    def __init__(self, app, image):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setProperty("restoreAfterCapture", True)
        self.setWindowTitle(tr("离线二维码"))
        self.resize(490, 260)
        self._closed = False
        style_widget(self)
        layout = QVBoxLayout(self)
        self.message = QLabel(tr("正在本机识别…"))
        layout.addWidget(self.message)
        self.text = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.text)
        button = QPushButton(tr("复制识别内容"))
        button.setEnabled(False)
        button.clicked.connect(lambda: app.clipboard().setText(
            self.text.textCursor().selection().toPlainText() or self.text.toPlainText()))
        self.text.textChanged.connect(lambda: button.setEnabled(bool(self.text.toPlainText())))
        layout.addWidget(button)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="qr")
        self.finished.connect(self._stop)
        self.settled.connect(self._receive, Qt.ConnectionType.QueuedConnection)
        copy = QImage(image)

        def decode():
            if max(copy.width(), copy.height()) > MAX_SIDE or copy.width()*copy.height() > MAX_PIXELS:
                raise ValueError(tr("二维码识别区域过大，请缩小选区"))
            return decode_qr(bgr_from_image(copy))

        def ready(future):
            try:
                self.settled.emit(future)
            except RuntimeError:
                pass

        self._worker.submit(decode).add_done_callback(ready)

    @Slot(object)
    def _receive(self, future):
        if self._closed:
            return
        try:
            result = future.result()
            self.text.setPlainText("\n\n".join(result))
            self.message.setText(tr("识别到 {v0} 项", v0=len(result)) if result else tr("未识别到二维码"))
        except ValueError as error:
            self.message.setText(str(error))

    def _stop(self):
        self._closed = True
        self.text.clear()
        self._worker.shutdown(wait=False, cancel_futures=True)

    def shutdown(self):
        self.close()
        self._worker.shutdown(cancel_futures=True)
