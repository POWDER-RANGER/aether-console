"""Distillation tests: recorded run rows in, memory records and lessons out."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))

from prrex.supervisor.lessons import LessonStore, distill_rows, lesson_text, read_steps  # noqa: E402

ROWS = [
    {"kind": "start", "goal": "Reach the dock", "note": ""},
    {"kind": "step", "screen": "00000.jpg", "intent": "forward", "progress": "unknown", "see": "a corridor"},
    {"kind": "delta", "intent": "forward", "screen_changed": True},
    {"kind": "step", "screen": "00001.jpg", "intent": "forward", "progress": "closer", "see": "nearer"},
    {"kind": "delta", "intent": "forward", "screen_changed": False},
    {"kind": "step", "screen": "00002.jpg", "intent": "left", "progress": "same", "see": "a wall"},
    {"kind": "loop", "loops": 1, "banned": "left"},
    {"kind": "end", "reason": "the player took over", "moves": 3},
]


def write_run(folder: Path, rows=ROWS) -> Path:
    folder.mkdir(parents=True)
    (folder / "steps.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return folder


def test_distill_pairs_each_move_with_its_verdict_and_its_delta():
    records, summary = distill_rows(ROWS)
    # step 0's verdict is step 1's progress ("closer"); step 1's is step 2's ("same")
    # with a delta that says nothing changed; step 2 has neither: unjudged, untaught.
    assert records == [
        {"screen": "00000.jpg", "move": "forward", "outcome": "closer"},
        {"screen": "00001.jpg", "move": "forward", "outcome": "nothing"},
    ]
    assert summary["goal"] == "Reach the dock"
    assert summary["end_reason"] == "the player took over"
    assert summary["moves"] == 3
    assert summary["loops"] == 1
    assert summary["unjudged"] == 1
    assert summary["outcomes"] == {"closer": 1, "nothing": 1}
    assert summary["no_change"] == {"forward": 1}


def test_lesson_text_states_only_what_the_summary_knows():
    _, summary = distill_rows(ROWS)
    text = lesson_text(summary)
    assert "Reach the dock" in text
    assert "1 closer" in text and "1 nothing" in text
    assert "'forward' most often changed nothing (1x)" in text
    assert "looped 1 time" in text


def test_read_steps_tolerates_damage(tmp_path):
    run = write_run(tmp_path / "run-a")
    with (run / "steps.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("{not json\n\n")
    rows = read_steps(run)
    assert len(rows) == len(ROWS)
    assert read_steps(tmp_path / "missing") == []


def test_the_store_keeps_one_lesson_per_run_and_serves_newest_first(tmp_path):
    store = LessonStore(tmp_path / "learned" / "prrex-lessons.jsonl")
    _, summary_a = distill_rows(ROWS)
    store.add("run-a", summary_a)
    store.add("run-a", summary_a)  # the same run distilled twice is still one lesson
    rows_b = [dict(r) for r in ROWS]
    rows_b[0] = {"kind": "start", "goal": "Hide from the patrol"}
    _, summary_b = distill_rows(rows_b)
    store.add("run-b", summary_b)
    recent = store.recent(3)
    assert len(recent) == 2
    assert "Hide from the patrol" in recent[0]
    assert "Reach the dock" in recent[1]
    assert store.has("run-a") and not store.has("run-c")


def test_a_synthetic_run_folder_round_trips_through_the_store(tmp_path):
    run = write_run(tmp_path / "runs" / "1700000000000000000")
    records, summary = distill_rows(read_steps(run))
    store = LessonStore(tmp_path / "learned" / "prrex-lessons.jsonl")
    lesson = store.add(run.name, summary)
    assert records and "Reach the dock" in lesson
    assert store.recent(1) == [lesson]
