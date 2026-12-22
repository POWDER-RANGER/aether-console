"""Pass record per run. SYNTHETIC: hand-written run logs."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_report  # noqa: E402


def write(root, name, *rows):
    (root / name).mkdir()
    (root / name / "steps.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\ntorn{", encoding="utf-8")


def step(stage):
    return {"kind": "step", "world": {"stage": stage} if stage else None}


def test_only_the_stage_reached_under_ai_control_is_a_pass(tmp_path):
    write(
        tmp_path, "1", step("s00a"), {"kind": "delta", "world_after": {"stage": "s01a"}}, {"kind": "end", "reason": "x"}
    )
    write(tmp_path, "2", step("s00a"), {"kind": "human_edge"}, step("s01a"))  # the player finished it
    write(tmp_path, "3", step("s00a"), {"kind": "end", "reason": "stuck"}, step("s01a"))
    write(tmp_path, "4", step(None))  # no telemetry
    write(tmp_path, "5", {"kind": "demo", "world": {"stage": "s00a"}})  # the player's own recording
    rows, total = run_report.report(tmp_path)
    assert [row["outcome"] for row in rows] == ["passed", "not passed", "not passed", "unknown"]
    assert rows[2]["why"] == "stuck"
    assert (total["runs"], total["scored"], total["passed"]) == (4, 3, 1)


def test_the_interval_is_wide_for_few_runs():
    assert run_report.interval(0, 0) == (0.0, 1.0)
    low, high = run_report.interval(8, 10)
    assert 0.48 < low < 0.50 and 0.94 < high < 0.95
