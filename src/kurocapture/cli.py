"""Command-line entry point for launching and contacting KuroCapture."""

import argparse
import os
import sys
from .identity import APP_NAME, APP_VERSION, IPC_COMMANDS


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="kurocapture", description=f"{APP_NAME} for X11")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    parser.add_argument("--foreground", action="store_true", help="keep a new instance attached for debugging")
    parser.add_argument("--confirm", action="store_true", help="authorize migration of owned GNOME and autostart entries")
    parser.add_argument("--seconds", type=int, help="delay seconds (1–120), used with delay")
    parser.add_argument(
        "command",
        nargs="?",
        choices=(*IPC_COMMANDS, "register-desktop", "migrate-integration", "setup-runtime"),
        default="background",
        help="start or control KuroCapture, or install the DEB dependencies with setup-runtime",
    )
    args = parser.parse_args(argv)
    if args.seconds is not None and (args.command != "delay" or not 1 <= args.seconds <= 120):
        parser.error("--seconds requires delay and a value between 1 and 120")
    if args.confirm != (args.command == "migrate-integration"):
        parser.error("migrate-integration requires --confirm")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.command == "setup-runtime":
        print("setup-runtime is provided by the DEB. Use the project virtual environment for development.",
              file=sys.stderr)
        return 1
    from .launcher import dispatch

    try:
        command = f"delay:{args.seconds}" if args.seconds is not None else args.command
        return dispatch(command, os.environ, foreground=args.foreground)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"{APP_NAME}：{exc}", file=sys.stderr)
        return 1
