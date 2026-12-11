"""Model-combination comparison harness: runs a matrix of combos x start points x attempts through brain_runner.py as
subprocesses (the way trials.py runs the older brains), collects each run record and video path, and writes a results
table (JSON + markdown) OUTSIDE the repo under ~/Aether-evidence/compare/<stamp>/.

python compare.py --combos rule_only,table_learner --starts save:bot-a,new --attempts 3 --cap-s 240 --allow-close --dry-run
python compare.py --combos all --starts current --attempts 2 --go          LIVE: sends keys through brain_runner

Without --go nothing is run (the matrix and the command lines are printed). With --go each job is one brain_runner
process: it applies its own start point, drives the game with the combo, records a video and writes a run record.
Jobs are interleaved (attempt-major, then start, then combo) so slow drift in the game state hits every combo alike.
The game window is looked up again for every job (a new game relaunches it and the old handle dies).

Per-combo metrics (computed from the run records, only for runs that actually started):
  stages reached (mean, max: distinct stage ids seen), time to first new stage (mean over the runs that had one),
  deaths (game overs), alerts (rising edges of an alert reading), mean life fraction, goal stage reached (n / N).
A goal is a stage-id candidate set by the combo or the command line. NOTHING here claims a game clear: that stays a
person's decision from the recordings. Results from this harness are runner metrics (UNVERIFIED as gameplay evidence)
until someone has watched the videos. The aggregation is SYNTHETIC-tested only; no live matrix has been run.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

RUNNER = HERE / "brain_runner.py"
COMBOS = REPO / "game-packs" / "mgs1" / "brain-combos.json"
OUT_ROOT = Path.home() / "Aether-evidence" / "compare"
GRACE_S = 300.0  # on top of --cap-s: start point (a relaunch can take minutes), recording start, cleanup
STOP_FILE = HERE / "dock_runner.stop"  # the file brain_runner watches by default
STOP_WAIT_S = 20.0  # after a timeout: how long the runner gets to exit by itself once the stop file exists
TERM_WAIT_S = 10.0
SETUP_FAILURES = ("stopped:telemetry_unavailable", "stopped:no_frames")  # the run never drove the game
LABEL = "UNVERIFIED (runner metrics; a person confirms from the recordings; no clear is claimed)"


@dataclass(frozen=True)
class Job:
    combo: str
    start: str
    attempt: int

    @property
    def key(self):
        return (self.combo, self.start)


def make_matrix(combos, starts, attempts) -> list[Job]:
    """Interleaved job list: for attempt, for start, for combo."""
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    if not combos or not starts:
        raise ValueError("need at least one combo and one start point")
    return [Job(c, s, a) for a in range(1, attempts + 1) for s in starts for c in combos]


def build_cmd(
    job: Job, hwnd, *, cap_s, max_game_overs=3, goal_stage=None, goal_new_stages=None, allow_close=False, extra=()
):
    """The brain_runner command line for one job."""
    cmd = [
        sys.executable,
        "-u",
        str(RUNNER),
        str(hwnd),
        "--combo",
        job.combo,
        "--start",
        job.start,
        "--cap-s",
        str(cap_s),
        "--max-game-overs",
        str(max_game_overs),
        "--attempt",
        str(job.attempt),
    ]
    if goal_stage:
        cmd += ["--goal-stage", goal_stage]
    elif goal_new_stages is not None:
        cmd += ["--goal-new-stages", str(goal_new_stages)]
    if allow_close:
        cmd.append("--allow-close")
    return cmd + list(extra)


# -- reading one run ---------------------------------------------------------------------------------------------------
def parse_events(lines) -> dict:
    """Pick what compare needs out of brain_runner's JSON-lines stdout: the run_record path, the recording path, the stop
    reason, and the start point result. Lines that are not JSON are ignored."""
    out: dict = {}
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        k = e.get("kind")
        if k == "run_record":
            out["record"] = e.get("path")
        elif k == "recording":
            out["video"] = e.get("path")
        elif k == "stop":
            out["why"] = e.get("why")
        elif k == "start_point":
            out["start_point"] = e
        elif k == "error":
            out["error"] = e.get("why")
    return out


def load_record(path) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def extract(job: Job, events: dict, record: dict | None, exit_code=None, note="") -> dict:
    """One flat result row from a run record (record None = the run left none: counted as not started)."""
    row = dict(
        combo=job.combo,
        start=job.start,
        attempt=job.attempt,
        exit_code=exit_code,
        record=events.get("record"),
        video=events.get("video"),
        note=note,
    )
    if record is None:
        row.update(started=False, outcome="no_record", why=events.get("error") or events.get("why") or "no run record")
        return row
    x = record.get("extra") or {}
    outcome = str(record.get("outcome", "unknown"))
    row.update(
        started=outcome != "not_started" and outcome not in SETUP_FAILURES,
        outcome=outcome,
        why=x.get("why"),
        seconds=x.get("seconds"),
        stages_seen=x.get("stages_seen") or [],
        stages_reached=x.get("stages_reached"),
        time_to_first_new_stage_s=x.get("time_to_first_new_stage_s"),
        transitions=x.get("transitions") or [],
        game_overs=x.get("game_overs"),
        alerts=x.get("alerts"),
        mean_life_frac=x.get("mean_life_frac"),
        goal=x.get("goal"),
        goal_reached=bool(x.get("goal_reached")),
        skill_steps=x.get("skill_steps") or {},
        models_loaded=x.get("models_loaded"),
        video=x.get("video") or row["video"],
    )
    return row


def run_job(
    job: Job,
    hwnd,
    *,
    cap_s,
    max_game_overs=3,
    goal_stage=None,
    goal_new_stages=None,
    log_dir=None,
    launch=None,
    allow_close=False,
):
    """Run one job as a subprocess and return its result row. Never raises. `launch(cmd, timeout_s)` ->
    (exit_code, stdout_lines) replaces the subprocess (tests)."""
    cmd = build_cmd(
        job,
        hwnd,
        cap_s=cap_s,
        max_game_overs=max_game_overs,
        goal_stage=goal_stage,
        goal_new_stages=goal_new_stages,
        allow_close=allow_close,
    )
    launch = launch or _launch
    note = ""
    try:
        code, lines = launch(cmd, cap_s + GRACE_S)
    except Exception as e:  # noqa: BLE001 - a failed launch is a failed run, not a crashed matrix
        code, lines, note = None, [], f"launch failed: {type(e).__name__}: {str(e)[:160]}"
    if log_dir is not None:
        try:
            p = Path(log_dir) / f"run_{job.attempt:02d}_{job.combo}_{_slug(job.start)}.jsonl"
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass
    ev = parse_events(lines)
    rec = load_record(ev["record"]) if ev.get("record") else None
    return extract(job, ev, rec, code, note)


def _slug(s):
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in s)


def _launch(cmd, timeout_s, *, stop_file=STOP_FILE, stop_wait_s=STOP_WAIT_S, term_wait_s=TERM_WAIT_S):
    """Run one runner process. On a timeout the child is NOT killed at once: its finally block is what releases the held
    keys, stops the recorder and writes the run record. So first the stop file is created (brain_runner watches it) and the
    child gets `stop_wait_s` to exit by itself; only then terminate, and kill as the last resort. The stop file this
    function created is removed again. After a "timeout" (and especially after a kill) check that no key is left held."""
    p = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace"
    )
    try:
        out, _ = p.communicate(timeout=timeout_s)
        return p.returncode, out.splitlines()
    except subprocess.TimeoutExpired:
        pass
    stop_file = Path(stop_file)
    made = not stop_file.exists()
    try:
        if made:
            stop_file.touch()
        try:
            out, _ = p.communicate(timeout=stop_wait_s)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                out, _ = p.communicate(timeout=term_wait_s)
            except subprocess.TimeoutExpired:
                p.kill()
                out, _ = p.communicate()
    finally:
        if made:
            try:
                stop_file.unlink()
            except OSError:
                pass
    return "timeout", (out or "").splitlines()


# -- aggregation (pure) ------------------------------------------------------------------------------------------------
def _mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float)) and not isinstance(x, bool)]
    return None if not xs else round(sum(xs) / len(xs), 3)


def aggregate(rows: list[dict]) -> dict:
    """{combo: metrics} over the rows, plus per (combo, start) cells under "cells". Only started runs enter the means;
    runs that did not start are counted in start_failures. goal_reached counts runs whose stop was the goal."""

    def metrics(rs):
        started = [r for r in rs if r.get("started")]
        stops = Counter(str(r.get("why")) for r in started)
        reached = [r["stages_reached"] for r in started if isinstance(r.get("stages_reached"), int)]
        first = [r["time_to_first_new_stage_s"] for r in started if r.get("time_to_first_new_stage_s") is not None]
        return dict(
            runs=len(rs),
            started=len(started),
            start_failures=len(rs) - len(started),
            stages_reached_mean=_mean(reached),
            stages_reached_max=max(reached) if reached else None,
            runs_with_new_stage=len(first),
            time_to_first_new_stage_s_mean=_mean(first),
            deaths_total=sum(r.get("game_overs") or 0 for r in started),
            deaths_mean=_mean([r.get("game_overs") for r in started]),
            alerts_total=sum(r.get("alerts") or 0 for r in started),
            alerts_mean=_mean([r.get("alerts") for r in started]),
            mean_life_frac=_mean([r.get("mean_life_frac") for r in started]),
            seconds_mean=_mean([r.get("seconds") for r in started]),
            goal_reached=sum(1 for r in started if r.get("goal_reached")),
            stop_reasons=dict(stops.most_common()),
        )

    combos = sorted({r["combo"] for r in rows})
    out: dict = {c: metrics([r for r in rows if r["combo"] == c]) for c in combos}
    cells = {}
    for c in combos:
        for s in sorted({r["start"] for r in rows if r["combo"] == c}):
            cells[f"{c} | {s}"] = metrics([r for r in rows if r["combo"] == c and r["start"] == s])
    return {"combos": out, "cells": cells}


def _fmt(v):
    """A table cell: None as "-", and no character that would break a markdown table row."""
    return "-" if v is None else " ".join(str(v).replace("|", "/").split())


def to_markdown(rows, agg, meta) -> str:
    L = ["# Brain combination comparison", "", f"Evidence: {LABEL}.", ""]
    for k in ("stamp", "starts", "attempts", "cap_s", "goal", "max_game_overs"):
        if k in meta:
            L.append(f"- {k}: {meta[k]}")
    L += [
        "",
        "## Per combo",
        "",
        "| combo | runs | started | stages mean | stages max | first new stage s | deaths mean | alerts mean | life mean | goal stage | top stop |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c, m in agg["combos"].items():
        top = next(iter(m["stop_reasons"]), "-")
        L.append(
            f"| {_fmt(c)} | {m['runs']} | {m['started']} | {_fmt(m['stages_reached_mean'])} | {_fmt(m['stages_reached_max'])} "
            f"| {_fmt(m['time_to_first_new_stage_s_mean'])} ({m['runs_with_new_stage']}) | {_fmt(m['deaths_mean'])} "
            f"| {_fmt(m['alerts_mean'])} | {_fmt(m['mean_life_frac'])} | {m['goal_reached']}/{m['started']} | {_fmt(top)} |"
        )
    L += [
        "",
        "## Per combo and start point",
        "",
        "| cell | started | stages mean | deaths mean | alerts mean | goal stage |",
        "|---|---|---|---|---|---|",
    ]
    for k, m in agg["cells"].items():
        L.append(
            f"| {_fmt(k)} | {m['started']}/{m['runs']} | {_fmt(m['stages_reached_mean'])} | {_fmt(m['deaths_mean'])} "
            f"| {_fmt(m['alerts_mean'])} | {m['goal_reached']}/{m['started']} |"
        )
    L += [
        "",
        "## Runs",
        "",
        "| combo | start | attempt | outcome | why | stages | deaths | alerts | video | record |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        L.append(
            f"| {_fmt(r['combo'])} | {_fmt(r['start'])} | {r['attempt']} | {_fmt(r.get('outcome'))} | {_fmt(r.get('why'))} "
            f"| {_fmt(r.get('stages_reached'))} | {_fmt(r.get('game_overs'))} | {_fmt(r.get('alerts'))} "
            f"| {_fmt(r.get('video'))} | {_fmt(r.get('record'))} |"
        )
    L += [
        "",
        "A stop with goal_stage_candidate means the goal stage id was entered; it is not a game clear. Declared models are not",
        "loaded by the runner (models_loaded is false in every record); a combo name is a decision structure, not a model run.",
        "",
    ]
    return "\n".join(L)


def out_dir(stamp, root=None) -> Path:
    """<root>/<stamp>, refused when it would sit inside the repository (personal captures and results stay outside)."""
    d = Path(root or OUT_ROOT).resolve() / stamp
    if d == REPO or REPO in d.parents:
        raise ValueError("results must be written outside the repository")
    return d


def write_outputs(rows, meta, d: Path) -> dict:
    """results.json + results.md in `d` (created). Returns {"json": path, "md": path, "aggregate": agg}."""
    d.mkdir(parents=True, exist_ok=True)
    agg = aggregate(rows)
    doc = dict(schema="aether.brain-compare.v1", evidence=LABEL, meta=meta, aggregate=agg, runs=rows)
    pj, pm = d / "results.json", d / "results.md"
    pj.write_text(json.dumps(doc, indent=2, default=str) + "\n", encoding="utf-8")
    pm.write_text(to_markdown(rows, agg, meta), encoding="utf-8")
    return {"json": str(pj), "md": str(pm), "aggregate": agg}


# -- main ------------------------------------------------------------------------------------------------------------
def known_combos(path=COMBOS) -> list[str]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    return [k for k in d if not k.startswith("_")]


def find_hwnd():  # pragma: no cover - live
    from game_target import get as get_target

    return get_target("stock").find()


def run_matrix(jobs, *, hwnd_fn, cap_s, max_game_overs=3, goal_stage=None, goal_new_stages=None, log_dir=None,
               launch=None, abort_after_start_failures=2, progress=print, allow_close=False):  # fmt: skip
    """Run the jobs in order; stop early after `abort_after_start_failures` runs in a row that did not start (something
    is wrong with the save tooling or the game: more attempts would not help). Returns the list of result rows."""
    rows, fails = [], 0
    for j in jobs:
        try:
            hwnd = hwnd_fn()
        except Exception as e:  # noqa: BLE001
            rows.append(extract(j, {}, None, None, f"game window not found: {type(e).__name__}: {str(e)[:120]}"))
            fails += 1
        else:
            rows.append(
                run_job(
                    j,
                    hwnd,
                    cap_s=cap_s,
                    max_game_overs=max_game_overs,
                    goal_stage=goal_stage,
                    goal_new_stages=goal_new_stages,
                    log_dir=log_dir,
                    launch=launch,
                    allow_close=allow_close,
                )  # fmt: skip
            )
            fails = 0 if rows[-1].get("started") else fails + 1
        progress(json.dumps({k: rows[-1].get(k) for k in ("combo", "start", "attempt", "outcome", "why", "video")}))
        if fails >= abort_after_start_failures:
            progress(json.dumps({"abort": f"{fails} runs in a row did not start", "remaining": len(jobs) - len(rows)}))
            break
    return rows


def main(argv=None) -> int:  # pragma: no cover - CLI around run_matrix
    p = argparse.ArgumentParser(prog="compare.py", description=__doc__.split("\n\n")[0])
    p.add_argument("--combos", default="all", help="comma list of combo names, or all")
    p.add_argument("--starts", default="current", help="comma list of new | current | save:<name>")
    p.add_argument("--attempts", type=int, default=1)
    p.add_argument("--cap-s", type=float, default=240.0)
    p.add_argument("--max-game-overs", type=int, default=3)
    p.add_argument("--goal-stage", default=None)
    p.add_argument("--goal-new-stages", type=int, default=None)
    p.add_argument(
        "--out", default=None, help="results root (default ~/Aether-evidence/compare); never inside the repo"
    )
    p.add_argument("--hwnd", type=int, default=None, help="fixed window handle (default: look the game up per job)")
    p.add_argument(
        "--go", action="store_true", help="actually run the jobs (sends keys); without it only print the plan"
    )
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--allow-close",
        action="store_true",
        help="let a 'new' start close and relaunch the running game (discards unsaved progress)",
    )
    a = p.parse_args(argv)
    names = known_combos() if a.combos == "all" else [c.strip() for c in a.combos.split(",") if c.strip()]
    unknown = sorted(set(names) - set(known_combos()))
    if unknown:
        print(f"unknown combos {unknown}; known: {known_combos()}")
        return 2
    from start_points import parse_start

    if a.goal_new_stages is not None and a.goal_new_stages < 1:
        print("bad matrix: --goal-new-stages must be >= 1")
        return 2
    starts = [s.strip() for s in a.starts.split(",") if s.strip()]
    try:
        for s in starts:
            parse_start(s)
        jobs = make_matrix(names, starts, a.attempts)
    except ValueError as e:
        print(f"bad matrix: {e}")
        return 2
    if "new" in starts and not a.allow_close and a.go and not a.dry_run:
        print("bad matrix: a 'new' start closes and relaunches the game; add --allow-close or drop 'new'")
        return 2
    if a.hwnd and "new" in starts and a.go:
        print("bad matrix: a fixed --hwnd cannot be combined with a 'new' start (the relaunch invalidates the handle)")
        return 2
    if a.dry_run or not a.go:
        for j in jobs:
            print(" ".join(build_cmd(j, a.hwnd or "<hwnd>", cap_s=a.cap_s, max_game_overs=a.max_game_overs,
                                     goal_stage=a.goal_stage, goal_new_stages=a.goal_new_stages,
                                     allow_close=a.allow_close)))  # fmt: skip
        print(f"{len(jobs)} jobs planned; nothing run (add --go to run)")
        return 0
    stamp = time.strftime("%Y%m%d-%H%M%S")
    d = out_dir(stamp, a.out)
    d.mkdir(parents=True, exist_ok=True)
    rows = run_matrix(jobs, hwnd_fn=(lambda: a.hwnd) if a.hwnd else find_hwnd, cap_s=a.cap_s,
                      max_game_overs=a.max_game_overs, goal_stage=a.goal_stage,
                      goal_new_stages=a.goal_new_stages, log_dir=d, allow_close=a.allow_close)  # fmt: skip
    meta = dict(stamp=stamp, combos=names, starts=starts, attempts=a.attempts, cap_s=a.cap_s,
                max_game_overs=a.max_game_overs, goal=a.goal_stage or a.goal_new_stages, planned=len(jobs),
                completed=len(rows))  # fmt: skip
    res = write_outputs(rows, meta, d)
    print(json.dumps({"results": res["json"], "markdown": res["md"]}))
    return 0


__all__ = [
    "Job",
    "aggregate",
    "build_cmd",
    "extract",
    "make_matrix",
    "out_dir",
    "parse_events",
    "run_job",
    "run_matrix",
    "to_markdown",
    "write_outputs",
]

if __name__ == "__main__":
    sys.exit(main())
