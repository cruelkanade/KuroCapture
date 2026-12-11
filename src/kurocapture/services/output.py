"""In-memory image encoding and non-overwriting file output."""

import os
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QFile, QIODevice, QStandardPaths
from PySide6.QtGui import QImage, QImageWriter

from ..i18n import tr
from ..identity import APP_NAME
from .storage import available_directory


def pictures_directory() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
                or Path.home() / "Pictures")


def default_directory(preferences=None) -> Path:
    if preferences and preferences.save_directory:
        return Path(preferences.save_directory)
    return pictures_directory() / APP_NAME


def suggest_name() -> str:
    return datetime.now().strftime(f"{APP_NAME}_%Y%m%d_%H%M%S_%f")


def _encode_to(device, image, format_, quality):
    writer = QImageWriter(device, format_)
    if format_ == b"jpeg":
        writer.setQuality(quality)
    if image.isNull() or not writer.write(image):
        raise OSError(tr("图像编码失败：{v0}", v0=writer.errorString()))


def encode_image(image: QImage, format_: bytes, *, quality=92) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(tr("无法建立图像编码缓冲区"))
    try:
        _encode_to(buffer, image, format_, quality)
    finally:
        buffer.close()
    return bytes(data)


def write_exclusive(path, writer, *, reserve=0):
    available_directory(path.parent, reserve=reserve)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    created = os.fstat(fd)
    try:
        with os.fdopen(fd, "wb") as stream:
            writer(stream)
    except BaseException:
        try:
            current = path.lstat()
            if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
                path.unlink()
        except OSError:
            pass
        raise
    return path


def save_image(image: QImage, path: Path, *, quality=92) -> Path:
    format_ = {".png": b"png", ".jpg": b"jpeg", ".jpeg": b"jpeg"}.get(path.suffix.casefold())
    if format_ is None:
        raise ValueError(tr("仅支持 PNG 和有损 JPEG"))
    if image.sizeInBytes() > 64 * 1024**2:
        # Stream large captures into the exclusive file instead of keeping encoded copies in RAM.
        def write(stream):
            device = QFile()
            if not device.open(stream.fileno(), QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(device.errorString())
            try:
                _encode_to(device, image, format_, quality)
                if not device.flush():
                    raise OSError(device.errorString())
            finally:
                device.close()

        return write_exclusive(path, write, reserve=image.sizeInBytes())
    data = encode_image(image, format_, quality=quality)
    return write_exclusive(path, lambda stream: stream.write(data), reserve=len(data))


def quick_save(image: QImage, destination: Path | None = None, *, preferences=None) -> Path:
    folder = destination if destination is not None else default_directory(preferences)
    if destination is not None or not preferences or not preferences.save_directory:
        folder.mkdir(parents=True, exist_ok=True)
    else:
        available_directory(folder)
    name = APP_NAME if preferences and preferences.name_rule == "short" else suggest_name()
    suffix = preferences.save_format if preferences else "png"
    quality = preferences.jpeg_quality if preferences else 92
    for attempt in range(1000):
        stem = name if not attempt else f"{name}_{attempt}"
        try:
            return save_image(image, folder / f"{stem}.{suffix}", quality=quality)
        except FileExistsError:
            continue
    raise OSError(tr("无法分配唯一的截图文件名"))
