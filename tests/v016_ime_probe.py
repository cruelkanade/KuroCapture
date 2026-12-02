"""Check actual X11 keyboard delivery to the Qt text annotation."""

import argparse
import os
import subprocess

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kurocapture.capture.controller import CaptureController
from kurocapture.capture.grab import CaptureSession
from kurocapture.i18n import set_language
from kurocapture.platform.input_method import input_method_environment
from kurocapture.preferences import Preferences
from desktop_fixes_probe import click, synthetic_view
from gnome_probe import Keys
from scroll_probe import wait_for


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ibus", action="store_true")
    args = parser.parse_args()
    assert os.environ.get("KUROCAPTURE_TEST_X11") == "1"
    with input_method_environment("xcb") as description:
        app = QApplication(["kc-input-probe", "-platform", "xcb"])
    set_language("en", app)
    controller = CaptureController(app)
    keys = Keys()
    try:
        with CaptureSession() as sampler:
            view = synthetic_view(controller, sampler, Preferences())
            view.set_tool("text")
            click(keys, view, 235, 185)
            wait_for(lambda: view._dialog is not None and view._dialog.edit.hasFocus())
            edit = view._dialog.edit
            keys.focus(view)
            for letter in "screen":
                keys.press(letter)
            keys.press("Return")
            wait_for(lambda: edit.toPlainText() == "screen\n")
            if args.ibus:
                assert description == "IBus · Qt 前端"
                address = subprocess.check_output(["ibus", "address"], text=True, timeout=5).strip()
                with subprocess.Popen(["gdbus", "call", "--address", address, "--timeout", "4",
                                       "--dest", "org.freedesktop.IBus", "--object-path", "/org/freedesktop/IBus",
                                       "--method", "org.freedesktop.IBus.SetGlobalEngine", "libpinyin"]) as switch:
                    wait_for(lambda: switch.poll() is not None, seconds=5)
                    assert switch.returncode == 0
                QTest.qWait(260)
                for letter in "nihao":
                    keys.press(letter)
                wait_for(lambda: bool(edit.preedit), seconds=4)
                keys.press("space")
                wait_for(lambda: edit.toPlainText() == "screen\n你好")
            else:
                assert description == "普通键盘 · Qt 默认"
            keys.press("Control_L", "Return")
            wait_for(lambda: len(view.document.items) == 1)
            assert view.document.items[0].text == ("screen\n你好" if args.ibus else "screen\n")
            print(f"{description}: X11 key delivery and text annotation passed", flush=True)
    finally:
        controller.close(wait=True)
        keys.close()


if __name__ == "__main__":
    main()
