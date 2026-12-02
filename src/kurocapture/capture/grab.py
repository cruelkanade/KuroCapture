"""Acquire native X11 pixels with one reusable, thread-owned MSS session."""

import os
from dataclasses import dataclass
from threading import current_thread

import cv2
import numpy as np
from mss import MSS, ScreenShotError

from ..i18n import tr
from ..geometry import GeometryError, PixelRect
from ..platform.x11 import read_mss_monitors, session_key


class CaptureError(RuntimeError):
    """The X11 frame or monitor topology could not be collected."""


class TopologyChanged(CaptureError):
    """A previously measured monitor layout is no longer current."""


@dataclass(frozen=True)
class Monitor:
    output: str
    bounds: PixelRect


@dataclass(frozen=True)
class CaptureTopology:
    root: PixelRect
    monitors: tuple[Monitor, ...]


@dataclass(frozen=True, eq=False)
class FrozenFrame:
    bounds: PixelRect
    pixels: np.ndarray
    topology: CaptureTopology

    def crop(self, region: PixelRect, *, copy: bool = True) -> np.ndarray:
        """Crop root coordinates without resampling or changing the snapshot."""
        view = self.pixels[region.image_slices(self.bounds)]
        return view.copy(order="C") if copy else view


def _monitor_rect(raw: dict) -> PixelRect:
    x, y = raw["left"], raw["top"]
    return PixelRect(x, y, x + raw["width"], y + raw["height"])


class CaptureSession:
    """Create, use and close on one thread; frozen frames may leave it."""

    def __init__(self) -> None:
        self._owner = current_thread()
        try:
            session_key(os.environ)
            self._mss = MSS(with_cursor=False)
        except (OSError, ScreenShotError) as exc:
            raise CaptureError(tr("无法打开 X11 采集会话：{v0}", v0=exc)) from exc

    def _check_owner(self) -> None:
        if current_thread() is not self._owner:
            raise CaptureError(tr("采集会话只能在创建它的线程使用"))

    def _session(self) -> MSS:
        self._check_owner()
        if self._mss is None:
            raise CaptureError(tr("采集会话已关闭"))
        return self._mss

    def topology(self) -> CaptureTopology:
        session = self._session()
        try:
            raw = read_mss_monitors(session)
            if not raw:
                raise CaptureError(tr("X11 未返回根窗口几何"))
            root = _monitor_rect(raw[0])
            monitors = tuple(Monitor(m.get("output", ""), _monitor_rect(m)) for m in raw[1:])
        except (OSError, ScreenShotError, GeometryError) as exc:
            raise CaptureError(tr("无法读取 X11 显示器布局：{v0}", v0=exc)) from exc
        if any(not root.contains(m.bounds) for m in monitors):
            raise CaptureError(tr("显示器几何超出 X11 根窗口"))
        return CaptureTopology(root, monitors)

    @property
    def backend_notes(self) -> tuple[str, ...]:
        """Return the MSS backend's observations for performance diagnostics."""
        return tuple(self._session().performance_status)

    def grab_desktop(self) -> FrozenFrame:
        """Freeze the entire X11 root, including any inactive gaps."""
        topology = self.topology()
        return self._grab(topology.root, topology)

    def grab_monitor(self, index: int, *, expected: CaptureTopology | None = None) -> FrozenFrame:
        """Freeze a single monitor by zero-based index in the current topology."""
        topology = self._checked_topology(expected)
        if type(index) is not int or not 0 <= index < len(topology.monitors):
            raise GeometryError(tr("显示器索引无效"))
        return self._grab(topology.monitors[index].bounds, topology)

    def grab_region(self, region: PixelRect, *, expected: CaptureTopology | None = None) -> FrozenFrame:
        """Grab a physical rectangle; reject out-of-root requests without clipping."""
        topology = self._checked_topology(expected)
        return self._grab(region, topology)

    def _checked_topology(self, expected: CaptureTopology | None) -> CaptureTopology:
        topology = self.topology()
        if expected is not None and expected != topology:
            raise TopologyChanged(tr("显示器布局已变化，请重新建立坐标映射"))
        return topology

    def _grab(self, region: PixelRect, topology: CaptureTopology) -> FrozenFrame:
        if not topology.root.contains(region):
            raise GeometryError(tr("截图区域超出 X11 根窗口"))
        try:
            shot = self._session().grab((region.left, region.top, region.right, region.bottom))
            bgra = np.asarray(shot)
            if bgra.shape != (region.height, region.width, 4) or bgra.dtype != np.uint8:
                raise CaptureError(tr("X11 返回的帧尺寸或像素格式不符"))
            pixels = cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)
        except (OSError, ScreenShotError, cv2.error, ValueError) as exc:
            raise CaptureError(tr("X11 屏幕采集失败：{v0}", v0=exc)) from exc
        self._checked_topology(topology)
        pixels.setflags(write=False)
        return FrozenFrame(region, pixels, topology)

    def close(self) -> None:
        self._check_owner()
        if self._mss is not None:
            self._mss.close()
            self._mss = None

    def __enter__(self) -> "CaptureSession":
        self._session()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
