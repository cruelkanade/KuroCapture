import subprocess
import sys

import pytest

from kurocapture.cli import parse_args


@pytest.mark.parametrize(("args", "command"), [
    ([], "background"), (["background"], "background"), (["show"], "show"),
    (["status"], "status"), (["quit"], "quit"), (["capture"], "capture"),
    (["pin-clipboard"], "pin-clipboard"),
])
def test_cli_commands(args, command):
    assert parse_args(args).command == command


def test_foreground_and_explicit_desktop_registration():
    assert parse_args(["--foreground", "background"]).foreground
    desktop = parse_args(["register-desktop"])
    assert desktop.command == "register-desktop" and not desktop.foreground


@pytest.mark.parametrize("args", [["--scroll"], ["--manual"], ["scroll"], ["show", "status"]])
def test_unsupported_commands_are_rejected(args):
    with pytest.raises(SystemExit) as exc:
        parse_args(args)
    assert exc.value.code == 2


@pytest.mark.parametrize(("flag", "output"), [
    ("--version", "KuroCapture 0.1.6-beta.1"), ("--help", "restore-last"),
])
def test_help_and_version_exit_without_running_application(flag, output, capsys):
    with pytest.raises(SystemExit) as exc:
        parse_args([flag])
    assert exc.value.code == 0
    assert output in capsys.readouterr().out


def test_ipc_launcher_imports_without_loading_qt():
    subprocess.run([sys.executable, "-c", "import sys; import kurocapture.launcher; "
                    "assert 'PySide6' not in sys.modules"], check=True, timeout=5)
