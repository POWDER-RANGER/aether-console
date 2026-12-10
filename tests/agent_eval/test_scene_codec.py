"""SYNTHETIC test: the Codec label. Frames are drawn here; the thresholds come from one recorded Codec call and the
Dock radar frames of three recorded runs (2026-12-10). It says the rule behaves as written, not that it holds for
every Codec screen."""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval"), str(ROOT / "agent-eval" / "live")]

import scene_watch  # noqa: E402


def frame(radar_green_px):
    a = np.full((240, 320, 3), 20, np.uint8)
    a[100:140, 60:120] = 200  # some picture so the frame is not black
    if radar_green_px:
        side = int(radar_green_px**0.5) + 1
        a[16 : 16 + min(side, 52), 234 : 234 + min(side, 70)] = (40, 200, 120)
    return Image.fromarray(a)


def test_a_frame_whose_radar_crop_is_all_green_is_a_codec_call():
    assert scene_watch.classify(frame(3600))["label"] == "codec"


def test_a_normal_radar_is_not_a_codec_call():
    assert scene_watch.classify(frame(500))["label"] == "play"


def test_the_green_lit_dock_room_is_play_not_a_codec_call():
    # live 2026-12-10: radar_green read 1479-1783 in the green-lit room with the radar and LIFE bar up
    assert scene_watch.classify(frame(1783))["label"] == "play"
