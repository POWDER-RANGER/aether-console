from dataclasses import FrozenInstanceError

import numpy as np
import pytest

from aether.perception.combat import (
    BossTrackerReader,
    CombatObservation,
    CombatPerception,
    CombatRoi,
    NumericHudReader,
    TemplateMatchReader,
)
from aether.perception.frame_buffer import Frame
from aether.perception.readers import BarReader
from aether.perception.world_state import Fact, WorldState


def fact(value, *, seq=4, t=10.0, confidence=0.95, kind="observed"):
    return Fact(value, confidence, t, "fixture", kind, seq)


def test_frame_specific_immutable_and_tri_state():
    value = {"point": [3, 4]}
    world = WorldState(
        {
            "target": fact(value),
            "absent": fact(False),
            "previous": fact(True, seq=3),
            "weak": fact(True, confidence=0.2),
            "model": fact(True, kind="interpreted"),
            "future": fact(True, t=10.01),
            "old": fact(True, t=9.0),
        }
    )
    obs = CombatObservation.from_world(world, 4, 10.0)
    world.facts["target"].confidence = 0.0
    value["point"][0] = 99
    assert obs.get("target", 10.1)["point"] == (3, 4)
    assert obs.get("absent", 10.1) is False
    for name in ("previous", "missing", "weak", "model", "future", "old"):
        assert obs.get(name, 10.1) is None
    assert obs.get("target", 10.51) is None
    assert obs.get("target", 9.99) is None
    with pytest.raises(TypeError):
        obs.facts["other"] = fact(0)
    with pytest.raises(FrozenInstanceError):
        obs.facts["target"].confidence = 0.0


@pytest.mark.parametrize(
    ("raw", "field", "expected"),
    [
        (" 0 / 24 ", "mag", 0),
        ("0/24", "reserve", 24),
        ("00", "count", 0),
        ("11", "reserve", None),
        ("4/3", "count", None),
        ("1Z / 30", "mag", None),
        ("-1", "count", None),
        ("", "count", None),
    ],
)
def test_numeric_hud(raw, field, expected):
    class OCR:
        def read(self, crop, t, seq):
            return Fact(raw, 0.92, t, "ocr:fixture", frame_seq=seq)

    f = NumericHudReader("count", OCR(), field=field).read(np.zeros((2, 2, 3), dtype=np.uint8), 10, 4)
    assert (None if f is None else f.value) == expected
    if f is not None:
        assert (f.confidence, f.frame_seq, f.source) == (0.92, 4, "ocr:fixture")


def test_numeric_ocr_unavailable_returns_unknown():
    class MissingOCR:
        def read(self, *args):
            raise OSError("Tesseract missing")

    assert NumericHudReader("ammo", MissingOCR(), field="count").read(np.zeros((2, 2, 3)), 10) is None


def test_configured_rgb_profile_on_synthetic_frame():
    zeros = np.zeros((10, 10, 3), dtype=np.uint8)
    ones = np.full_like(zeros, 255)
    blue = np.array((0, 180, 255), dtype=np.uint8)
    picture = np.zeros((32, 40, 3), dtype=np.uint8)
    picture[:10, :7] = (255, 0, 0)
    picture[14:16, 4:6] = blue
    state = WorldState({"previous": fact("old", seq=3)})
    reader = CombatPerception(
        [
            CombatRoi("snake_life", (0, 0, 10, 10), BarReader("life", (255, 0, 0), min_conf_pixels=2)),
            CombatRoi("target", (2, 10, 12, 20), BossTrackerReader("target", tuple(blue)), absolute_point=True),
            CombatRoi("boss_hud_present", (20, 0, 30, 10), TemplateMatchReader("hud", {True: ones, False: zeros})),
        ],
        width=40,
        height=32,
    )

    o = reader.observe(Frame(4, 10.0, picture, "fixture"), state)
    assert o.get("snake_life", 10.1) == 0.7
    assert o.get("target", 10.1) == (4.5, 14.5)
    assert o.get("boss_hud_present", 10.1) is False
    assert o.get("previous", 10.1) is None
    assert state.facts["target"].source == "combat-blob:target"
    assert reader.observe(Frame(5, 10.1, picture[:, :5], "fixture"), state).get("target", 10.2) is None


def test_ambiguous_and_noise_templates_return_unknown():
    dark = np.zeros((3, 3, 3), dtype=np.uint8)
    light = np.full_like(dark, 255)
    assert TemplateMatchReader("same", {"RATION": dark, "CARD_LV1": dark}).read(dark, 10) is None
    assert TemplateMatchReader("hud", {True: light, False: dark}).read(np.full_like(dark, 127), 10) is None


def test_tracker_rejects_disconnected_candidates():
    crop = np.zeros((10, 10, 3), dtype=np.uint8)
    crop[1:3, 1:3] = crop[7:9, 7:9] = (255, 0, 0)
    assert BossTrackerReader("target", (255, 0, 0)).read(crop, 10) is None


def test_hideo_needs_a_glyph_and_affirmative_normal_evidence():
    from aether.perception.combat import HideoBlackoutReader

    main = np.zeros((20, 30, 3), dtype=np.uint8)
    glyph = np.zeros((4, 5, 3), dtype=np.uint8)
    glyph[1:3, 1:4] = (0, 230, 0)
    normal = np.full_like(main, 110)
    reader = HideoBlackoutReader(glyph, (22, 1, 27, 5), TemplateMatchReader("known_arena", {True: normal}))
    assert reader.read(main, 10, 1) is None
    main[1:5, 22:27] = glyph
    assert reader.read(main, 10, 2).value is True
    assert reader.read(normal, 10, 3).value is False
    assert reader.read(np.full_like(main, 220), 10, 4) is None
