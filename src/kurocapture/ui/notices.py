"""Quiet, deduplicated operation notifications with a critical fallback."""

from time import monotonic

from PySide6.QtWidgets import QSystemTrayIcon

from ..identity import APP_NAME


class Notices:
    def __init__(self, sink, available=None):
        self.sink = sink
        self.available = available or (lambda: QSystemTrayIcon.isSystemTrayAvailable()
                                       and QSystemTrayIcon.supportsMessages())
        self.level = "errors"
        self.previous = None

    def publish(self, event, message, important=False):
        if not important and (self.level == "errors" or
                              self.level == "simple" and event not in ("save", "quick", "gif-save")):
            return False
        if not self.available():
            return False
        key = (event, message)
        now = monotonic()
        if self.previous is not None and self.previous[0] == key and now - self.previous[1] < 4:
            return True
        self.previous = key, now
        kind = QSystemTrayIcon.MessageIcon.Warning if important else QSystemTrayIcon.MessageIcon.Information
        self.sink(APP_NAME, message, kind, 2100)
        return True
