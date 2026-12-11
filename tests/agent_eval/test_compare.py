"""SYNTHETIC tests for compare.py (the combination matrix, run-record reading, aggregation and the results files) and
start_points.py (pure planning). The "runs" are fake launch functions that return canned runner output; nothing is run,
no game is touched and every file is written under a temp folder. They say nothing about live behaviour."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live"), str(ROOT / "src")]

import brain_runner as br  # noqa: E402
import compare as cp  # noqa: E402
import save_ops as so  # noqa: E402
import start_points as sp  # noqa: E402
from run_record import write_record  # noqa: E402


def fake_run(tmp, combo, start, **result):
    """Write a real run record the way brain_runner does and return the stdout lines such a run prints."""
    base = dict(
        why="cap",
        outcome="stopped:cap",
        seconds=100.0,
        goal_reached=False,
        game_overs=0,
        alerts=0,
        mean_life_frac=1.0,
        stages_seen=["s00a"],
        stages_reached=1,
        time_to_first_new_stage_s=None,
        transitions=[],
        skill_steps={"walk_trail": 10},
    )
    base.update(result)
    cfg = br.Config(1, combo, start)
    combo_d = {"advisor": "rule", "models": []}
    live = dict(video=str(tmp / f"{combo}.mp4"), shots=[], start_result=None, refused_frames=0, world_reader="disabled")
    path = write_record(
        br.GAME, br.RUNNER, br.model_uses(combo_d), base["outcome"], root=tmp / "records", extra=br.run_extra(cfg, combo_d, base, live)
    )  # fmt: skip
    return [
        "not json noise",
        json.dumps({"kind": "recording", "started": True, "path": live["video"]}),
        json.dumps({"kind": "stop", "why": base["why"]}),
        json.dumps({"kind": "run_record", "path": str(path), "outcome": base["outcome"]}),
    ]


def launcher(tmp, script):
    """script: {(combo, start): result kwargs or None (no record)}."""
    calls = []

    def launch(cmd, timeout_s):
        calls.append((cmd, timeout_s))
        combo, start = cmd[cmd.index("--combo") + 1], cmd[cmd.index("--start") + 1]
        r = script[(combo, start)]
        return (0, ["boom"]) if r is None else (0, fake_run(tmp, combo, start, **r))

    launch.calls = calls
    return launch


# -- matrix ------------------------------------------------------------------------------------------------------------
def test_matrix_is_complete_and_interleaved():
    jobs = cp.make_matrix(["a", "b"], ["current", "new"], 2)
    assert len(jobs) == 8 and len(set(jobs)) == 8
    assert jobs[:4] == [
        cp.Job("a", "current", 1),
        cp.Job("b", "current", 1),
        cp.Job("a", "new", 1),
        cp.Job("b", "new", 1),
    ]
    assert {j.attempt for j in jobs[4:]} == {2}
    for bad in (([], ["x"], 1), (["a"], [], 1), (["a"], ["x"], 0)):
        with pytest.raises(ValueError):
            cp.make_matrix(*bad)


def test_build_cmd_goes_through_brain_runner_with_every_option():
    cmd = cp.build_cmd(cp.Job("rule_only", "save:bot a", 2), 99, cap_s=120, max_game_overs=2, goal_stage="s01a")
    assert cmd[1:4] == ["-u", str(cp.RUNNER), "99"] and cp.RUNNER.name == "brain_runner.py"
    assert cmd[cmd.index("--combo") + 1] == "rule_only" and cmd[cmd.index("--start") + 1] == "save:bot a"
    assert cmd[cmd.index("--attempt") + 1] == "2" and cmd[cmd.index("--goal-stage") + 1] == "s01a"
    assert "--goal-new-stages" not in cmd


def test_parse_events_ignores_noise_and_finds_the_record_and_video():
    ev = cp.parse_events(
        [
            "garbage",
            "{bad json",
            json.dumps({"kind": "recording", "path": "v.mp4"}),
            json.dumps({"kind": "run_record", "path": "r.json"}),
        ]
    )
    assert ev == {"video": "v.mp4", "record": "r.json"}


# -- running and reading -----------------------------------------------------------------------------------------------
def test_run_job_reads_the_run_record(tmp_path):
    launch = launcher(
        tmp_path,
        {("rule_only", "current"): dict(stages_seen=["s00a", "s01a"], stages_reached=2, time_to_first_new_stage_s=42.5, game_overs=1, alerts=3,
                                         mean_life_frac=0.8, goal_reached=True, outcome="goal_stage_candidate", why="goal_reached")},
    )  # fmt: skip
    row = cp.run_job(cp.Job("rule_only", "current", 1), 5, cap_s=60, log_dir=tmp_path, launch=launch)
    assert row["started"] and row["outcome"] == "goal_stage_candidate" and row["goal_reached"]
    assert row["stages_reached"] == 2 and row["time_to_first_new_stage_s"] == 42.5
    assert (row["game_overs"], row["alerts"], row["mean_life_frac"]) == (1, 3, 0.8)
    assert row["video"].endswith("rule_only.mp4") and row["record"].endswith(".json")
    assert row["models_loaded"] is False
    assert launch.calls[0][1] == 60 + cp.GRACE_S  # the subprocess gets the cap plus a grace period
    assert any(p.name.startswith("run_01_rule_only") for p in tmp_path.glob("run_*.jsonl"))


def test_a_run_without_a_record_or_a_failed_launch_counts_as_not_started(tmp_path):
    row = cp.run_job(
        cp.Job("rule_only", "current", 1), 5, cap_s=60, launch=launcher(tmp_path, {("rule_only", "current"): None})
    )
    assert row["started"] is False and row["outcome"] == "no_record"

    def raising(cmd, timeout_s):
        raise OSError("no python")

    row = cp.run_job(cp.Job("a", "new", 1), 5, cap_s=60, launch=raising)
    assert row["started"] is False and "launch failed" in row["note"]


def test_a_start_failure_record_is_not_counted_as_a_started_run(tmp_path):
    launch = launcher(
        tmp_path, {("rule_only", "save:x"): dict(outcome="not_started", why="start_failed: no such save file")}
    )
    row = cp.run_job(cp.Job("rule_only", "save:x", 1), 5, cap_s=60, launch=launch)
    assert row["started"] is False and row["outcome"] == "not_started"


# -- aggregation -------------------------------------------------------------------------------------------------------
ROWS = [
    dict(combo="a", start="current", attempt=1, started=True, outcome="stopped:cap", why="cap", stages_reached=3, time_to_first_new_stage_s=30.0, game_overs=1, alerts=2, mean_life_frac=0.5, seconds=100.0, goal_reached=True),
    dict(combo="a", start="current", attempt=2, started=True, outcome="stopped:cap", why="cap", stages_reached=1, time_to_first_new_stage_s=None, game_overs=3, alerts=4, mean_life_frac=0.7, seconds=200.0, goal_reached=False),
    dict(combo="a", start="new", attempt=1, started=False, outcome="not_started", why="start_failed"),
    dict(combo="b", start="current", attempt=1, started=True, outcome="stopped:focus_loss", why="focus_loss", stages_reached=2, time_to_first_new_stage_s=10.0, game_overs=0, alerts=0, mean_life_frac=1.0, seconds=50.0, goal_reached=False),
]  # fmt: skip


def test_aggregate_computes_per_combo_metrics_from_started_runs_only():
    agg = cp.aggregate(ROWS)
    a, b = agg["combos"]["a"], agg["combos"]["b"]
    assert (a["runs"], a["started"], a["start_failures"]) == (3, 2, 1)
    assert a["stages_reached_mean"] == 2.0 and a["stages_reached_max"] == 3
    assert (a["runs_with_new_stage"], a["time_to_first_new_stage_s_mean"]) == (1, 30.0)
    assert (a["deaths_total"], a["deaths_mean"]) == (4, 2.0)
    assert (a["alerts_total"], a["alerts_mean"]) == (6, 3.0)
    assert a["mean_life_frac"] == 0.6 and a["seconds_mean"] == 150.0
    assert a["goal_reached"] == 1 and a["stop_reasons"] == {"cap": 2}
    assert b["goal_reached"] == 0 and b["stop_reasons"] == {"focus_loss": 1} and b["deaths_mean"] == 0.0
    assert agg["cells"]["a | new"]["started"] == 0 and agg["cells"]["a | new"]["stages_reached_mean"] is None
    assert agg["cells"]["a | current"]["started"] == 2


def test_aggregate_of_nothing_is_empty():
    assert cp.aggregate([]) == {"combos": {}, "cells": {}}


# -- the matrix runner -------------------------------------------------------------------------------------------------
def test_run_matrix_runs_every_job_and_finds_the_window_each_time(tmp_path):
    script = {(c, s): dict() for c in ("a", "b") for s in ("current", "new")}
    handles = iter([11, 22, 33, 44])
    launch = launcher(tmp_path, script)
    rows = cp.run_matrix(
        cp.make_matrix(["a", "b"], ["current", "new"], 1),
        hwnd_fn=lambda: next(handles),
        cap_s=30,
        launch=launch,
        progress=lambda s: None,
    )
    assert len(rows) == 4 and all(r["started"] for r in rows)
    assert [c[0][3] for c in launch.calls] == ["11", "22", "33", "44"]  # a fresh handle per job (a new game relaunches)


def test_run_matrix_aborts_after_repeated_start_failures(tmp_path):
    fail = dict(outcome="not_started", why="start_failed: x")
    launch = launcher(tmp_path, {("a", "save:x"): fail, ("b", "save:x"): fail})
    msgs = []
    rows = cp.run_matrix(
        cp.make_matrix(["a", "b"], ["save:x"], 5), hwnd_fn=lambda: 1, cap_s=30, launch=launch, progress=msgs.append
    )
    assert len(rows) == 2 and any("abort" in m for m in msgs)


def test_run_matrix_survives_a_missing_game_window():
    def nowin():
        raise RuntimeError("game window not found")

    msgs = []
    rows = cp.run_matrix(cp.make_matrix(["a"], ["current"], 3), hwnd_fn=nowin, cap_s=30, progress=msgs.append)
    assert len(rows) == 2 and not any(r["started"] for r in rows)  # aborted after 2 in a row


# -- results files -----------------------------------------------------------------------------------------------------
def test_results_are_written_as_json_and_markdown_and_claim_no_clear(tmp_path):
    meta = dict(stamp="t", starts=["current", "new"], attempts=2, cap_s=30)
    d = cp.out_dir("20261211-000000", tmp_path)
    res = cp.write_outputs(ROWS, meta, d)
    doc = json.loads(Path(res["json"]).read_text(encoding="utf-8"))
    assert doc["schema"] == "aether.brain-compare.v1" and "UNVERIFIED" in doc["evidence"]
    assert doc["aggregate"]["combos"]["a"]["started"] == 2 and len(doc["runs"]) == 4
    md = Path(res["md"]).read_text(encoding="utf-8")
    assert "| a | 3 | 2 |" in md and "not a game clear" in md and "UNVERIFIED" in md
    assert d.parent == tmp_path.resolve()


def test_results_are_refused_inside_the_repository():
    with pytest.raises(ValueError, match="outside the repository"):
        cp.out_dir("x", ROOT / "evidence")
    assert not cp.OUT_ROOT.resolve().is_relative_to(ROOT)  # the default is outside too


def test_main_without_go_only_prints_the_plan(capsys):
    assert cp.main(["--combos", "rule_only,table_learner", "--starts", "current,new", "--attempts", "2"]) == 0
    out = capsys.readouterr().out
    assert "8 jobs planned; nothing run" in out and out.count("brain_runner.py") == 8
    assert cp.main(["--combos", "nope"]) == 2
    assert cp.main(["--combos", "rule_only", "--starts", "bogus"]) == 2


# -- start points (pure planning, read-only) ---------------------------------------------------------------------------
def make_saves(d):
    names = ["old save", "armory a", "bot dock 1"]
    for i, n in enumerate(names):
        p = d / n
        p.write_bytes(b"x" * 8192)
        t = time.time() - 1000 + i * 100
        os.utime(p, (t, t))
    (d / "desktop.ini").write_text("x")


def test_saves_are_listed_newest_first_plus_new_game_and_nothing_is_modified(tmp_path):
    make_saves(tmp_path)
    before = {p.name: (p.stat().st_mtime, p.stat().st_size) for p in tmp_path.iterdir()}
    pts = sp.list_start_points(tmp_path)
    assert [(p.kind, p.name) for p in pts] == [
        ("save", "bot dock 1"),
        ("save", "armory a"),
        ("save", "old save"),
        ("new", None),
    ]
    assert [p.row for p in pts[:3]] == [0, 1, 2] and pts[1].protected and not pts[0].protected
    assert {p.name: (p.stat().st_mtime, p.stat().st_size) for p in tmp_path.iterdir()} == before
    assert len(sp.list_start_points(tmp_path, limit=1, include_new=False, include_current=True)) == 2


def test_start_spec_round_trips_and_bad_specs_are_refused():
    assert sp.parse_start("new").kind == "new" and sp.parse_start("current").spec == "current"
    s = sp.parse_start("save:bot dock 1")
    assert s.spec == "save:bot dock 1" and s.label == "save-bot_dock_1"
    for bad in ("", "save:", "load", "SAVE:x"):
        with pytest.raises(ValueError):
            sp.parse_start(bad)
    assert sp.list_start_points(None) == [sp.StartPoint("new")]


def test_plan_start_uses_the_row_at_planning_time(tmp_path):
    make_saves(tmp_path)
    assert sp.plan_start("current") == []
    assert sp.plan_start("new") == so.plan_new_game()
    assert sp.plan_start("save:old save", tmp_path) == so.plan_load(2)
    with pytest.raises(so.SaveNotFound):
        sp.plan_start("save:missing", tmp_path)
    with pytest.raises(ValueError):
        sp.plan_start("save:old save")


def test_apply_start_calls_the_live_driver_only_through_the_injected_functions(tmp_path):
    make_saves(tmp_path)
    seen = []

    class R:
        def __init__(self, ok, why="", hwnd=None):
            self.ok, self.why, self.hwnd, self.stage = ok, why, hwnd, "s00a"

    def loader(h, name, **kw):
        seen.append(("load", h, name))
        return R(True)

    def newer(h, allow_close=False):
        seen.append(("new", h))
        return R(True, hwnd=777)

    assert sp.apply_start("current", 5, loader=loader, new_game=newer).hwnd == 5 and seen == []
    r = sp.apply_start("save:old save", 5, savedir=tmp_path, loader=loader, new_game=newer)
    assert r.ok and r.hwnd == 5 and seen == [("load", 5, "old save")]
    r = sp.apply_start("new", 5, loader=loader, new_game=newer, allow_close=True)
    assert r.ok and r.hwnd == 777  # a new game relaunches the game: the new handle is passed on
    miss = sp.apply_start("save:gone", 5, savedir=tmp_path, loader=loader, new_game=newer)
    assert not miss.ok and "no such save" in miss.why and len(seen) == 2  # failed before any key
    assert not sp.apply_start("bogus", 5, loader=loader, new_game=newer).ok


def test_apply_start_never_raises_when_the_live_driver_fails_or_is_missing(tmp_path):
    def boom(*a, **k):
        raise RuntimeError("window gone")

    r = sp.apply_start("new", 5, loader=boom, new_game=boom, allow_close=True)
    assert not r.ok and "raised RuntimeError" in r.why
    make_saves(tmp_path)
    r = sp.apply_start("save:old save", 5, savedir=tmp_path, loader=boom, new_game=boom)
    assert not r.ok and "raised" in r.why


# -- regressions from review (all SYNTHETIC) ---------------------------------------------------------------------------
def test_setup_failures_are_not_started_runs_and_abort_the_matrix_synthetic(tmp_path):
    for outcome in ("stopped:telemetry_unavailable", "stopped:no_frames"):
        launch = launcher(tmp_path, {("a", "current"): dict(outcome=outcome, why=outcome.split(":")[1])})
        row = cp.run_job(cp.Job("a", "current", 1), 5, cap_s=30, launch=launch)
        assert row["started"] is False and row["outcome"] == outcome
    launch = launcher(tmp_path, {("a", "current"): dict(outcome="stopped:no_frames", why="no_frames")})
    rows = cp.run_matrix(
        cp.make_matrix(["a"], ["current"], 6), hwnd_fn=lambda: 1, cap_s=30, launch=launch, progress=lambda s: None
    )
    assert len(rows) == 2  # aborted after 2 setup failures in a row
    assert cp.aggregate(rows)["combos"]["a"]["started"] == 0


def test_markdown_cells_cannot_break_the_table_synthetic():
    rows = [dict(combo="a", start="current", attempt=1, started=True, outcome="stopped:x", why="brain_stop: a | b\nc",
                 stages_reached=1, game_overs=0, alerts=0, mean_life_frac=1.0, seconds=1.0, goal_reached=False)]  # fmt: skip
    md = cp.to_markdown(rows, cp.aggregate(rows), {})
    lines = [ln for ln in md.splitlines() if "brain_stop" in ln]
    assert len(lines) == 2 and all("a / b c" in ln for ln in lines)
    assert sorted(ln.count("|") for ln in lines) == [11, 12]  # runs table: 10 columns, per-combo table: 11


def test_build_cmd_keeps_goal_new_stages_zero_so_the_runner_can_refuse_it_synthetic():
    cmd = cp.build_cmd(cp.Job("a", "current", 1), 1, cap_s=5, goal_new_stages=0)
    assert cmd[cmd.index("--goal-new-stages") + 1] == "0"
    assert cp.main(["--combos", "rule_only", "--goal-new-stages", "0"]) == 2


def test_fixed_hwnd_with_a_new_start_is_refused_when_running_synthetic(capsys):
    assert cp.main(["--combos", "rule_only", "--starts", "new", "--hwnd", "5", "--go", "--allow-close"]) == 2
    assert "hwnd" in capsys.readouterr().out
    assert cp.main(["--combos", "rule_only", "--starts", "new", "--hwnd", "5"]) == 0  # a plan only is fine


CHILD = (
    "import sys,time,pathlib\n"
    "stop=pathlib.Path(sys.argv[1]); honour=sys.argv[2]=='1'\n"
    "print('up',flush=True)\n"
    "while True:\n"
    "    if honour and stop.exists():\n"
    "        print('clean_exit',flush=True); sys.exit(0)\n"
    "    time.sleep(0.02)\n"
)


def _child(tmp_path, honour):
    script = tmp_path / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    return [sys.executable, "-u", str(script), str(tmp_path / "x.stop"), "1" if honour else "0"]


def test_launch_timeout_asks_the_runner_to_stop_before_killing_it_synthetic(tmp_path):
    """SYNTHETIC: a stand-in child that only watches the stop file (no game, no keys)."""
    stop = tmp_path / "x.stop"
    code, lines = cp._launch(_child(tmp_path, True), 1.0, stop_file=stop, stop_wait_s=10.0)
    assert code == "timeout" and "clean_exit" in lines  # it ran its own cleanup path: it was not killed
    assert not stop.exists()  # the stop file this function made is removed again


def test_launch_timeout_terminates_a_runner_that_ignores_the_stop_file_synthetic(tmp_path):
    stop = tmp_path / "x.stop"
    t0 = time.time()
    code, lines = cp._launch(_child(tmp_path, False), 0.5, stop_file=stop, stop_wait_s=0.5, term_wait_s=5.0)
    assert code == "timeout" and "clean_exit" not in lines and time.time() - t0 < 20
    assert not stop.exists()


def test_launch_returns_the_exit_code_of_a_run_that_finishes_synthetic(tmp_path):
    code, lines = cp._launch([sys.executable, "-c", "print('hi')"], 30.0, stop_file=tmp_path / "s")
    assert code == 0 and lines == ["hi"]
    assert subprocess is not None


def test_apply_start_blocked_budget_and_failure_results_synthetic(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "save_ops_live", None)  # import raises ImportError
    r = sp.apply_start("new", 5, allow_close=True)
    assert not r.ok and r.why.startswith("BLOCKED") and r.hwnd is None
    assert sp.default_savedir() is None
    make_saves(tmp_path)
    seen = []

    class Bad:
        ok, why, stage = False, "menu not found", None

    def loader(h, name, **kw):
        seen.append((h, name, kw))
        return Bad()

    r = sp.apply_start("save:old save", 5, savedir=tmp_path, loader=loader, new_game=loader, budget_s=33.0)
    assert not r.ok and r.why == "menu not found" and seen[0][:2] == (5, "old save") and seen[0][2]["budget_s"] == 33.0
    r = sp.apply_start("new", 5, loader=loader, new_game=lambda h, allow_close=False: Bad(), allow_close=True)
    assert not r.ok and r.hwnd == 5
    # no folder known: the loader is called with just (h, name)
    monkeypatch.setattr(sp, "default_savedir", lambda: None)
    sp.apply_start("save:x", 6, loader=loader, new_game=loader)
    assert seen[-1] == (6, "x", {})


def test_new_start_is_refused_without_allow_close_and_never_calls_the_driver_synthetic():
    """SYNTHETIC: a 'new' start kills the running game, so it needs an explicit opt-in (the regression: it used to call
    new_game(h) with no allow_close, which the real save_ops_live.new_game always refuses)."""
    calls = []

    def newer(h, via="relaunch", budget_s=240.0, evidence=None, allow_close=False):  # the real signature's shape
        calls.append(allow_close)

        class R:
            ok, why, hwnd, stage = True, "ok", 9, "s00a"

        return R()

    r = sp.apply_start("new", 5, new_game=newer)
    assert not r.ok and r.why.startswith("BLOCKED") and "allow_close" in r.why and r.hwnd == 5 and calls == []
    r = sp.apply_start("new", 5, new_game=newer, allow_close=True)
    assert r.ok and r.hwnd == 9 and calls == [True]  # the opt-in is passed through to the live driver


def test_apply_start_imports_the_live_module_only_for_the_callable_it_needs_synthetic(tmp_path, monkeypatch):
    """SYNTHETIC: a save start with only a loader injected must not need save_ops_live (and a new start only new_game)."""
    monkeypatch.setitem(sys.modules, "save_ops_live", None)  # any import of it raises
    make_saves(tmp_path)

    class R:
        ok, why, hwnd, stage = True, "ok", None, None

    r = sp.apply_start("save:old save", 5, savedir=tmp_path, loader=lambda h, name, **kw: R())
    assert r.ok and not r.why.startswith("BLOCKED")
    r = sp.apply_start("new", 5, new_game=lambda h, allow_close=False: R(), allow_close=True)
    assert r.ok
    r = sp.apply_start("save:old save", 5, savedir=tmp_path)  # nothing injected: now the import is needed
    assert not r.ok and r.why.startswith("BLOCKED")


def test_allow_close_flag_is_forwarded_to_brain_runner_synthetic():
    """SYNTHETIC: build_cmd adds --allow-close only when asked, and run_matrix passes it down to every job."""
    job = cp.Job("a", "new", 1)
    assert "--allow-close" not in cp.build_cmd(job, 1, cap_s=5)
    assert "--allow-close" in cp.build_cmd(job, 1, cap_s=5, allow_close=True)
    seen = []

    def launch(cmd, timeout_s):
        seen.append(cmd)
        return 0, []

    cp.run_matrix([job], hwnd_fn=lambda: 1, cap_s=5, launch=launch, allow_close=True, progress=lambda m: None)
    assert "--allow-close" in seen[0]


def test_main_refuses_a_new_start_without_allow_close_when_running_synthetic(capsys):
    """SYNTHETIC: --go with a 'new' start and no --allow-close is refused before anything runs (exit 2)."""
    assert cp.main(["--combos", "rule_only", "--starts", "new", "--go"]) == 2
    assert "allow-close" in capsys.readouterr().out
