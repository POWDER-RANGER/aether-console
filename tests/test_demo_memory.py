"""Recorded-play lookup. SYNTHETIC: drawn frames, no video."""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import demo_memory  # noqa: E402


def test_the_lit_direction_is_read_from_the_drawn_controller():
    frame = np.full((720, 1280, 3), 200, np.uint8)
    assert demo_memory.pressed(frame) is None
    frame[628:635, 1080:1087] = (240, 30, 30)
    assert demo_memory.pressed(frame) == "back"


def test_advice_follows_similar_moments_and_is_silent_otherwise(tmp_path):
    rng = np.random.default_rng(1)
    seen = Image.fromarray(rng.integers(0, 255, (48, 64), np.uint8)).convert("RGB")
    other = Image.fromarray(rng.integers(0, 255, (48, 64), np.uint8)).convert("RGB")
    screen, _ = demo_memory.keys(seen)
    store = tmp_path / "demos.npz"
    np.savez(store, screen=[screen] * 4, radar=[screen * 0] * 4, move=["left"] * 4, time=[0, 1, 2, 3])
    advise = demo_memory.advisor(store)
    assert "moved left (4 of 4)" in advise(seen)
    assert advise(other) == ""
    assert demo_memory.advisor(tmp_path / "missing.npz") is None
