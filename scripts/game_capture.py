"""The game's picture, captured from its window rather than from the screen.

The console's picture used to come from PIL.ImageGrab over the window's rectangle: whatever happened to be
on the screen at those coordinates, a few frames a second, and nothing at all once another window covered
the game. Windows Graphics Capture reads the game's own surface from the compositor instead, so covering
windows do not matter and frames arrive as the game presents them. Two limits shape the fallback: a
minimized window produces no new frames (the last one is served, which is the game's picture as it was),
and an exclusive-fullscreen window captures black (the console already requires windowed or borderless).

GameCapture is the seam the console consumes: WGC when a session can be held on the window, the old screen
grab when it cannot -- capture unsupported, the package missing, the session closed. Either way the caller
gets a PIL Image of the game's picture over its window rectangle, exactly what the screen grab returned.
"""

from __future__ import annotations

import threading

from PIL import Image, ImageGrab


class ScreenGrab:
    """The original capture: the screen's pixels inside the window's rectangle."""

    name = "screen-grab"

    def grab(self, hwnd):
        import native_view  # Windows only; tests replace this method and never import it

        user = native_view.user
        if not hwnd or not user.IsWindow(hwnd):
            return None
        try:
            left, top, width, height = native_view.bounds(hwnd)
            return ImageGrab.grab((left, top, left + width, top + height), all_screens=True)
        except OSError:
            return None

    def close(self):
        pass


def _wgc_session(hwnd, on_frame, on_closed):
    """Start a free-threaded windows-capture session on one window. Imported lazily: the package is an
    optional Windows extra, and its absence must never break the console."""
    from windows_capture import WindowsCapture

    capture = WindowsCapture(cursor_capture=False, draw_border=False, window_hwnd=int(hwnd))

    @capture.event
    def on_frame_arrived(frame, _control):
        on_frame(frame)

    @capture.event
    def on_closed():
        on_closed()

    return capture.start_free_threaded()


class WgcBackend:
    """One WGC session on the game window; the newest frame is kept, so a minimized game serves its last."""

    name = "windows-graphics-capture"

    def __init__(self, hwnd, session_factory=_wgc_session):
        self._factory = session_factory
        self._lock = threading.Lock()
        self._latest = None  # (width, height, bytes) of the newest frame, BGRA
        self._control = None
        self._dead = False
        self.hwnd = None
        self.set_hwnd(hwnd)

    def set_hwnd(self, hwnd):
        self._stop_session()
        self.hwnd = hwnd
        self._latest = None
        self._dead = False
        try:
            self._control = self._factory(hwnd, self._take_frame, self._session_closed)
        except Exception:
            self._dead = True
            self._control = None

    def _take_frame(self, frame):
        try:
            buffer = frame.frame_buffer
            data = buffer.tobytes() if hasattr(buffer, "tobytes") else bytes(buffer)
            taken = (int(frame.width), int(frame.height), data)
        except Exception:
            return  # an unusable frame is skipped; the previous one still stands
        with self._lock:
            self._latest = taken

    def _session_closed(self):
        self._dead = True

    def _stop_session(self):
        control, self._control = self._control, None
        if control is not None:
            try:
                control.stop()
            except Exception:
                pass

    @property
    def live(self):
        return not self._dead and self._control is not None

    def grab(self):
        """The newest frame as a PIL Image, or None when no frame has arrived yet."""
        with self._lock:
            latest = self._latest
        if latest is None:
            return None
        width, height, data = latest
        return Image.frombytes("RGBA", (width, height), data, "raw", "BGRA").convert("RGB")

    def close(self):
        self._stop_session()
        self._dead = True


class GameCapture:
    """What the console asks for the game's picture: WGC first, screen grab behind it."""

    def __init__(self, hwnd, wgc_factory=_wgc_session):
        self._grab = ScreenGrab()
        self._wgc = None
        self.hwnd = hwnd
        try:
            wgc = WgcBackend(hwnd, wgc_factory)
            self._wgc = wgc if wgc.live else None
        except Exception:
            self._wgc = None

    @property
    def backend(self):
        return self._wgc.name if self._wgc is not None else self._grab.name

    def set_hwnd(self, hwnd):
        self.hwnd = hwnd
        if self._wgc is not None:
            self._wgc.set_hwnd(hwnd)
            if not self._wgc.live:
                self._wgc = None

    def grab(self, hwnd):
        """The game's picture now. A live WGC session that has a frame answers; anything else falls back
        to the screen grab for this call (a session that died mid-game is dropped, not retried per frame)."""
        if hwnd != self.hwnd:
            self.set_hwnd(hwnd)
        if self._wgc is not None:
            if not self._wgc.live:
                self._wgc = None
            else:
                image = self._wgc.grab()
                if image is not None:
                    return image
        return self._grab.grab(hwnd)

    def close(self):
        if self._wgc is not None:
            self._wgc.close()
            self._wgc = None
