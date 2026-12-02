"""Entrypoint for the private Debian runtime."""

import fcntl
import os
import stat
import sys
from pathlib import Path

sys.dont_write_bytecode = True
runtime = Path(__file__).resolve().parent
lease = runtime / "launch.lease"
inherit = "_KUROCAPTURE_PACKAGE_LEASE_FD"


def acquire_lease():
    """Keep package removal and upgrades out of a running process."""
    expected = lease.lstat()
    if not stat.S_ISREG(expected.st_mode):
        raise OSError("Invalid package launch lease")
    try:
        fd = int(os.environ.get(inherit, "-1"))
        inherited = os.fstat(fd)
    except (OSError, ValueError):
        fd, inherited = -1, None
    identity = (expected.st_dev, expected.st_ino)
    if inherited is None or fd < 3 or (inherited.st_dev, inherited.st_ino) != identity:
        fd = os.open(lease, os.O_RDONLY | os.O_NOFOLLOW)
    fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    actual = os.fstat(fd)
    if (actual.st_dev, actual.st_ino) != identity or not actual.st_mode & 0o444:
        raise OSError("Package launch is disabled during removal or upgrade")
    os.set_inheritable(fd, True)
    os.environ[inherit] = str(fd)


try:
    acquire_lease()
except OSError:
    raise SystemExit("KuroCapture is unavailable during package removal or upgrade.") from None

sys.path.insert(0, str(runtime / "python"))

from kurocapture.cli import main

raise SystemExit(main())
