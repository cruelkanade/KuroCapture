"""Install and resolve the DEB's user-owned, lockfile-specific Python environment."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import mkdtemp

from kurocapture.config import _check_private_directory, atomic_text, read_regular_text
from kurocapture.transport import InstanceLock


LOCK_NAME = "runtime-amd64.lock"
LOCKED_REQUIREMENT = re.compile(r"([\w.-]+)==([\w.+!-]+) --hash=sha256:[0-9a-f]{64}", re.ASCII)


def locked_versions(lockfile):
    packages = {}
    for line in lockfile.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        match = LOCKED_REQUIREMENT.fullmatch(line)
        if match is None or match[1] in packages:
            raise ValueError(f"Invalid requirement in {LOCK_NAME}")
        packages[match[1]] = match[2]
    if not packages:
        raise ValueError(f"No requirements found in {LOCK_NAME}")
    return packages


def runtime_directory(*, create=False):
    base = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not base.is_absolute():
        base = Path.home() / ".local/share"
    application = base / "kurocapture"
    root = application / "runtime"
    if create:
        application.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = application.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise OSError(f"Use a user-owned KuroCapture data directory: {application}")
    if create:
        root.mkdir(mode=0o700, exist_ok=True)
    _check_private_directory(root)
    return root


def _selection(root, lockfile):
    digest = sha256(lockfile.read_bytes()).hexdigest()
    return root / f"python{sys.version_info.major}.{sys.version_info.minor}-{digest}"


def runtime_python(lockfile):
    try:
        root = runtime_directory()
        name = read_regular_text(_selection(root, lockfile), 100).strip()
        if re.fullmatch(r"env-[a-z0-9_]{1,64}", name) is None:
            raise ValueError("Invalid KuroCapture runtime selection")
        generation = root / name
        _check_private_directory(generation)
    except FileNotFoundError:
        return None
    python = generation / "bin/python"
    if (generation / "pyvenv.cfg").is_file() and os.access(python, os.X_OK):
        return python
    return None


def _verify(python, packages, env, *, quiet=False):
    code = (
        "import json, sys; from importlib.metadata import version; "
        "assert sys.prefix != sys.base_prefix; "
        "assert all(version(name) == pin for name, pin in json.loads(sys.argv[1]).items()); "
        "import cv2, mss, numpy, shiboken6; from PySide6 import QtDBus, QtSvg, QtWidgets"
    )
    commands = (("-c", code, json.dumps(packages)), ("-m", "pip", "--disable-pip-version-check", "check"))
    return all(subprocess.run([str(python), "-I", "-B", *command], env=env,
                              capture_output=quiet).returncode == 0 for command in commands)


def setup_runtime(lockfile, argv):
    parser = argparse.ArgumentParser(prog="kurocapture setup-runtime",
                                     description="Install the locked Python dependencies for this user.")
    parser.add_argument("--wheelhouse", type=Path, help="install offline from this directory of pinned wheels")
    args = parser.parse_args(argv)
    if os.geteuid() == 0:
        raise OSError("Run kurocapture setup-runtime as your regular desktop user.")
    packages = locked_versions(lockfile)
    wheelhouse = args.wheelhouse.resolve(strict=True) if args.wheelhouse is not None else None
    if wheelhouse is not None and not wheelhouse.is_dir():
        raise ValueError("--wheelhouse must be a directory")
    root = runtime_directory(create=True)
    lock = InstanceLock(root / "setup.lock")
    env = {key: value for key, value in os.environ.items() if not key.startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    try:
        if not lock.try_acquire():
            raise OSError("Another KuroCapture runtime setup is in progress.")
        try:
            current = runtime_python(lockfile)
        except (OSError, ValueError):
            current = None
        if current is not None and _verify(current, packages, env, quiet=True):
            print("KuroCapture runtime is ready.")
            return 0

        generation = Path(mkdtemp(prefix="env-", dir=root))
        published = False
        try:
            # Keep the absolute environment path stable for installed console scripts.
            subprocess.run([sys.executable, "-I", "-B", "-m", "venv", str(generation)], env=env, check=True)
            python = generation / "bin/python"
            source = (["--index-url", "https://pypi.org/simple"] if wheelhouse is None
                      else ["--no-index", "--find-links", str(wheelhouse)])
            subprocess.run([str(python), "-I", "-B", "-m", "pip", "--disable-pip-version-check", "--no-input",
                            "install", "--no-cache-dir", "--require-hashes", "--only-binary=:all:",
                            *source, "-r", str(lockfile)], env=env, check=True)
            if not _verify(python, packages, env):
                raise OSError("The installed Python wheels could not load. Check the APT dependencies.")
            atomic_text(_selection(root, lockfile), generation.name + "\n")
            published = True
        finally:
            if not published:
                shutil.rmtree(generation)
    finally:
        lock.close()
    print("KuroCapture runtime is ready. Open KuroCapture from the application menu or run kurocapture show.")
    return 0
