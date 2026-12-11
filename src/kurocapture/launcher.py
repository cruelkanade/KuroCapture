"""A short-lived CLI and one elected terminal-independent Qt process."""

import os
import subprocess
import sys
from time import monotonic, sleep

from .config import AppPaths
from .identity import APP_NAME, RESTARTED, application_command
from .platform.cursor import gnome_cursor_defaults
from .platform.x11 import QT_PLATFORM, session_key
from .transport import (InstanceDisconnected, InstanceLock, InstanceRejected, InstanceUnavailable,
                        _clear_stale_socket, instance_paths, send_command)

LOCK_FD = "_KUROCAPTURE_LOCK_FD"
STARTUP_TIMEOUT = 5.0
MESSAGES = {
    "background": "已在后台运行", "capture": "已接收截图请求", "show": "已接收显示请求",
    "pin-clipboard": "已接收剪贴板贴图请求", "status": "正在运行", "quit": "已接收退出请求",
    "restore-last": "已接收恢复截图请求", "recapture-last": "已接收重截请求",
    "cancel-delay": "已取消延时截图",
}


def _stop_failed_child(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def _run(endpoint, paths, env, command, lock):
    from .app import _run_application
    from .migration import migrate_profile

    platform = env.get("QT_QPA_PLATFORM") or QT_PLATFORM
    if platform not in (QT_PLATFORM, "offscreen"):
        raise OSError("KuroCapture 需要 Qt xcb 平台")
    paths.prepare_storage()
    try:
        migrate_profile(env, paths)
    except (OSError, ValueError, RecursionError) as error:
        print(f"{APP_NAME} 配置迁移待重试：{error}", file=sys.stderr)

    cursor_defaults = gnome_cursor_defaults(platform, os.environ)

    def restart():
        arguments = application_command("--foreground", "background")
        # A fresh Qt process should re-read GNOME; inherited user overrides stay.
        environment = {**os.environ, LOCK_FD: str(lock.fd), RESTARTED: "1"}
        for variable in cursor_defaults:
            environment.pop(variable, None)
        os.set_inheritable(lock.fd, True)
        try:
            os.execve(arguments[0], arguments, environment)
        finally:
            os.set_inheritable(lock.fd, False)

    os.environ.update(cursor_defaults)
    try:
        return _run_application(endpoint, platform, command, restart=restart)
    finally:
        for variable in cursor_defaults:
            os.environ.pop(variable, None)


def _restart_existing(endpoint, lock_path):
    deadline = monotonic() + 15
    accepted = False
    while monotonic() < deadline:
        try:
            send_command(endpoint, "status" if accepted else "restart")
        except (InstanceUnavailable, InstanceDisconnected, ConnectionResetError, BrokenPipeError):
            if not accepted:
                if not lock_path.is_file():
                    raise
                lock = InstanceLock(lock_path)
                try:
                    if lock.try_acquire():
                        raise
                finally:
                    lock.close()
        except InstanceRejected as error:
            if error.reason != "restarting":
                raise
        else:
            if accepted:
                print(f"{APP_NAME} 已在后台重启")
                return 0
            accepted = True
        sleep(.05)
    raise TimeoutError("重启后未收到后台实例回执。请使用 status 或 --foreground 检查")


def dispatch(command, env, *, foreground=False):
    if command == "register-desktop":
        from .desktop_entry import register_desktop
        print(register_desktop(env))
        return 0
    paths = AppPaths.from_environment(env)
    session = session_key(env)
    if command == "migrate-integration":
        from .migration import transfer_integration

        transfer_integration(env, paths, session)
        print(f"{APP_NAME} 系统集成迁移已确认")
        return 0
    lock_path, endpoint = instance_paths(paths.runtime, session)

    if LOCK_FD in env:
        # Only the elected launcher can transfer its already-held lock.
        if not foreground or command != "background":
            raise OSError("无效的内部启动请求")
        lock = InstanceLock.adopt(int(env[LOCK_FD]), lock_path)
        os.environ.pop(LOCK_FD, None)
        try:
            return _run(endpoint, paths, env, command, lock)
        finally:
            lock.close()

    if command in ("status", "quit", "cancel-delay", "restart"):
        try:
            paths.check_runtime()
        except FileNotFoundError as exc:
            raise InstanceUnavailable("未找到正在运行的实例") from exc
        if command == "restart":
            return _restart_existing(endpoint, lock_path)
        send_command(endpoint, command)
        print(f"{APP_NAME} {MESSAGES[command]}")
        return 0

    paths.check_runtime(create=True)
    deadline = monotonic() + STARTUP_TIMEOUT
    child = None
    lock = InstanceLock(lock_path)
    try:
        while True:
            if child is None and lock.try_acquire():
                _clear_stale_socket(endpoint)
                if foreground:
                    return _run(endpoint, paths, env, command, lock)
                child = subprocess.Popen(
                    application_command("--foreground", "background"),
                    env={**env, LOCK_FD: str(lock.fd)}, pass_fds=(lock.fd,),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                lock.close()
                lock = None
            try:
                send_command(endpoint, command)
            except InstanceUnavailable:
                if child is not None and child.poll() is not None:
                    raise OSError(f"后台启动失败（退出码 {child.returncode}）。可用 --foreground 查看诊断")
                if monotonic() >= deadline:
                    if child is not None:
                        _stop_failed_child(child)
                    raise TimeoutError("等待后台实例就绪超时") from None
                sleep(0.02)
            else:
                print(f"{APP_NAME} {MESSAGES.get(command, '已接收请求')}")
                return 0
    finally:
        if lock is not None:
            lock.close()
