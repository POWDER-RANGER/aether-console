"""Repeated captures: the game draws ~30 fps, capture runs at up to 120 Hz. SYNTHETIC frames, fake clock."""

import sys
import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from aether.perception.frame_buffer import FrameBuffer, same_picture
from aether.perception.pipeline import PerceptionPipeline
from aether.runtime.topics import TopicBus
from prrex.backends.base import NullReflex
from prrex.runtime import ReflexLoop
from prrex.supervisor.planner import Planner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-eval" / "live"))

import dock_plan as dp  # noqa: E402


def picture(n, size=(60, 80)):
    im = np.zeros((*size, 3), dtype=np.uint8)
    im[n % size[0], n % size[1]] = (255, 255, 255)  # one pixel tells game frames apart
    return im


def captures_at_120hz(game_frames, fps=30, rate=120):
    """(t, image) for a capture running at `rate` over a game drawing at `fps`."""
    per = rate // fps
    return [((i * per + k) / rate, picture(i)) for i in range(game_frames) for k in range(per)]


def test_same_picture_sees_one_pixel_and_reads_pil_and_numpy():
    a, b = picture(1), picture(2)
    assert same_picture(a, a.copy()) and not same_picture(a, b)
    assert same_picture(Image.fromarray(a), Image.fromarray(a.copy()))
    assert not same_picture(Image.fromarray(a), Image.fromarray(b))
    assert not same_picture(a, picture(1, size=(61, 80))) and not same_picture(1.5, 1.5) and not same_picture(a, None)


def test_a_reused_capture_buffer_is_not_mistaken_for_a_repeat():
    buf, shared = FrameBuffer(dedupe=True), picture(1)
    buf.push(0.0, shared)
    shared[:] = picture(2)  # the capture library wrote the next frame into the same array
    assert buf.push(0.01, shared).seq == 2


def test_default_buffer_keeps_every_capture():
    buf = FrameBuffer()
    seqs = [buf.push(t, im).seq for t, im in captures_at_120hz(3)]
    assert seqs == list(range(1, 13))


def test_dedupe_gives_one_seq_per_game_frame_at_120hz():
    buf = FrameBuffer(dedupe=True)
    frames = [buf.push(t, im) for t, im in captures_at_120hz(30)]  # one second
    new = {f.seq for f in frames}
    assert len(new) == 30 and buf.stats == {"pushed": 120, "new": 30, "dropped_repeats": 90, "still_heartbeats": 0}
    latest = buf.latest()
    assert latest.repeat is False and latest.t_mono == pytest.approx(29 * 4 / 120)  # time the picture first appeared
    assert buf.push(1.0, picture(30)).repeats_dropped == 3


def test_still_screen_is_passed_on_again_so_readers_never_starve():
    buf = FrameBuffer(dedupe=True, still_heartbeat_s=0.25)
    still = picture(7)
    frames = [buf.push(i / 120, still) for i in range(61)]  # half a second of the same picture
    assert {f.seq for f in frames} == {1, 2, 3}  # the first picture, then again at 0.25 s and 0.5 s
    assert {f.seq for f in frames if f.repeat} == {2, 3}
    assert buf.stats["still_heartbeats"] == 2


def test_wait_newer_wakes_only_on_a_new_picture():
    buf = FrameBuffer(dedupe=True)
    first = buf.push(0.0, picture(1))
    got = []
    waiter = threading.Thread(target=lambda: got.append(buf.wait_newer(first.seq, timeout=1.0)))
    waiter.start()
    buf.push(0.01, picture(1))  # repeat: must not wake the reader
    buf.push(0.02, picture(1))
    buf.push(0.03, picture(2))
    waiter.join(2)
    assert got and got[0].seq == first.seq + 1 and got[0].repeats_dropped == 2


def test_bad_heartbeat_refused():
    with pytest.raises(ValueError):
        FrameBuffer(dedupe=True, still_heartbeat_s=0)


class Counting(PerceptionPipeline):
    def __init__(self, bus):
        super().__init__(bus, {}, {})
        self.calls = 0

    def process(self, frame):
        self.calls += 1
        return super().process(frame)


class Governor:
    def send_frames(self, frames, **kwargs):
        pass


def test_reflex_loop_runs_perception_once_per_game_frame():
    bus, buf = TopicBus(), FrameBuffer(dedupe=True)
    perception = Counting(bus)
    loop = ReflexLoop(bus, buf, NullReflex(), Governor(), Planner(), perception, None, 16, 0.5)
    for t, im in captures_at_120hz(5):
        buf.push(t, im)
        loop.loop_once() if buf.latest().seq > loop._last_seq else None
    assert perception.calls == 5  # not 20


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def test_dock_feed_skips_repeated_pictures_but_passes_a_still_screen_on():
    clock, shots = Clock(), iter([picture(1), picture(1), picture(1), picture(2), picture(2), picture(2)])
    labels = []
    feed = dp.FrameFeed(lambda: Image.fromarray(next(shots)), lambda im: labels.append(1) or "play",
                        lambda a, b: 0.0, clock=clock)  # fmt: skip
    for t in (0.0, 0.01, 0.02, 0.03, 0.04, 0.4):
        clock.t = t
        feed.tick()
    assert feed.seq == 3 and feed.repeats_dropped == 3 and len(labels) == 3  # pic 1, pic 2, heartbeat of pic 2
