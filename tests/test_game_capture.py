"""The capture seam with a stand-in WGC session: backend choice, fallback, last-frame and rebind behaviour.

The real WGC session needs a real window on a real desktop; here the session is a fake that hands over
synthetic frames, and the screen grab is a fake that returns a marked image.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import game_capture  # noqa: E402
from PIL import Image  # noqa: E402

FALLBACK = Image.new("RGB", (4, 3), (9, 9, 9))


class FakeControl:
    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


class FakeSession:
    """Stands in for the windows-capture session: the test feeds frames and closure."""

    def __init__(self):
        self.controls = []

    def __call__(self, hwnd, on_frame, on_closed):
        self.hwnd, self.on_frame, self.on_closed = hwnd, on_frame, on_closed
        control = FakeControl()
        self.controls.append(control)
        return control

    def feed(self, width=4, height=3, red=200):
        buffer = bytes([0, 0, red, 255] * (width * height))  # BGRA: a solid red frame
        self.on_frame(SimpleNamespace(width=width, height=height, frame_buffer=buffer))


def broken_factory(hwnd, on_frame, on_closed):
    raise RuntimeError("capture unavailable")


def capture(monkeypatch, factory):
    monkeypatch.setattr(game_capture.ScreenGrab, "grab", lambda self, hwnd: FALLBACK.copy())
    return game_capture.GameCapture(111, wgc_factory=factory)


def test_wgc_answers_once_a_frame_arrives_and_screen_grab_before(monkeypatch):
    session = FakeSession()
    cap = capture(monkeypatch, session)
    assert cap.backend == "windows-graphics-capture"
    assert cap.grab(111).getpixel((0, 0)) == (9, 9, 9)  # no frame yet: the fallback answers this call
    session.feed()
    image = cap.grab(111)
    assert image.size == (4, 3) and image.getpixel((0, 0)) == (200, 0, 0)  # BGRA became RGB


def test_the_last_frame_is_served_when_no_new_one_comes(monkeypatch):
    session = FakeSession()
    cap = capture(monkeypatch, session)
    session.feed(red=77)
    assert cap.grab(111).getpixel((0, 0)) == (77, 0, 0)
    assert cap.grab(111).getpixel((0, 0)) == (77, 0, 0)  # minimized: the same frame stands


def test_a_closed_session_falls_back_and_stays_fallen(monkeypatch):
    session = FakeSession()
    cap = capture(monkeypatch, session)
    session.feed()
    session.on_closed()
    assert cap.grab(111).getpixel((0, 0)) == (9, 9, 9)
    session.feed(red=55)  # a stray frame on the dead session changes nothing
    assert cap.grab(111).getpixel((0, 0)) == (9, 9, 9)


def test_an_unavailable_capture_is_the_screen_grab_from_the_start(monkeypatch):
    cap = capture(monkeypatch, broken_factory)
    assert cap.backend == "screen-grab"
    assert cap.grab(111).getpixel((0, 0)) == (9, 9, 9)


def test_rebinding_moves_the_session_to_the_new_window(monkeypatch):
    session = FakeSession()
    cap = capture(monkeypatch, session)
    cap.grab(222)
    assert session.hwnd == 222 and session.controls[0].stopped
    session.feed(red=33)
    assert cap.grab(222).getpixel((0, 0)) == (33, 0, 0)
    cap.close()
    assert session.controls[-1].stopped
