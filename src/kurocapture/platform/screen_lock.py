"""Use GNOME D-Bus to guard capture and cancel an active session when locked."""

import os
import re
import shutil
import subprocess

from PySide6.QtCore import QObject, QProcess, Signal

SERVICE = "org.gnome.ScreenSaver"
OBJECT = "/org/gnome/ScreenSaver"


class ScreenLock(QObject):
    locked = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.active = False
        self._watch = None
        self._buffer = b""
        self._gnome = "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").casefold()
        self._tool = shutil.which("gdbus") if self._gnome else None
        if self._tool:
            self._watch = QProcess(self)
            self._watch.readyReadStandardOutput.connect(self._receive)
            self._watch.start(self._tool, ["monitor", "--session", "--dest", SERVICE,
                                           "--object-path", OBJECT])

    def _receive(self):
        self._buffer += bytes(self._watch.readAllStandardOutput())
        lines, _, self._buffer = self._buffer.rpartition(b"\n")
        for line in lines.splitlines():
            if match := re.search(rb"\.ActiveChanged \((true|false),?\)", line):
                self._set_active(match[1] == b"true")

    def _set_active(self, active):
        newly_locked = active and not self.active
        self.active = active
        if newly_locked:
            self.locked.emit()

    def is_locked(self):
        if not self._gnome:
            return self.active
        if self._tool is None:
            return True
        try:
            result = subprocess.run([self._tool, "call", "--session", "--dest", SERVICE,
                                     "--object-path", OBJECT, "--method", SERVICE + ".GetActive"],
                                    text=True, capture_output=True, timeout=.25, check=False)
        except (OSError, subprocess.SubprocessError):
            return True
        state = result.stdout.strip()
        if not result.returncode and state in ("(true,)", "(false,)"):
            self._set_active(state == "(true,)")
            return self.active
        # A GNOME session with unknown lock state fails closed.
        return True

    def shutdown(self):
        if self._watch is not None and self._watch.state() != QProcess.ProcessState.NotRunning:
            self._watch.kill()
            self._watch.waitForFinished(200)
