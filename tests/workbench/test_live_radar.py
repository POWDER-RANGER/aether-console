"""SYNTHETIC radar and scene regressions. No game or controller is opened."""

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "agent-eval" / d) for d in ("live", "")]
from radar_map import RadarMap, RadarSpec  # noqa: E402
from radar_policy import Observation, RadarPolicy  # noqa: E402
from scene_watch import Progress  # noqa: E402


def picture(walls=True):
    a = np.zeros((20, 20, 3), dtype=np.uint8)
    if walls:
        a[3:17, 4, 1] = 200
        a[16, 4:13, 1] = 200
    return Image.fromarray(a)


def radar():
    return RadarMap(RadarSpec((0, 0, 20, 20), (20, 20)), size=80)


def test_blank_cannot_initialize_or_relocate():
    rm = radar()
    assert rm.update(picture(False)) is None and rm.pos is None
    assert rm.update(picture()).new
    origin = rm.pos
    assert rm.relocate(picture(False)) is None and rm.pos == origin


def test_map_reload_does_not_assume_origin(tmp_path):
    rm = radar()
    im = picture()
    rm.update(im)
    rm.update(im)
    rm.save(tmp_path)
    loaded = RadarMap.load(tmp_path, rm.spec)
    assert loaded.pos is None
    assert loaded.update(picture(False)) is None
    fix = loaded.update(im)
    assert fix is not None and not fix.new and fix.score == 1


def test_bounds_and_saturation():
    rm = radar()
    mask = np.ones((20, 20), dtype=bool)
    assert not rm._paste(mask, 0, 0)
    rm.acc.fill(65535)
    assert rm._paste(mask, 40, 40)
    assert rm.acc.min() == 65535


def test_empty_map_save_rejected(tmp_path):
    with pytest.raises(ValueError, match="empty"):
        radar().save(tmp_path)


def scene(label, mean=30, pale=0):
    return dict(label=label, mean=mean, pale=pale)


def test_candidate_requires_continuous_new_scene():
    p = Progress(ride_s=2, play_s=3)
    p.step(0, scene("dock_spawn"))
    p.step(1, scene("no_radar"))
    p.step(3, scene("no_radar"))
    assert p.step(4, scene("play", 90)) is None
    p.step(5, scene("no_radar"))
    assert p.step(8, scene("play", 90)) is None
    assert p.step(11, scene("play", 90)) == 11


def test_alert_invalidates_scene_break():
    p = Progress(ride_s=2, play_s=3)
    p.step(0, scene("dock_spawn"))
    p.step(1, scene("no_radar"))
    p.step(3, scene("no_radar"))
    p.step(4, scene("alert"))
    assert p.step(8, scene("play", 90)) is None
    assert p.step(12, scene("play", 90)) is None


def test_policy_progress_and_terminal_is_not_clear():
    p = RadarPolicy([(10, 0), (10, 10)])
    assert p.choose(Observation((0, 0), 0.9, "play")).action == "DPAD_RIGHT"
    assert p.choose(Observation((10, 0), 0.9, "play")).action == "DPAD_DOWN"
    result = p.choose(Observation((10, 10), 0.9, "play"))
    assert result.action is None and "not verified" in result.reason


def test_policy_wait_and_stall_budget():
    p = RadarPolicy([(10, 0)], max_waits=2)
    obs = Observation((0, 0), 0.9, "play", frozenset({"DPAD_RIGHT"}))
    assert p.choose(obs).seconds == 0.2
    assert p.choose(obs).seconds == 0
    assert p.choose(Observation((0, 0), 0.9, "play")).action is None
    p = RadarPolicy([(10, 0)], max_stalls=2)
    obs = Observation((0, 0), 0.9, "play")
    assert p.choose(obs).action
    assert p.choose(obs).action
    assert p.choose(obs).seconds == 0


def test_policy_rejects_unsafe_or_unlocalized():
    p = RadarPolicy([(10, 0)])
    assert p.choose(Observation(None, 0, "play")).action is None
    assert p.choose(Observation((0, 0), float("nan"), "play")).action is None
    assert p.choose(Observation((0, 0), 0.9, "alert")).seconds == 0
    assert p.choose(Observation((0, 0), 0.9, "play")).action is None
