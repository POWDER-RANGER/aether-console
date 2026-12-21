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


def test_movement_is_read_from_the_way_the_map_slides():
    rng = np.random.default_rng(2)
    lines = np.zeros((96, 128), np.float32)
    for x, y in rng.integers(15, 75, (12, 2)):
        lines[y, x : x + 30] = 1
        lines[y : y + 20, x] = 1
    assert demo_memory.movement(lines, np.roll(lines, 3, axis=0)) == "forward"
    assert demo_memory.movement(lines, np.roll(lines, -3, axis=0)) == "back"
    assert demo_memory.movement(lines, np.roll(lines, 3, axis=1)) == "left"
    assert demo_memory.movement(lines, np.roll(lines, -3, axis=1)) == "right"
    assert demo_memory.movement(lines, lines) is None


def test_recorded_presses_outrank_movement_read_off_a_radar():
    key = demo_memory._unit(np.arange(768) % 7)
    both = {
        "screen": np.array([key] * 8),
        "radar": np.array([key * 0] * 8),
        "move": np.array(["left"] * 3 + ["back"] * 5),
    }
    both["read"] = np.array([False] * 3 + [True] * 5)
    assert demo_memory.vote(both, (key, None))[0] == "left"
    both["read"][:3] = True
    assert demo_memory.vote(both, (key, None))[0] == "back"


def test_takeover_inputs_become_training_rows(tmp_path):
    import json

    run = tmp_path / "run1"
    run.mkdir()
    picture = Image.fromarray(np.random.default_rng(0).integers(0, 255, (504, 672, 3), dtype=np.uint8))
    rows = []
    for n in range(4):
        picture.save(run / f"{n}.jpg", quality=95)
        rows.append({"kind": "human_edge", "t": 100.0 + n, "screen": f"{n}.jpg", "sticks": [0, 1.0, 0, 0], "buttons": []})
    rows.append({"kind": "human_edge", "t": 200.0, "screen": "gone.jpg", "sticks": [1.0, 0, 0, 0], "buttons": []})
    (run / "steps.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\ntorn{", encoding="utf-8")
    learned = demo_memory.build_from_runs(tmp_path)
    assert list(learned["move"]) == ["forward"] * 4
    with Image.open(run / "0.jpg") as seen:
        assert "moved forward" in demo_memory.advisor(tmp_path / "missing.npz", runs=tmp_path)(seen.convert("RGB"))
