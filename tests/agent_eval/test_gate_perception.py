"""Perception facts, scoring, gate usability and threshold refitting. All frames and labels here are SYNTHETIC."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-eval" / "live"))

import footage  # noqa: E402
import perception as pc  # noqa: E402


def test_every_gate_names_known_facts_and_every_recognizer_exists():
    for g, facts in pc.GATES.items():
        assert facts and all(f in pc.FACT_BY_ID for f in facts), g
    for f in pc.FACTS:
        assert f.recognizer is None or f.recognizer in pc.RECOGNIZERS
        assert 0.5 < f.bar <= 1.0


def rows(n, fact, value, sources=3):
    return [pc.Row(f"s{i % sources}", float(i), f"f{i}", {fact: value}) for i in range(n)]


def test_score_counts_frames_sources_and_marks_usable_only_above_bar_with_enough_data():
    recs = {"alert": lambda im, prev=None: im == "red"}
    frames = {f"f{i}": ("red" if i % 50 else "green") for i in range(250)}  # 5 misses in 250
    s = pc.score(rows(250, "alert", True), frames.__getitem__, recs)["alert"]
    assert s.n == 250 and len(s.sources) == 3 and s.correct == 245
    assert s.score == pytest.approx(0.98) and s.usable
    few = pc.score(rows(50, "alert", True), frames.__getitem__, recs)["alert"]
    assert not few.usable and "too few" in few.status()
    one_source = pc.score(rows(250, "alert", True, sources=1), frames.__getitem__, recs)["alert"]
    assert not one_source.usable


def test_lanes_score_is_the_worst_of_recall_precision_and_exact_match():
    recs = {"cone_lanes": lambda im, prev=None: frozenset({"DPAD_UP"})}
    rs = [pc.Row("a", 0, "x", {"cone_lanes": ["DPAD_UP", "DPAD_LEFT"]})]
    s = pc.score(rs, lambda p: None, recs)["cone_lanes"]
    assert s.lane_tp == 1 and s.lane_fn == 1 and s.score == 0.0


def test_fact_without_recognizer_is_not_implemented_and_never_usable():
    s = pc.score(rows(300, "stance", "standing"), lambda p: None)["stance"]
    assert s.n == 0 and s.status() == "NOT IMPLEMENTED" and not s.usable


def test_usable_gates_lists_what_each_gate_still_lacks():
    gates = pc.usable_gates({"game_over", "alert", "evasion"})
    assert gates["failure_stop"] == ()
    assert "cone_lanes" in gates["crossing"]


def test_load_rows_rejects_unknown_facts(tmp_path):
    p = tmp_path / "l.jsonl"
    p.write_text(json.dumps({"source": "a", "t": 1, "frame": "x.png", "labels": {"telepathy": True}}) + "\n")
    with pytest.raises(ValueError):
        pc.load_rows([p])


def test_fit_threshold_finds_the_separating_value_and_honours_weights():
    t, acc = pc.fit_threshold([1, 2, 3, 10, 11, 12], [False, False, False, True, True, True])
    assert 3 < t <= 10 and acc == 1.0
    t2, _ = pc.fit_threshold([1, 5, 9], [False, True, False], weights=[1, 1, 10])
    assert t2 > 9


def test_shipped_footage_sources_are_valid_and_link_https():
    src = footage.load_sources()
    assert len(src) >= 5 and all(s["url"].startswith("https://") for s in src)
    assert len({s["player"] for s in src if s["player"]}) >= 3


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed on this machine")
def test_extract_cuts_the_dock_segment_and_crops_the_game_box(tmp_path):
    video = tmp_path / "v.mp4"  # SYNTHETIC test pattern, 4 s at 320x240
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10",
                    "-t", "4", "-pix_fmt", "yuv420p", str(video)], check=True)  # fmt: skip
    src = {"id": "synthetic", "dock": [1, 3], "game_box": [10, 20, 170, 140]}
    frames = footage.extract(src, video, tmp_path, fps=2)
    assert 3 <= len(frames) <= 5
    assert frames[0].name == footage.frame_name(1.0)
    from PIL import Image

    assert Image.open(frames[0]).size == (160, 120)


def test_footage_cache_is_outside_the_repository():
    assert ROOT not in footage.cache_dir().resolve().parents
