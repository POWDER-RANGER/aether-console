import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageGrab

PROBE = Path(__file__).resolve().parent.parent / "scripts" / "stable-launch-probe.py"


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.setattr("sys.path", list(sys.path))
    return runpy.run_path(str(PROBE))


def mock_game(monkeypatch, *, windows=None, foreground=10, scenes=None, size=(800, 600)):
    actual_windows = [(10, "Metal Gear Solid PC", True, False)] if windows is None else windows
    color = iter(range(80, 130))
    scripted = scenes or ["play"]
    remaining = iter(scripted)
    capture_count = []

    def capture(**_):
        capture_count.append(1)
        level = next(color, 129)
        frame = Image.new("RGB", size, color=(level, 3, 7))
        frame.paste((200, 190, 175), (0, 0, size[0] // 2, size[1] // 2))
        return frame

    monkeypatch.setitem(
        sys.modules,
        "mgs_window",
        SimpleNamespace(
            exact=lambda h: h == 10,
            pid=lambda _: 11,
            title=lambda _: "Metal Gear Solid PC",
            u=SimpleNamespace(GetForegroundWindow=lambda: foreground, GetAncestor=lambda h, _: h),
            windows=lambda: actual_windows,
        ),
    )
    monkeypatch.setattr(ImageGrab, "grab", capture)
    monkeypatch.setitem(
        sys.modules,
        "probe_mgs_frame",
        SimpleNamespace(inspect=lambda _: (SimpleNamespace(right=size[0], bottom=size[1]), SimpleNamespace(x=0, y=0))),
    )
    monkeypatch.setitem(
        sys.modules, "scene_watch", SimpleNamespace(classify=lambda im: {"label": next(remaining, scripted[-1])})
    )
    return capture_count


def test_passes_only_after_advancing_pixels_on_exact_foreground_window(probe, monkeypatch):
    count = mock_game(monkeypatch)
    actual = probe["observe"](11, 0.6)
    assert actual["status"] == "WINDOW_READY"
    assert actual["window"]["hwnd"] == 10
    assert len(count) == 2


@pytest.mark.parametrize(
    ("pid", "kwargs", "status", "can_capture"),
    [
        (12, {}, "NO_GAME_WINDOW", False),
        (11, {"foreground": 99}, "GAME_NOT_FOREGROUND", False),
        (11, {"scenes": ["black"]}, "BLACK_FRAME", True),
        (11, {"size": (640, 480)}, "UNEXPECTED_FRAME_SIZE", True),
        (
            11,
            {"windows": [(10, "Metal Gear Solid PC", True, False), (12, "Metal Gear Solid PC", True, False)]},
            "AMBIGUOUS_WINDOW",
            False,
        ),
    ],
)
def test_reports_specific_refusals(probe, monkeypatch, pid, kwargs, status, can_capture):
    count = mock_game(monkeypatch, **kwargs)
    assert probe["observe"](pid, 0.04)["status"] == status
    assert bool(count) is can_capture


def test_one_nonblack_frame_is_not_ready(probe):
    visual = probe["_visual_status"]
    assert visual("play", b"a", None) == "STATIC_OR_UNCONFIRMED_FRAME"
    assert visual("play", b"a", b"a") == "STATIC_OR_UNCONFIRMED_FRAME"
    assert visual("black", b"b", b"a") == "BLACK_FRAME"


@pytest.mark.parametrize("target", [10, 99])
def test_visible_fallback_refuses_occluded_window(probe, target):
    grabber = SimpleNamespace(grab=lambda **kwargs: kwargs["bbox"])
    user = SimpleNamespace(WindowFromPoint=lambda _: target, GetForegroundWindow=lambda: 10)
    dimensions = SimpleNamespace(right=800, bottom=600)
    origin = SimpleNamespace(x=20, y=30)
    if target == 10:
        assert probe["visible_pixels"](user, 10, dimensions, origin, grabber) == (20, 30, 820, 630)
    else:
        with pytest.raises(RuntimeError, match="obscured"):
            probe["visible_pixels"](user, 10, dimensions, origin, grabber)
