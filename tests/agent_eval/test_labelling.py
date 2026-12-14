"""Labelling tools for footage frames: templates, checks, accept, coverage, contact sheets. All SYNTHETIC."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-eval" / "live"))

import agent_core  # noqa: E402
import footage  # noqa: E402
import labelling as lb  # noqa: E402
import perception as pc  # noqa: E402

KNOWN = ["src-a", "src-b"]


def frames(folder: Path, times, size=(640, 480)) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for t in times:
        path = folder / footage.frame_name(t)
        Image.new("RGB", size, (int(t * 10) % 255, 40, 80)).save(path)
        out.append(path)
    return out


def row(**over):
    base = {
        "source": "src-a",
        "t": 1.5,
        "frame": "frames/src-a/000001.50.png",
        "prev": "frames/src-a/000001.00.png",
        "labels": {"radar_on": True, "cone_lanes": ["DPAD_LEFT"], "stance": "crouched"},
        "labelled_by": "reading",
    }
    base.update(over)
    return json.dumps(base)


def test_template_orders_frames_and_links_each_to_the_one_before(tmp_path):
    made = frames(tmp_path / "frames" / "src-a", [2.0, 0.5, 1.0])
    (tmp_path / "frames" / "src-a" / "notes.png").write_bytes(b"")  # not a frame name: ignored
    rows = lb.template("src-a", made + [tmp_path / "frames" / "src-a" / "notes.png"])
    assert [r["t"] for r in rows] == [0.5, 1.0, 2.0]
    assert rows[0]["prev"] is None and rows[1]["prev"] == "frames/src-a/000000.50.png"
    assert all(r["labels"] == {} and r["labelled_by"] == "reading" for r in rows)
    assert lb.check_rows([json.dumps(r) for r in rows], KNOWN) == []


def test_a_clean_row_passes():
    assert lb.check_rows([row(), "", row(t=2.0, frame="frames/src-a/000002.00.png")], KNOWN) == []


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ("not json", "not JSON"),
        ("[1]", "an object"),
        (row(source="nowhere"), "unknown source"),
        (row(t=-1), "frame time"),
        (row(frame="/home/x/000001.50.png"), "frames/src-a/<time>.png"),
        (row(frame="frames/src-a/../../etc.png"), "frames/src-a/<time>.png"),
        (row(frame="frames/src-b/000001.50.png"), "frames/src-a/<time>.png"),
        (row(frame="frames/src-a/shot.png"), "frame time"),
        (row(prev="frames/src-a/000009.00.png"), "earlier frame"),
        (row(labelled_by="draft"), "labelled_by"),
        (row(labels=[]), "'labels' must be an object"),
        (row(labels={"magic": True}), "unknown fact"),
        (row(labels={"radar_on": "yes"}), "true or false"),
        (row(labels={"cone_lanes": ["NORTH"]}), "unknown lanes"),
        (row(labels={"cone_lanes": "DPAD_UP"}), "list of lanes"),
        (row(labels={"guards_in_view": 1.5}), "whole number"),
        (row(labels={"guards_in_view": -1}), "at least 0"),
        (row(labels={"stance": "lying"}), "not in"),
        (row(labels={"player_facing": "north"}), "not in"),
        (row(labels={"guard_facing": "up"}), "one facing per visible guard"),
        (row(labels={"player_position": [1]}), "[x, y]"),
    ],
)
def test_each_problem_is_reported_with_its_line(bad, message):
    problems = lb.check_rows([row(t=0.5, frame="frames/src-a/000000.50.png", prev=None), bad], KNOWN, "f.jsonl")
    assert problems and problems[0].startswith("f.jsonl:2:") and message in problems[0], problems


def test_duplicate_frame_is_reported():
    assert "labelled twice" in lb.check_rows([row(), row()], KNOWN)[0]


def test_null_means_not_readable_and_is_allowed():
    assert lb.check_rows([row(labels={"alert": None, "guard_facing": ["up", "down-left"]})], KNOWN) == []


def test_accept_moves_filled_rows_merges_and_refuses_a_bad_file(tmp_path):
    labels = tmp_path / "labels"
    work = tmp_path / "work.jsonl"
    rows = [
        json.loads(row(t=1.0, frame="frames/src-a/000001.00.png", prev=None, labels={"radar_on": True})),
        json.loads(row(t=1.5, labels={})),  # left empty: not moved
        json.loads(row(t=2.0, frame="frames/src-a/000002.00.png", labels={"alert": None})),  # nothing read: not moved
    ]
    lb.write_jsonl(work, rows)
    target, added, problems = lb.accept(work, labels, KNOWN)
    assert problems == [] and added == 1 and target == labels / "src-a.jsonl"
    assert [r.t for r in pc.load_rows([target])] == [1.0]

    correction = json.loads(row(t=1.0, frame="frames/src-a/000001.00.png", prev=None, labels={"radar_on": False}))
    lb.write_jsonl(work, [correction, json.loads(row(t=0.5, frame="frames/src-a/000000.50.png", prev=None))])
    target, added, _ = lb.accept(work, labels, KNOWN)
    loaded = pc.load_rows([target])
    assert added == 2 and [r.t for r in loaded] == [0.5, 1.0] and loaded[1].labels == {"radar_on": False}

    before = target.read_text(encoding="utf-8")
    work.write_text(row(labels={"radar_on": "maybe"}) + "\n", encoding="utf-8")
    target, added, problems = lb.accept(work, labels, KNOWN)
    assert target is None and added == 0 and "true or false" in problems[0]
    assert (labels / "src-a.jsonl").read_text(encoding="utf-8") == before


def test_accept_refuses_rows_from_two_sources(tmp_path):
    work = tmp_path / "w.jsonl"
    b = row(source="src-b", frame="frames/src-b/000001.50.png", prev=None)
    work.write_text(row() + "\n" + b + "\n", encoding="utf-8")
    assert "more than one source" in lb.accept(work, tmp_path / "labels", KNOWN)[2][0]


def test_coverage_counts_against_what_usable_facts_needs():
    rows = [
        pc.Row("src-a", t, f"frames/src-a/{footage.frame_name(t)}", {"radar_on": True, "alert": None})
        for t in (1.0, 2.0)
    ] + [pc.Row("src-b", 1.0, "frames/src-b/000001.00.png", {"radar_on": False})]
    cov = {c["fact"]: c for c in lb.coverage(rows)}
    assert cov["radar_on"] == {
        "fact": "radar_on",
        "frames": 3,
        "sources": 2,
        "frames_needed": pc.MIN_FRAMES[True] - 3,
        "sources_needed": 1,
    }
    assert cov["alert"]["frames"] == 0 and cov["codec"]["frames_needed"] == pc.MIN_FRAMES[False]


def test_radar_inset_is_the_pixels_agent_core_reads():
    rng = np.random.default_rng(3)
    im = Image.fromarray(rng.integers(0, 255, (480, 640, 3), dtype=np.uint8))
    assert np.array_equal(np.asarray(lb.radar_inset(im)).astype(np.int16), agent_core.radar_crop(im))


def test_contact_sheets_hold_twelve_frames_each(tmp_path):
    made = frames(tmp_path / "frames" / "src-a", [i * 0.5 for i in range(14)])
    sheets = lb.contact_sheet(made, tmp_path / "sheets", "src-a")
    assert [p.name for p in sheets] == ["src-a-sheet-0001.png", "src-a-sheet-0002.png"]
    first = Image.open(sheets[0])
    assert first.width == lb.SHEET_COLS * lb.THUMB_W
    plain = lb.contact_sheet(made[:1], tmp_path / "plain", "src-a", radar=False)
    assert Image.open(plain[0]).height < first.height / lb.SHEET_ROWS


def test_footage_cli_template_check_and_accept(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AETHER_FOOTAGE_CACHE", str(tmp_path / "cache"))
    pack = tmp_path / "pack"
    (pack / "labels").mkdir(parents=True)
    sources = {"schema": footage.SCHEMA, "sources": [{"id": "src-a", "url": "https://example.invalid/a"}]}
    (pack / "footage-sources.json").write_text(json.dumps(sources), encoding="utf-8")
    monkeypatch.setattr(footage, "pack_dir", lambda profile="mgs1": pack)
    monkeypatch.setattr(footage, "ROOT", tmp_path)

    assert footage.main(["template", "--only", "src-a"]) == 1  # no frames yet
    assert "run `footage.py frames" in capsys.readouterr().out
    frames(tmp_path / "cache" / "frames" / "src-a", [0.5, 1.0])
    assert footage.main(["template", "--only", "src-a"]) == 0
    work = tmp_path / "cache" / "labelling" / "src-a.jsonl"
    assert footage.main(["template", "--only", "src-a"]) == 1  # never overwrites a work file
    assert footage.main(["sheets", "--only", "src-a"]) == 0
    assert (tmp_path / "cache" / "sheets" / "src-a" / "src-a-sheet-0001.png").is_file()

    rows = [json.loads(x) for x in work.read_text(encoding="utf-8").splitlines()]
    rows[1]["labels"] = {"radar_on": True}
    lb.write_jsonl(work, rows)
    capsys.readouterr()
    assert footage.main(["accept", str(work)]) == 0
    assert "1 rows into pack" in capsys.readouterr().out.replace("\\", "/")
    assert footage.main(["check"]) == 0
    out = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert next(c for c in out if c["fact"] == "radar_on")["frames"] == 1

    (pack / "labels" / "bad.jsonl").write_text('{"source": "src-a"}\n', encoding="utf-8")
    assert footage.main(["check"]) == 1


def test_shipped_label_files_check_clean():
    known = [s["id"] for s in footage.load_sources()]
    for path in sorted((footage.pack_dir() / "labels").glob("*.jsonl")):
        assert lb.check_rows(path.read_text(encoding="utf-8").splitlines(), known, path.name) == []
