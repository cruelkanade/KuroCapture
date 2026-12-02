"""Minimal XCB window queries, using native root window coordinates."""

from ctypes import CDLL, POINTER, c_uint, c_uint16, c_uint32, c_void_p, cast, pointer, string_at
from struct import iter_unpack, unpack_from

from mss import ScreenShotError
from mss.linux import xcb

from ..i18n import tr
from ..geometry import PixelRect

VIEWABLE = 2
INPUT_OUTPUT = 1


class WindowQuery:
    """Take a snapshot of root-child stacking and verify unmapping."""

    def __init__(self) -> None:
        self._lib = CDLL("libxcb.so.1")
        self._free = CDLL(None).free
        self._free.argtypes = [c_void_p]
        for name in ("get_window_attributes", "get_geometry", "query_tree"):
            request = getattr(self._lib, "xcb_" + name)
            request.argtypes, request.restype = [c_void_p, c_uint], c_uint
            reply = getattr(self._lib, "xcb_" + name + "_reply")
            reply.argtypes, reply.restype = [c_void_p, c_uint, POINTER(c_void_p)], c_void_p
        self._lib.xcb_unmap_window.argtypes = [c_void_p, c_uint]
        self._lib.xcb_unmap_window.restype = c_uint
        self._lib.xcb_flush.argtypes = [c_void_p]
        self._lib.xcb_configure_window_checked.argtypes = [c_void_p, c_uint, c_uint16, POINTER(c_uint32)]
        self._lib.xcb_configure_window_checked.restype = c_uint
        self._lib.xcb_request_check.argtypes = [c_void_p, c_uint]
        self._lib.xcb_request_check.restype = c_void_p
        self._lib.xcb_intern_atom.argtypes = [c_void_p, c_uint, c_uint16, c_void_p]
        self._lib.xcb_intern_atom.restype = c_uint
        self._lib.xcb_intern_atom_reply.argtypes = [c_void_p, c_uint, POINTER(c_void_p)]
        self._lib.xcb_intern_atom_reply.restype = c_void_p
        self._lib.xcb_change_property_checked.argtypes = [c_void_p, c_uint, c_uint32, c_uint32, c_uint32,
                                                          c_uint, c_uint32, c_void_p]
        self._lib.xcb_change_property_checked.restype = c_uint
        self._compositor_atom = None
        try:
            self._conn, screen = xcb.connect()
        except ScreenShotError as error:
            raise OSError(tr("无法建立 X11 窗口查询连接")) from error
        try:
            self._root = xcb.setup_roots(xcb.get_setup(self._conn))[screen].root
        except (ScreenShotError, IndexError) as error:
            self.close()
            raise OSError(tr("无法找到 X11 根窗口")) from error

    def close(self) -> None:
        xcb.disconnect(self._conn)

    def _request(self, name: str, xid: int) -> int:
        request = getattr(self._lib, "xcb_" + name)
        return request(self._pointer, xid)

    @property
    def _pointer(self):
        return cast(pointer(self._conn), c_void_p)

    def _read(self, name: str, cookie: int) -> bytes | None:
        reply = getattr(self._lib, "xcb_" + name + "_reply")
        error = c_void_p()
        result = reply(self._pointer, cookie, pointer(error))
        try:
            if not result:
                return None
            if name == "query_tree":
                # XCB QueryTree's 32-byte fixed reply is followed by child XIDs.
                count = unpack_from("=H", string_at(result, 32), 16)[0]
                return string_at(result, 32 + 4 * count)
            return string_at(result, 32)
        finally:
            self._free(result)
            self._free(error)

    def is_viewable(self, xid: int) -> bool:
        return bool(self.viewable([xid]))

    def viewable(self, ids: list[int]) -> list[int]:
        cookies = [(xid, self._request("get_window_attributes", xid)) for xid in ids]
        # The X11 GetWindowAttributes reply includes map_state at byte 26.
        return [xid for xid, cookie in cookies
                if (reply := self._read("get_window_attributes", cookie)) and reply[26] == VIEWABLE]

    def unmap_owned(self, ids: list[int]) -> None:
        """Counter a late Window Manager map request for our already hidden windows."""
        connection = self._pointer
        for xid in ids:
            self._lib.xcb_unmap_window(connection, xid)
        self._lib.xcb_flush(connection)

    def configure_owned(self, xid: int, rect: PixelRect) -> None:
        # Coordinates and dimensions occupy four slots in ascending mask order.
        connection = self._pointer
        values = (c_uint32 * 4)(rect.left, rect.top, rect.width, rect.height)
        cookie = self._lib.xcb_configure_window_checked(connection, xid, 15, values)
        error = self._lib.xcb_request_check(connection, cookie)
        if error:
            self._free(error)
            raise OSError(tr("无法设置窗口原生几何"))

    def keep_composited(self, xid):
        """Set the EWMH no-bypass hint on an unmapped top-level overlay."""
        connection = self._pointer
        if self._compositor_atom is None:
            name = b"_NET_WM_BYPASS_COMPOSITOR"
            cookie = self._lib.xcb_intern_atom(connection, 0, len(name), name)
            reply = self._lib.xcb_intern_atom_reply(connection, cookie, None)
            if not reply:
                raise OSError(tr("无法设置截图遮罩的合成属性"))
            try:
                self._compositor_atom = unpack_from("=I", string_at(reply, 12), 8)[0]
            finally:
                self._free(reply)
        value = c_uint32(2)
        # Replace a CARDINAL (predefined atom 6) with one 32-bit value.
        cookie = self._lib.xcb_change_property_checked(connection, 0, xid, self._compositor_atom,
                                                       6, 32, 1, pointer(value))
        error = self._lib.xcb_request_check(connection, cookie)
        if error:
            self._free(error)
            raise OSError(tr("无法设置截图遮罩的合成属性"))

    def owned_bounds(self, xid: int) -> PixelRect:
        geometry = self._read("get_geometry", self._request("get_geometry", xid))
        if geometry is None:
            raise OSError(tr("无法核对 X11 覆盖窗口几何"))
        x, y, w, h, border = unpack_from("=hhHHH", geometry, 12)
        return PixelRect(x, y, x + w + 2 * border, y + h + 2 * border)

    def stacking(self) -> tuple[PixelRect, ...]:
        """Return viewable input/output root children from front to back."""
        reply = self._read("query_tree", self._request("query_tree", self._root.value))
        if reply is None:
            raise OSError(tr("无法读取 X11 窗口堆叠"))
        # Pipeline XCB requests to avoid separate round trips for each child.
        requests = [(xid, self._request("get_window_attributes", xid))
                    for xid, in reversed(list(iter_unpack("=I", reply[32:])))]
        geometries = []
        for xid, attributes_cookie in requests:
            attrs = self._read("get_window_attributes", attributes_cookie)
            if (attrs is not None and attrs[26] == VIEWABLE
                    and unpack_from("=H", attrs, 12)[0] == INPUT_OUTPUT):
                geometries.append(self._request("get_geometry", xid))
        result = []
        for geometry_cookie in geometries:
            geometry = self._read("get_geometry", geometry_cookie)
            if geometry is None:
                continue
            x, y, w, h, border = unpack_from("=hhHHH", geometry, 12)
            if w >= 4 and h >= 4:
                result.append(PixelRect(x, y, x + w + 2 * border, y + h + 2 * border))
        return tuple(result)
