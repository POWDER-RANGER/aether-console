"""SYNTHETIC tests for the Dock runner wiring: per-step holds, runner outcome labels, run records,
the stock-target frame geometry and key map, and the recorder's region source.

No game, window, controller or ffmpeg: pure functions and hand-made images only. Passing these says the
wiring is bounded and never reports a clear; it says nothing about live play.
"""

import sys
import tempfile
import time
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval"), str(ROOT / "agent-eval" / "live")]

import dock_plan as dp  # noqa: E402
import game_target as gt  # noqa: E402
import hold_control as hc  # noqa: E402
import recorder as rc  # noqa: E402
import run_record as rr  # noqa: E402

# ---------------------------------------------------------------- holds per route step


def test_crawl_holds_until_cut_with_cap_and_floor():
    spec = dp.hold_spec("Crawl through pipe", "DPAD_UP", 4.75)
    assert spec.max_s == dp.CRAWL_MAX_S <= hc.MAX_HOLD_S
    assert spec.min_s == dp.CRAWL_MIN_S > 0
    assert "cut" in spec.reason


def test_other_steps_hold_for_route_time():
    spec = dp.hold_spec("Cross entry passage", "DPAD_RIGHT", 1.38)
    assert (spec.max_s, spec.min_s, spec.action) == (1.38, 0.0, "DPAD_RIGHT")


def test_crawl_release_ignored_before_floor_then_honoured():
    """SYNTHETIC clock: a cut seen while entering the pipe does not end the crawl."""
    spec = dp.hold_spec("Crawl through pipe", "DPAD_UP", 4.75)
    cut = {"seen": True}
    run = hc.HoldRun(spec, {"stop": lambda: False}, release=lambda: cut["seen"])
    run.begin(0.0)
    assert run.step(0.5) is None  # cut at 0.5 s is inside the floor
    assert run.step(1.2) == "released"


def test_crawl_abort_beats_release_and_cap_stops_it():
    spec = dp.hold_spec("Crawl through pipe", "DPAD_UP", 4.75)
    run = hc.HoldRun(spec, {"scene": lambda: True}, release=lambda: True)
    run.begin(0.0)
    assert run.step(2.0) == "abort:scene"
    run = hc.HoldRun(spec, {"scene": lambda: False}, release=lambda: False)
    run.begin(0.0)
    assert run.step(dp.CRAWL_MAX_S) == "cap"


# ---------------------------------------------------------------- runner outcome


@pytest.mark.parametrize(
    ("why", "index", "total", "expected"),
    [
        (None, 15, 15, "route_end"),
        (None, 7, 15, "incomplete"),
        ("stall_15s", 9, 15, "stopped:stall_15s"),
        ("alert", 12, 15, "stopped:alert"),
        ("focus_loss", 15, 15, "stopped:focus_loss"),
    ],  # fmt: skip
)
def test_outcome_labels(why, index, total, expected):
    assert dp.outcome_of(why, index, total) == expected


def test_outcome_never_claims_a_clear():
    labels = {dp.outcome_of(w, i, 15) for w in (None, "cap", "alert", "stop_file") for i in (0, 9, 15)}
    assert not any("clear" in s or "heliport" in s.lower() for s in labels)


def test_runner_record_lands_outside_repo_and_compares():
    # pytest's basetemp is inside the repo, which run records refuse; use the system temp folder.
    tmp_path = Path(tempfile.mkdtemp(prefix="aether-run-records-"))
    models = [rr.ModelUse("policy", "none", "none", {"brain": "revised scripted route, no model load"})]
    for outcome in ("stopped:stall_15s", "route_end", "stopped:stall_15s"):
        p = rr.write_record("mgs1-cargo-dock", "dock_runner-revised", models, outcome, root=tmp_path,
                            extra={"target": "stock"})  # fmt: skip
        assert tmp_path.resolve() in p.resolve().parents
    assert rr.compare(tmp_path, "mgs1-cargo-dock") == {"policy=none": {"stopped:stall_15s": 2, "route_end": 1}}
    with pytest.raises(ValueError):
        rr.write_record("mgs1-cargo-dock", "dock_runner-revised", models, "route_end", root=ROOT / "evidence")


# ---------------------------------------------------------------- stock target geometry and keys


@pytest.mark.parametrize(
    ("size", "box"),
    [
        ((1920, 1080), (240, 0, 1680, 1080)),
        ((800, 600), (0, 0, 800, 600)),
        ((1914, 1045), (260, 0, 1653, 1045)),
        ((1000, 1000), (0, 0, 1000, 1000)),
    ],  # fmt: skip
)
def test_content_box_is_centred_4_by_3(size, box):
    assert gt.content_box(*size) == box


def test_content_box_rejects_empty():
    with pytest.raises(ValueError):
        gt.content_box(0, 600)


def test_normalize_crops_pillarbox_and_resizes():
    """SYNTHETIC frame: black bars either side of a white 4:3 picture."""
    im = Image.new("RGB", (1920, 1080), "black")
    im.paste(Image.new("RGB", (1440, 1080), "white"), (240, 0))
    out = gt.normalize(im)
    assert out.size == gt.FRAME
    assert out.getextrema() == ((255, 255),) * 3


def test_both_targets_keep_backslash_for_right():
    """Live 2026-12-10: on the stock install the Right arrow (39) did not move Snake; Backslash (220) did.
    Dock attempts 1-2 sent 39 and no RIGHT step moved him. Guard against that mapping coming back."""
    keys = {"DPAD_UP": 38, "DPAD_DOWN": 40, "DPAD_LEFT": 37, "DPAD_RIGHT": 220, "SOUTH": 16, "KNOCK": 32}
    for target in (gt.Stock(), gt.RouteCopy()):
        assert gt.keymap(keys, target) == keys
        assert target.right_vk == 220


def test_keymap_overrides_only_right_and_copies():
    class Other:
        right_vk = 99

    keys = {"DPAD_RIGHT": 220, "DPAD_LEFT": 37}
    assert gt.keymap(keys, Other()) == {"DPAD_RIGHT": 99, "DPAD_LEFT": 37}
    assert keys["DPAD_RIGHT"] == 220  # input not mutated


def test_target_names():
    assert gt.get("route").name == "route" and gt.get("stock").name == "stock"
    with pytest.raises(ValueError):
        gt.get("launcher")


# ---------------------------------------------------------------- recorder source


def test_recorder_title_source_unchanged():
    assert rc.source_args("Game") == ["-i", "title=Game"]


def test_recorder_region_rounds_to_even():
    assert rc.source_args("Game", (240, 0, 1441, 1081)) == [
        "-offset_x", "240", "-offset_y", "0", "-video_size", "1440x1080", "-i", "desktop",
    ]  # fmt: skip


def test_recorder_region_rejects_empty():
    with pytest.raises(ValueError):
        rc.source_args("Game", (0, 0, 1, 900))


# ---------------------------------------------------------------- frame feed (SYNTHETIC frames and clock)


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _feed(frames, clock):
    """frames: list of (value, label) or an exception; motion = absolute difference of values."""
    it = iter(frames)

    def grab():
        v = next(it)
        if isinstance(v, Exception):
            raise v
        return v

    return dp.FrameFeed(grab, lambda v: "alert" if v < 0 else "play", lambda a, b: abs(a - b), clock=clock)


def test_feed_tracks_change_stall_and_cut():
    clock = _Clock()
    feed = _feed([0.0, 0.001, 0.01, 0.5], clock)
    feed.tick()
    clock.t = 5.0
    feed.tick()  # 0.001 change: below the movement threshold, stall clock not reset
    assert feed.stalled(4.0) and not feed.cut_since(0.0)
    clock.t = 6.0
    feed.tick()  # 0.009 change: movement
    assert not feed.stalled(4.0) and feed.last_change == 6.0
    clock.t = 7.0
    feed.tick()  # 0.49 change: camera cut
    assert feed.cut_since(6.5) and not feed.cut_since(7.0)
    assert feed.latest()[1:] == ("play", 4)


def test_feed_keeps_last_frame_when_pixels_are_refused():
    clock = _Clock()
    feed = _feed([0.2, RuntimeError("not foreground"), -1.0], clock)
    assert feed.tick() and not feed.tick()
    assert feed.error and feed.latest() == (0.2, "play", 1)
    assert feed.tick() and feed.error is None and feed.latest()[1] == "alert"


def test_feed_wait_newer_times_out_without_frames():
    feed = _feed([0.0], time.monotonic)
    assert feed.wait_newer(0, timeout=0.05) is None
    feed.tick()
    assert feed.wait_newer(0, timeout=0.05)[2] == 1


def test_feed_thread_starts_and_stops():
    import itertools

    values = itertools.count()
    feed = dp.FrameFeed(lambda: float(next(values)), lambda v: "play", lambda a, b: abs(a - b)).start()
    assert feed.wait_newer(0, timeout=2.0) is not None
    feed.stop()
    seq = feed.seq
    time.sleep(0.05)
    assert feed.seq == seq  # stopped
