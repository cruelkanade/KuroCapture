"""Coordinate the Qt capture lifecycle and its single frozen frame."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from enum import Enum, auto
from functools import partial
from pathlib import Path
from shutil import copyfileobj
from time import perf_counter

from PySide6.QtCore import QObject, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QFileDialog, QLabel, QMessageBox

from ..i18n import tr
from ..annotation.document import AnnotationDocument
from ..geometry import PixelRect
from ..identity import APP_NAME
from ..platform.windows import WindowQuery
from ..platform.x11 import qt_display_layout, qt_screen_signature, screen_for_mapping
from ..preferences import Preferences
from ..services.output import default_directory, quick_save, save_image, suggest_name, write_exclusive
from ..services.storage import Storage, available_directory
from ..ui.editor import EditorOverlay
from ..ui.gif import GifPanel, GifPreview
from ..ui.ocr_dialog import OcrDialog
from ..ui.output_dialog import choose_destination, dismiss_destination
from ..ui.pin import PinManager
from ..ui.qr_dialog import QrDialog
from ..ui.result import ResultWindow
from ..ui.scroll import ScrollPanel
from ..ui.theme import style_widget
from .gif_job import MAX_PIXELS, GifJob, ffmpeg_path
from .grab import CaptureSession
from .recent import RECENT_BYTES, CaptureRegion, RecentCapture
from .scroll_job import ScrollJob
from .selection import intersection


class State(Enum):
    IDLE = auto()
    DELAYED = auto()
    ACQUIRING = auto()
    SELECTING = auto()
    ADJUSTING = auto()
    EDITING = auto()
    TEXT = auto()
    OUTPUT = auto()
    LIVE_PREPARE = auto()
    SCROLLING = auto()
    GIF_RECORDING = auto()
    GIF_PREVIEW = auto()
    CLEANUP = auto()


class CaptureController(QObject):
    cursor_ready = Signal(int, object)
    ready = Signal(int, object)
    scroll_ready = Signal(int, object)
    gif_ready = Signal(int, object)
    delay_changed = Signal(bool)
    feedback = Signal(str, str, bool)
    measured = Signal(str, float)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.state = State.IDLE
        self.overlays = []
        self._restore = []
        self._retired_ids = set()
        self._generation = 0
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture")
        self._discovery = ThreadPoolExecutor(max_workers=1, thread_name_prefix="x11-windows")
        self._session = None
        self._windows = None
        self._visibility = None
        self._future = None
        self.cursor_ready.connect(self._receive_cursor)
        self.ready.connect(self._receive)
        self.scroll_ready.connect(self._receive_scroll)
        self.gif_ready.connect(self._receive_gif)
        self.frame = None
        self.layout = None
        self.result = None
        self.recent = None
        self._repeat = None
        self._long_hint = False
        self.scroll_job = None
        self.scroll_panel = None
        self.gif_job = self.gif_panel = self.gif_preview = self.gif_result = self._gif_future = None
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay_indicator = False
        self._delay.setTimerType(Qt.TimerType.PreciseTimer)
        self._delay.timeout.connect(self._delay_elapsed)
        self.lock_check = lambda: False
        self.notices = None
        self._alert = None
        self.storage = None
        self._closed = False
        self.pins = PinManager(app)
        self.ocr_windows = set()
        self.ocr_config = self.ocr_vault = None
        self.preferences = Preferences()
        self._tool_styles = {}
        self._session_preferences = self.preferences
        self._screen_snapshot = None
        self._layout_check = QTimer(self)
        self._layout_check.setSingleShot(True)
        self._layout_check.setInterval(25)
        self._layout_check.timeout.connect(self._verify_layout)
        self.app.screenAdded.connect(self._screen_added)
        self.app.screenRemoved.connect(self._layout_changed)
        self.app.primaryScreenChanged.connect(self._layout_changed)
        for screen in self.app.screens():
            self._watch(screen)

    def _watch(self, screen):
        screen.geometryChanged.connect(self._layout_changed)
        screen.virtualGeometryChanged.connect(self._layout_changed)
        screen.logicalDotsPerInchChanged.connect(self._layout_changed)

    def apply_preferences(self, preferences):
        defaults = ("annotation_color", "annotation_width", "mosaic_mode", "mosaic_block", "brush_diameter")
        if any(getattr(preferences, key) != getattr(self.preferences, key) for key in defaults):
            self._tool_styles.clear()
        self.preferences = preferences

    def _screen_added(self, screen):
        self._watch(screen)
        self._layout_changed()

    @Slot()
    def _layout_changed(self):
        if self._screen_snapshot is not None and not self._closed:
            self._layout_check.start()

    def _verify_layout(self):
        if self._screen_snapshot is not None and qt_screen_signature(self.app) != self._screen_snapshot:
            self._error(RuntimeError(tr("显示器布局已变化，请重新截图")))

    @property
    def busy(self):
        return self.state != State.IDLE

    def _available(self):
        if self.busy or self._closed:
            return False
        focus = self.app.focusWidget()
        return focus is None or not any(focus is dialog.text or dialog.text.isAncestorOf(focus)
                                        for dialog in self.ocr_windows)

    def start(self):
        if not self._available():
            return False
        self.state = State.ACQUIRING
        self._generation += 1
        self._started = perf_counter()
        self._session_preferences = self.preferences
        self._screen_snapshot = qt_screen_signature(self.app)
        token = self._generation
        if self._session_preferences.capture_cursor and not self._long_hint:
            # Read the cursor before changing visibility or asking for input focus.
            future = self._executor.submit(self._sample_cursor)

            def relay(done):
                try:
                    self.cursor_ready.emit(token, done)
                except RuntimeError:
                    pass

            future.add_done_callback(relay)
        else:
            self._prepare_freeze(token)
        return True

    @Slot(int, object)
    def _receive_cursor(self, token, done):
        if not self._active(token):
            return
        try:
            cursor = done.result()
        except (OSError, RuntimeError, ValueError) as error:
            self._error(error)
            return
        self._prepare_freeze(token, cursor)

    def _prepare_freeze(self, token, cursor=None):
        shown = [widget for widget in self.app.topLevelWidgets() if widget.isVisible()]
        visible = [widget for widget in shown if not widget.property("captureVisibleContent")]
        keep = {int(widget.winId()) for widget in shown if widget.property("captureVisibleContent")}
        ids = list((self._retired_ids - keep) | {int(widget.winId()) for widget in visible})
        self._retired_ids.clear()
        self.measured.emit("setup", (perf_counter()-self._started)*1000)
        self._hide_started = perf_counter()
        self._hide_owned(visible)
        submit = self._submit if cursor is None else partial(self._submit, cursor=cursor)
        if ids:
            self._wait_unmapped(token, ids, self._started + 0.6, next_step=submit)
        else:
            submit(token)

    def _hide_owned(self, visible):
        for widget in visible:
            if widget.property("restoreAfterCapture") and not widget.isMinimized():
                self._restore.append(widget)
            widget.setProperty("captureHiding", True)
            widget.hide()
            widget.setProperty("captureHiding", False)

    def _hide_visible_content(self):
        # Capture the user's visible app windows before presenting any overlay.
        visible = [widget for widget in self.app.topLevelWidgets()
                   if widget.isVisible() and not widget.isMinimized() and widget.property("captureVisibleContent")]
        self._retire(*visible)
        self._hide_owned(visible)

    @property
    def delay_pending(self):
        return self.state == State.DELAYED

    def schedule_delay(self, seconds):
        if type(seconds) is not int or not 1 <= seconds <= 120:
            raise ValueError(tr("延时范围为 1～120 秒"))
        if not self._available():
            return False
        visible = [widget for widget in self.app.topLevelWidgets()
                   if widget.isVisible() and not widget.property("captureVisibleContent")]
        self._retire(*visible)
        self._hide_owned(visible)
        self.state = State.DELAYED
        self._screen_snapshot = qt_screen_signature(self.app)
        self._delay.start(seconds*1000)
        self._delay_indicator = True
        self.delay_changed.emit(True)
        return True

    def cancel_delay(self):
        if self.delay_pending:
            self.cancel()

    def _delay_elapsed(self):
        if not self.delay_pending:
            return
        if self.lock_check():
            self.cancel()
            return
        self.state = State.IDLE
        if not self.start():
            self.state = State.CLEANUP
            self.cancel()

    def _clear_delay_indicator(self):
        if self._delay_indicator:
            self._delay_indicator = False
            self._delay.stop()
            self.delay_changed.emit(False)

    def clear_recent(self):
        self.recent = None

    def start_long(self):
        if not self._available():
            return False
        self._long_hint = True
        return self.start()

    def recapture_last(self):
        if not self._available():
            return False
        if self.recent is None:
            self._error(ValueError(tr("没有可重截的选区")))
            return False
        self._repeat = self.recent.region
        return self.start()

    def restore_last(self):
        if not self._available():
            return False
        if self.recent is None or self.recent.pixels is None:
            self._error(ValueError(tr("没有可恢复的截图，或最近截图超过保留预算")))
            return False
        self._session_preferences = self.preferences
        self._screen_snapshot = qt_screen_signature(self.app)
        try:
            self._show_result(self.recent)
        except (OSError, ValueError, RuntimeError) as error:
            self._error(error)
            return False
        self.feedback.emit("restore", tr("已恢复截图"), False)
        return True

    def _active(self, token, state=State.ACQUIRING):
        return not self._closed and token == self._generation and self.state == state

    def _wait_unmapped(self, token, ids, deadline, confirmed=False, *, next_step, state=State.ACQUIRING):
        if not self._active(token, state):
            return
        try:
            self.app.sync()
            if self._visibility is None:
                self._visibility = WindowQuery()
            viewable = self._visibility.viewable(ids)
            if viewable:
                self._visibility.unmap_owned(viewable)
        except (OSError, RuntimeError) as error:
            self._error(error)
            return
        if not self._active(token, state):
            return
        if viewable and perf_counter() >= deadline:
            self._error(RuntimeError(tr("截图前无法确认应用窗口已隐藏")))
        elif not viewable and confirmed:
            next_step(token)
        else:
            # Give the compositor one refresh after the server confirms the unmap.
            hz = self.app.primaryScreen().refreshRate()
            refresh_ms = max(8, round(1000 / (hz or 60)))
            QTimer.singleShot(refresh_ms, self,
                              lambda: self._wait_unmapped(token, ids, deadline, not viewable,
                                                          next_step=next_step, state=state))

    def _submit(self, token, cursor=None):
        self.measured.emit("hide", (perf_counter()-self._hide_started)*1000)
        discovery = self._discovery.submit(self._discover) if self._session_preferences.window_hover else None
        self._future = self._executor.submit(self._freeze, discovery, cursor)

        def relay(done):
            try:
                self.ready.emit(token, done)
            except RuntimeError:
                pass

        self._future.add_done_callback(relay)

    def _sample_cursor(self):
        try:
            if self._session is None:
                self._session = CaptureSession()
            return self._session.sample_cursor()
        except (OSError, RuntimeError, ValueError):
            self._close_source()
            raise

    def _freeze(self, discovery, cursor):
        begun = perf_counter()
        try:
            if self._session is None:
                self._session = CaptureSession()
            initialized = perf_counter()
            frame = self._session.grab_desktop()
            if cursor is not None:
                frame = replace(frame, cursor=cursor)
            frozen = perf_counter()
        except (OSError, RuntimeError, ValueError):
            self._close_source()
            raise
        windows, elapsed = discovery.result() if discovery is not None else ((), 0)
        return frame, windows, (initialized-begun)*1000, (frozen-initialized)*1000, elapsed

    def _discover(self):
        begun = perf_counter()
        try:
            if self._windows is None:
                self._windows = WindowQuery()
            windows = self._windows.stacking()
            return windows, (perf_counter()-begun)*1000
        except (OSError, RuntimeError):
            self._close_discovery()
            raise

    def _close_discovery(self):
        if self._windows is not None:
            self._windows.close()
            self._windows = None

    def _close_source(self):
        if self._session is not None:
            self._session.close()
            self._session = None

    @Slot(int, object)
    def _receive(self, token, done):
        self._future = None
        if not self._active(token):
            if self.state == State.CLEANUP and not self._closed:
                self.state = State.IDLE
            return
        try:
            self.frame, windows, mss_ms, native_ms, windows_ms = done.result()
            now = perf_counter()
            self.measured.emit("freeze", (now - self._started) * 1000)
            self.measured.emit("native", native_ms)
            self.measured.emit("windows", windows_ms)
            self.measured.emit("mss_init", mss_ms)
            if qt_screen_signature(self.app) != self._screen_snapshot:
                raise ValueError(tr("显示器布局已变化，请重新截图"))
            self.layout = layout = qt_display_layout(self.app, self.frame.topology)
            repeat = self._repeat
            if repeat is not None and (layout != repeat.layout or self.frame.topology != repeat.topology):
                raise ValueError(tr("显示器或缩放已改变，无法准确重截上一次选区"))
            self._hide_visible_content()
            self._clear_delay_indicator()
            self.state = State.SELECTING
            self._paint_pending = True
            conversion = 0
            displays = (repeat.display,) if repeat is not None and repeat.single_display else layout.displays
            for display in displays:
                overlay = self.make_overlay(display, windows)
                if len(displays) > 1:
                    overlay.attach_desktop(layout)
                conversion += overlay.conversion_ms
                self._connect_editor(overlay)
                overlay.painted.connect(lambda: self._painted(now))
                if self._long_hint:
                    hint = QLabel(tr("框选滚动内容，再点击工具栏中的「手动长截图」"), overlay)
                    hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                    style_widget(hint)
                    hint.move(20, 18)
                    hint.adjustSize()
                    hint.show()
            if repeat is not None:
                owner = next(view for view in self.overlays if view.mapping == repeat.display)
                owner.selection.pick(repeat.rect)
                owner.sync_selection()
            # Prepare every native window before mapping any of them.
            for overlay in self.overlays:
                overlay.show()
            cursor = QCursor.pos()
            active = (owner if repeat is not None else
                      next((w for w in self.overlays if w.geometry().contains(cursor)), self.overlays[0]))
            active.activateWindow()
            active.raise_()
            active.setFocus()
            self.measured.emit("conversion", conversion)
            self.measured.emit("overlay_create", (perf_counter()-now)*1000 - conversion)
        except (OSError, RuntimeError, ValueError) as error:
            self._error(error)

    def make_overlay(self, display, windows):
        overlay = EditorOverlay(self.frame, display, windows, (*self._output_tools(), "scroll", "gif"),
                                self._session_preferences, tool_styles=self._tool_styles)
        if self.app.platformName() == "xcb":
            try:
                screen = screen_for_mapping(self.app, display)
                if screen is None:
                    raise ValueError(tr("显示器布局已变化，请重新截图"))
                overlay.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
                overlay.setScreen(screen)
                overlay.setGeometry(screen.geometry())
                xid = int(overlay.winId())
                if self._visibility is None:
                    self._visibility = WindowQuery()
                self._visibility.keep_composited(xid)
                if self._visibility.owned_bounds(xid) != display.physical:
                    self._visibility.configure_owned(xid, display.physical)
                    if self._visibility.owned_bounds(xid) != display.physical:
                        raise ValueError(tr("截图遮罩与显示器的原生边界不匹配"))
            except (OSError, RuntimeError, ValueError):
                overlay.dispose()
                raise
        return overlay

    def _output_tools(self):
        tools = ("save", "pin", "ocr", "qr")
        return (*tools, "quick") if self._session_preferences.quick_enabled else tools

    def _connect_editor(self, overlay):
        self.overlays.append(overlay)
        overlay.cancelled.connect(self.cancel)
        overlay.confirmed.connect(lambda _rect, view=overlay: self._copy(view))
        overlay.selection_changed.connect(lambda rect, view=overlay: self._selected(view, rect))
        overlay.editing.connect(self._editing)
        overlay.preview_changed.connect(lambda view=overlay: self._update_previews(view))
        overlay.failed.connect(
            lambda error, view=overlay: QTimer.singleShot(
                0, self, lambda: self._error(error) if view in self.overlays else None))
        overlay.render_measured.connect(lambda ms: self.measured.emit("render", ms))
        overlay.action.connect(lambda action, view=overlay: self._output(view, action))

    def _show_result(self, snapshot):
        self.result = ResultWindow(snapshot, self._output_tools(), self._session_preferences,
                                   tool_styles=self._tool_styles)
        self._connect_editor(self.result.editor)
        self.state = State.EDITING
        self.result.show()
        self.result.activateWindow()
        self.result.editor.setFocus()

    def _snapshot(self, overlay):
        if overlay.docked:
            return overlay.snapshot.with_document(overlay.document)
        if self.layout is None or self.frame is None:
            return None
        rect = overlay.selection.rect
        region = CaptureRegion(rect, self.frame.topology, self.layout)
        if rect.width * rect.height * 3 + overlay.document.estimated_bytes() > RECENT_BYTES:
            return RecentCapture(region, rect, None, None)
        pixels = self.frame.crop(rect)
        pixels.setflags(write=False)
        return RecentCapture(region, rect, pixels, overlay.document.clone())

    def _painted(self, started):
        if not self._paint_pending:
            return
        self._paint_pending = False
        now = perf_counter()
        self.measured.emit("paint", (now - started) * 1000)
        self.measured.emit("entry", (now - self._started) * 1000)

    def _update_previews(self, overlay):
        for other in self.overlays:
            if other.preview_owner is overlay:
                other.update()

    def _selected(self, overlay, rect):
        if rect is not None:
            overlay.preview_owner = None
            for other in self.overlays:
                if other is overlay:
                    continue
                if other.selection.rect is not None:
                    other.selection.rect = None
                    other.toolbar.place()
                other.preview_owner = overlay if intersection(rect, other.mapping.physical) else None
                other.hover = None
                other.update()
        else:
            for other in self.overlays:
                if other.preview_owner is overlay:
                    other.preview_owner = None
                    other.update()
        self.state = State.ADJUSTING if any(view.selection.rect for view in self.overlays) else State.SELECTING

    def _editing(self, mode):
        if self.state in (State.CLEANUP, State.IDLE):
            return
        self.state = {"text": State.TEXT, "edit": State.EDITING, "region": State.ADJUSTING}[mode]
        locked = next((view for view in self.overlays if view._lock_region), None)
        for view in self.overlays:
            view.blocked = locked is not None and locked is not view

    def _copy(self, overlay):
        self._output(overlay, "copy")

    def _begin_scroll(self, overlay):
        if overlay.docked or overlay.document.items or self.frame is None or self.layout is None:
            return
        region = CaptureRegion(overlay.selection.rect, self.frame.topology, self.layout)
        if not region.single_display:
            self._warn(ValueError(tr("长截图与 GIF 需要同一屏幕内的选区")))
            return
        prefs = self._session_preferences
        if region.rect.width < 24 or region.rect.height-prefs.scroll_header-prefs.scroll_footer < 48:
            self._warn(ValueError(tr("滚动内容区域至少需要 24 × 48 物理像素，请调整选区或固定栏")))
            return
        # A compositor can still return the old overlay after X11 confirms it was unmapped.
        job = ScrollJob(initial=self.frame.crop(region.rect, include_cursor=False), cadence=prefs.scroll_interval/1000,
                        header=prefs.scroll_header, footer=prefs.scroll_footer,
                        measured=lambda key, ms: self.measured.emit(f"scroll_{key}", ms))
        try:
            panel = ScrollPanel(region, job, prefs.toolbar_scale, prefs)
        except ValueError as error:
            self._warn(error)
            return
        self.scroll_panel, self.scroll_job = panel, job
        panel.request.connect(lambda mode: self.cancel() if mode == "cancel" else job.request(mode))
        self._prepare_live(lambda token: self._show_scroll(token, region, job))

    def _prepare_live(self, next_step):
        self._generation += 1
        token = self._generation
        self.state = State.LIVE_PREPARE
        ids = [int(view.winId()) for view in self.overlays]
        for view in self.overlays:
            view.dispose()
        self.overlays.clear()
        self.frame = None
        self._wait_unmapped(token, ids, perf_counter()+.6, next_step=next_step, state=State.LIVE_PREPARE)

    def _show_scroll(self, token, region, job):
        try:
            self.scroll_panel.show_safe()
        except (OSError, ValueError, RuntimeError) as error:
            self._error(error)
            return
        QTimer.singleShot(20, self, lambda: self._launch_scroll(token, region, job))

    def _launch_scroll(self, token, region, job):
        if not self._active(token, State.LIVE_PREPARE):
            return
        self.state = State.SCROLLING

        def capture():
            if self._session is None:
                self._session = CaptureSession()
            return self._session.grab_region(region.rect, expected=region.topology).pixels

        def run():
            try:
                return region, job.run(capture)
            except (OSError, RuntimeError):
                self._close_source()
                raise

        def relay(done):
            try:
                self.scroll_ready.emit(token, done)
            except RuntimeError:
                pass

        self._future = self._executor.submit(run)
        self._future.add_done_callback(relay)

    @Slot(int, object)
    def _receive_scroll(self, token, done):
        self._future = None
        if not self._active(token, State.SCROLLING):
            if self.state == State.CLEANUP and not self._closed:
                self.state = State.IDLE
            return
        try:
            region, result = done.result()
            self._close_scroll()
            if result is None:
                self.cancel()
                return
            view = region.rect
            bounds = PixelRect(view.left, view.top, view.right, view.top + len(result.pixels))
            self._show_result(RecentCapture(region, bounds, result.pixels, AnnotationDocument(), result.partial))
        except (OSError, ValueError, RuntimeError) as error:
            self._error(error)

    def _close_scroll(self):
        if self.scroll_job is not None:
            self.scroll_job.request("cancel")
            self.scroll_job = None
        if self.scroll_panel is not None:
            self._retire(*self.scroll_panel.windows())
            self.scroll_panel.dispose()
            self.scroll_panel = None

    def _begin_gif(self, overlay):
        if overlay.docked or overlay.document.items or self.frame is None or self.layout is None:
            return
        region = CaptureRegion(overlay.selection.rect, self.frame.topology, self.layout)
        if not region.single_display:
            self._warn(ValueError(tr("长截图与 GIF 需要同一屏幕内的选区")))
            return
        ffmpeg = ffmpeg_path()
        if ffmpeg is None or region.rect.width * region.rect.height > MAX_PIXELS:
            self._warn(tr("GIF 录制需要本机 FFmpeg") if ffmpeg is None else tr("GIF 选区最多为 2,073,600 物理像素"))
            return
        job = GifJob(self.storage or Storage(), self._session_preferences, ffmpeg=ffmpeg,
                     measured=lambda key, ms: self.measured.emit(f"gif_{key}", ms))
        try:
            self.gif_panel = GifPanel(region, job, self._session_preferences.toolbar_scale)
        except ValueError as error:
            self._warn(error)
            return
        self.gif_job = job
        self.gif_panel.request.connect(lambda mode: self.cancel() if mode == "cancel" else job.request(mode))
        self._prepare_live(lambda token: self._launch_gif(token, region, job))

    def _launch_gif(self, token, region, job):
        try:
            self.gif_panel.show_safe()
        except (OSError, ValueError, RuntimeError) as error:
            self._error(error)
            return
        self.state = State.GIF_RECORDING
        include_cursor = self._session_preferences.gif_cursor

        def capture():
            try:
                if self._session is None:
                    self._session = CaptureSession()
                frame = self._session.grab_region(region.rect, expected=region.topology)
                if include_cursor:
                    return replace(frame, cursor=self._session.sample_cursor()).crop(region.rect, copy=False)
                return frame.pixels
            except (OSError, RuntimeError):
                self._close_source()
                raise

        def relay(done):
            try:
                self.gif_ready.emit(token, done)
            except RuntimeError:
                if not done.exception() and (result := done.result()) is not None:
                    result.close()

        self._gif_future = self._future = self._executor.submit(job.run, capture)
        self._future.add_done_callback(relay)

    @Slot(int, object)
    def _receive_gif(self, token, done):
        self._gif_future = self._future = None
        if not self._active(token, State.GIF_RECORDING):
            if not done.exception() and (result := done.result()) is not None:
                result.close()
            if self.state == State.CLEANUP and not self._closed:
                self.state = State.IDLE
            return
        try:
            self.gif_result = done.result()
            if self.gif_result is None:
                self.cancel()
                return
            self._dispose_gif_panel()
            self.gif_preview = GifPreview(self.gif_result)
            self.state = State.GIF_PREVIEW
            self.gif_preview.finished.connect(self.cancel)
            self.gif_preview.save_requested.connect(self._save_gif)
            self.gif_preview.show()
        except (OSError, ValueError, RuntimeError) as error:
            self._error(error)

    def _save_gif(self):
        prefs = self._session_preferences
        try:
            root = default_directory(prefs)
            if prefs.save_directory:
                available_directory(root)
            path, _ = QFileDialog.getSaveFileName(self.gif_preview, tr("保存 GIF"),
                                                  str((root if root.is_dir() else root.parent)/suggest_name()),
                                                  tr("GIF 动图 (*.gif)"),
                                                  options=QFileDialog.Option.DontConfirmOverwrite)
            if not path or self.state != State.GIF_PREVIEW:
                return
            path = Path(path)
            if path.suffix.casefold() != ".gif":
                path = Path(str(path) + ".gif")
            with self.gif_result.path.open("rb") as source:
                write_exclusive(path, lambda target: copyfileobj(source, target, 1024**2),
                                reserve=self.gif_result.path.stat().st_size)
            self.cancel()
            self.feedback.emit("gif-save", tr("已保存 GIF"), False)
        except (OSError, ValueError) as error:
            self._warn(error)

    def _dispose_gif_panel(self):
        if self.gif_panel is not None:
            self._retire(*self.gif_panel.windows())
            self.gif_panel.dispose()
            self.gif_panel = None

    def _close_gif(self):
        if self.gif_job is not None:
            self.gif_job.request("cancel")
            self.gif_job = None
        self._dispose_gif_panel()
        if self.gif_preview is not None:
            self._retire(self.gif_preview)
            self.gif_preview.movie.stop()
            self.gif_preview.hide()
            self.gif_preview.deleteLater()
            self.gif_preview = None
        if self.gif_result is not None:
            self.gif_result.close()
            self.gif_result = None

    def _retire(self, *windows):
        if self.app.platformName() == "xcb":
            self._retired_ids.update(int(window.winId()) for window in windows
                                     if window.testAttribute(Qt.WidgetAttribute.WA_WState_Created))

    def _resume_editor(self, overlay, previous, hidden):
        self.state = previous
        for view in hidden:
            view.show()
        if hidden:
            self.app.sync()

        def focus():
            if self.state == previous and overlay in self.overlays and overlay.isVisible():
                if hidden:
                    overlay.raise_()
                    overlay.activateWindow()
                overlay.setFocus()

        focus()
        if hidden:
            # Mutter can finish restoring focus from the managed dialog after it has closed.
            QTimer.singleShot(20, self, focus)

    def _output(self, overlay, action):
        if overlay not in self.overlays or self.state == State.OUTPUT:
            return
        if action == "scroll":
            self._begin_scroll(overlay)
            return
        if action == "gif":
            self._begin_gif(overlay)
            return
        previous = self.state
        self.state = State.OUTPUT
        hidden = ()
        try:
            path = None
            if action == "save":
                if self.storage is not None:
                    overlay.save_folder = self.storage.last_save(overlay.preferences)
                if not overlay.docked:
                    # A managed dialog cannot reliably cover override-redirect capture windows.
                    hidden = tuple(view for view in self.overlays if view.isVisible())
                    for view in hidden:
                        view.hide()
                    if hidden:
                        self.app.sync()
                path = choose_destination(overlay)
            if overlay not in self.overlays:
                return
            if action == "save" and path is None:
                self._resume_editor(overlay, previous, hidden)
                return
            image = overlay.composed()
            started = perf_counter()
            if action == "copy":
                self.app.clipboard().setImage(image)
                self.measured.emit("clipboard", (perf_counter() - started) * 1000)
            elif action == "save":
                save_image(image, path, quality=overlay.preferences.jpeg_quality)
                if self.storage is not None and overlay.preferences.remember_save_directory:
                    try:
                        self.storage.record_save(path.parent)
                    except OSError as error:
                        self._warn(tr("截图已保存，无法记住该目录：{v0}", v0=error))
            elif action == "quick":
                quick_save(image, preferences=overlay.preferences)
            if action == "pin":
                region = (overlay.snapshot.region if overlay.docked else
                          CaptureRegion(overlay.selection.rect, self.frame.topology, self.layout)
                          if self.layout is not None else None)
                self.pins.add(image, overlay.preferences, region=region)
            elif action == "ocr":
                self._open_ocr(image)
            elif action == "qr":
                self._open_qr(image)
            snapshot = self._snapshot(overlay)
            if snapshot is not None:
                self.recent = snapshot
            self.cancel()
            if self.storage is not None and overlay.preferences.backup_screenshots:
                try:
                    self.storage.backup_image(overlay.preferences, image)
                except (OSError, ValueError) as error:
                    self._warn(tr("无法备份截图：{v0}", v0=error))
            messages = {"copy": tr("已复制截图"), "save": tr("已保存截图"), "quick": tr("已快速保存"), "pin": tr("已贴图")}
            if action in messages:
                self.feedback.emit(action, messages[action], False)
        except OSError as error:
            if action in ("save", "quick") and overlay in self.overlays:
                self._resume_editor(overlay, previous, hidden)
                self._warn(tr("文件已存在，请使用其他名称") if isinstance(error, FileExistsError) else error)
            else:
                self._error(error)
        except (RuntimeError, ValueError) as error:
            self._error(error)

    def _open_ocr(self, image):
        dialog = OcrDialog(self.app, image, self._session_preferences, self.ocr_config, self.ocr_vault)
        self.ocr_windows.add(dialog)
        dialog.destroyed.connect(lambda: self.ocr_windows.discard(dialog))
        dialog.measured.connect(lambda ms: self.measured.emit("ocr", ms))
        dialog.show()

    def _open_qr(self, image):
        dialog = QrDialog(self.app, image)
        self.ocr_windows.add(dialog)
        dialog.destroyed.connect(lambda: self.ocr_windows.discard(dialog))
        dialog.show()

    def pin_clipboard(self):
        if self.busy or self._closed:
            return
        try:
            self.pins.from_clipboard(self.preferences)
            self.feedback.emit("pin", tr("已贴图"), False)
        except (OSError, RuntimeError, ValueError) as error:
            self._error(error)

    def restore_pin(self):
        if self.busy or self._closed:
            return
        try:
            self.pins.restore(self.preferences)
        except (OSError, RuntimeError, ValueError) as error:
            self._warn(error)

    def _error(self, error):
        self.cancel()
        self._warn(error)

    def _warn(self, error):
        if self.notices is not None and self.notices.publish("error", str(error), important=True):
            return
        if self._alert is not None:
            self._alert.setText(str(error))
            self._alert.show()
            return
        alert = QMessageBox(QMessageBox.Icon.Warning, APP_NAME, str(error))
        alert.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        style_widget(alert)
        alert.finished.connect(lambda: setattr(self, "_alert", None))
        self._alert = alert
        alert.show()

    def cancel(self):
        if self.state == State.IDLE:
            return
        self._clear_delay_indicator()
        self._layout_check.stop()
        self._screen_snapshot = None
        self._generation += 1
        self.state = State.CLEANUP
        self._close_scroll()
        self._close_gif()
        result, self.result = self.result, None
        if result is not None:
            self._retire(result)
            result.hide()
            result.deleteLater()
        self._retire(*(overlay for overlay in self.overlays if overlay.isWindow()))
        for overlay in self.overlays:
            dismiss_destination(overlay)
            overlay.dispose()
        self.overlays.clear()
        self.frame = None
        self.layout = None
        self._repeat = None
        self._long_hint = False
        if not self._closed:
            for widget in self._restore:
                widget.show()
        self._restore.clear()
        if self._future is None:
            self.state = State.IDLE

    def close(self, *, wait=False):
        if self._closed:
            return
        self._closed = True
        self.cancel()
        if self._alert is not None:
            self._alert.close()
        self.clear_recent()
        for dialog in tuple(self.ocr_windows):
            if wait:
                dialog.shutdown()
            else:
                dialog.close()
        self.pins.close()
        if self._visibility is not None:
            self._visibility.close()
            self._visibility = None
        self._executor.submit(self._close_source)
        self._discovery.submit(self._close_discovery)
        self._executor.shutdown(wait=wait)
        self._discovery.shutdown(wait=wait)
        if wait and self._gif_future is not None and not self._gif_future.exception():
            if (result := self._gif_future.result()) is not None:
                result.close()
