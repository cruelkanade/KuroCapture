"""Public branding and stable internal desktop identifiers."""

from importlib.metadata import version
from pathlib import Path
import re
import sys

APP_ID = "kurocapture"
LEGACY_ID = "screencapture"
APP_NAME = "KuroCapture"
APP_VERSION = re.sub(r"(?<=\d)b(?=\d+$)", "-beta.", version(APP_ID))
ASSETS = Path(__file__).with_name("ui") / "assets"
ICON_PATH = ASSETS / "kurocapture.svg"
TRAY_ICON_PATH = ASSETS / "kurocapture-tray.svg"
HOTKEY_ACTIONS = ("capture", "restore-last", "long-capture", "pin-clipboard", "recapture-last",
                  "restore-pin", "toggle-pin-input", "delay")
COMMANDS = ("background", "show", "status", "restart", "quit", *HOTKEY_ACTIONS, "clear-last", "clear-pins",
            "enable-pin-input", "cancel-delay")
IPC_COMMANDS = (*COMMANDS, *(f"hotkey-{action}" for action in HOTKEY_ACTIONS))
RESTART_EXIT = 75
RESTARTED = "_KUROCAPTURE_RESTARTED"


def application_command(*args):
    """Build the same invocation for an editable install and the private package runtime."""
    location = Path(__file__).resolve().parents[1]
    bootstrap = location.parent / "bootstrap.py"
    if location.name == "python" and bootstrap.is_file():
        return ("/usr/bin/python3.10", "-I", str(bootstrap), *args)
    return (sys.executable, "-m", APP_ID, *args)
