"""Place GIF controls outside the recording and preview the finished file."""

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QMovie
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..i18n import tr
from .scale import FlowLayout
from .scroll import RegionPanel
from .theme import style_widget


class GifPanel(RegionPanel):
    def __init__(self, region, job, scale=100):
        super().__init__(region, tr("录制 GIF"), scale)
        self._job = job
        self.setObjectName("gifPanel")
        px = self._ui_scale.px
        root = QVBoxLayout(self)
        root.setContentsMargins(px(12), px(8), px(12), px(8))
        self.status = QLabel()
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        controls = QWidget()
        row = FlowLayout(controls, (0, 0, 0, 0), px(4))
        self.buttons = {}
        for action, label in (("start", tr("开始")), ("pause", tr("暂停")), ("resume", tr("继续")),
                              ("finish", tr("完成")), ("cancel", tr("取消"))):
            button = QPushButton(label)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _checked=False, name=action: self.request.emit(name))
            row.addWidget(button)
            self.buttons[action] = button
        root.addWidget(controls)
        style_widget(self)
        width = min(px(282), self.screen().availableGeometry().width()-px(12))
        self.setFixedSize(width, max(root.heightForWidth(width), px(89)))
        self.place()
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    def refresh(self):
        status = self._job.status()
        label = {"ready": tr("准备就绪"), "recording": tr("录制中"), "paused": tr("已暂停"),
                 "encoding": tr("正在编码…"), "cancelled": tr("已取消")}[status.state]
        self.status.setText(tr("GIF · {v0:.1f} 秒 · {v1}", v0=status.seconds, v1=label))
        visible = {"ready": ("start",), "recording": ("pause", "finish"), "paused": ("resume", "finish")}
        for action, button in self.buttons.items():
            button.setVisible(action == "cancel" or action in visible.get(status.state, ()))


class GifPreview(QDialog):
    save_requested = Signal()

    def __init__(self, result):
        super().__init__()
        self.setWindowTitle(tr("GIF 预览"))
        self.setProperty("restoreAfterCapture", False)
        root = QVBoxLayout(self)
        self.summary = QLabel(tr("{v0:.2f} 秒 · {v1} 帧 · {v2:.1f} KiB", v0=result.seconds, v1=result.frames, v2=result.path.stat().st_size / 1024))
        root.addWidget(self.summary)
        self.view = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.view)
        self.movie = QMovie(str(result.path), parent=self)
        if not self.movie.isValid():
            raise ValueError(tr("无法播放编码后的 GIF"))
        self.movie.jumpToFrame(0)
        bounds = self.movie.currentImage().size()
        screen = self.screen().availableGeometry()
        cap = QSize(min(720, screen.width()-100), min(480, screen.height()-160))
        clip = bounds.scaled(cap, Qt.AspectRatioMode.KeepAspectRatio)
        self.movie.setScaledSize(clip if bounds.width() > cap.width() or bounds.height() > cap.height() else bounds)
        self.movie.setCacheMode(QMovie.CacheMode.CacheNone)
        self.view.setMovie(self.movie)
        row = QHBoxLayout()
        row.addStretch()
        for label, click in ((tr("保存 GIF…"), self.save_requested.emit), (tr("取消"), self.reject)):
            button = QPushButton(label)
            button.clicked.connect(click)
            row.addWidget(button)
        root.addLayout(row)
        style_widget(self)
        self.movie.start()
