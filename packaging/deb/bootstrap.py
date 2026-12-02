"""Launch the installed application with the user's selected Python environment."""

import fcntl
import os
import stat
import subprocess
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


def missing_runtime(desktop):
    hint = "KuroCapture runtime is missing or incomplete. Run kurocapture setup-runtime in a terminal."
    locale = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG", "")
    if locale.lower().startswith("zh"):
        hint = "KuroCapture 运行环境未初始化或不完整。请在终端运行 kurocapture setup-runtime。"
    print(hint, file=sys.stderr)
    if desktop:
        try:
            subprocess.run(["/usr/bin/notify-send", "--app-name=KuroCapture", "--urgency=critical",
                            "KuroCapture", hint], timeout=3, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return 1


def launch(argv):
    try:
        acquire_lease()
    except OSError:
        print("KuroCapture is unavailable during package removal or upgrade.", file=sys.stderr)
        return 1

    sys.path[:0] = [str(runtime / "python"), str(runtime)]
    from kurocapture.cli import main
    from runtime_setup import LOCK_NAME, runtime_python, setup_runtime

    lockfile = runtime / LOCK_NAME
    if argv[:1] == ["setup-runtime"]:
        try:
            return setup_runtime(lockfile, argv[1:])
        except KeyboardInterrupt:
            print("KuroCapture runtime setup interrupted.", file=sys.stderr)
            return 130
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(f"KuroCapture runtime setup failed: {error}", file=sys.stderr)
            return 1

    original = argv
    desktop = argv[:1] == ["--desktop"]
    if desktop:
        argv = argv[1:]
    if argv in (["status"], ["quit"], ["cancel-delay"]) or {"-h", "--help", "--version"}.intersection(argv):
        return main(argv)
    try:
        python = runtime_python(lockfile)
        if python is None:
            return missing_runtime(desktop)
        if sys.prefix == sys.base_prefix and sys.executable != str(python):
            os.execve(python, [str(python), "-I", str(runtime / "bootstrap.py"), *original], os.environ)
        if not Path(sys.prefix).samefile(python.parent.parent):
            return missing_runtime(desktop)
    except (OSError, ValueError) as error:
        print(f"KuroCapture runtime: {error}", file=sys.stderr)
        return missing_runtime(desktop)
    try:
        return main(argv)
    except ImportError as error:
        print(f"KuroCapture runtime: {error}", file=sys.stderr)
        return missing_runtime(desktop)


if __name__ == "__main__":
    raise SystemExit(launch(sys.argv[1:]))
