"""SYNTHETIC: the capture bench's repeat counter (new pictures against exact repeats)."""

import numpy as np
import pytest

from aether.bench import RepeatCounter


def frame(value: int) -> np.ndarray:
    return np.full((6, 8, 3), value, dtype=np.uint8)


def test_game_at_30fps_grabbed_at_120hz_gives_three_repeats_per_new_frame():
    counter = RepeatCounter()
    for picture in range(30):
        for _ in range(4):
            counter.feed(frame(picture))
    out = counter.to_dict(1.0)
    assert out["new_frames"] == 30
    assert out["repeat_frames"] == 90
    assert out["new_per_second"] == 30.0
    assert out["repeats_per_new"] == 3.0
    assert out["repeat_share"] == pytest.approx(0.75)


def test_none_grabs_are_counted_apart():
    counter = RepeatCounter()
    assert counter.feed(frame(1)) is True
    assert counter.feed(None) is False
    assert counter.feed(frame(1)) is False
    out = counter.to_dict(2.0)
    assert (out["new_frames"], out["repeat_frames"], out["none_frames"]) == (1, 1, 1)
    assert out["new_per_second"] == 0.5


def test_reused_capture_buffer_is_not_mistaken_for_a_repeat():
    counter = RepeatCounter()
    buf = frame(1)
    counter.feed(buf)
    buf[0, 0, 0] = 99  # the capture library wrote a new picture into the same array
    assert counter.feed(buf) is True
    assert counter.new == 2


def test_one_pixel_change_is_a_new_picture():
    counter = RepeatCounter()
    a = frame(5)
    b = a.copy()
    b[2, 3, 1] = 6
    assert counter.feed(a) and counter.feed(b)


def test_empty_stream():
    out = RepeatCounter().to_dict(1.0)
    assert out["new_frames"] == 0
    assert out["repeats_per_new"] is None
    assert out["repeat_share"] is None
