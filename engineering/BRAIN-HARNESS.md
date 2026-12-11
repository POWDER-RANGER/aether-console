# Brain harness: live brain runner and model-combination comparison

Status: written 2026-12-11, offline. Everything below is SYNTHETIC-tested only (fake telemetry, fake frame labels, fake
clock, fake adapter). Nothing here has been run against the live game: every live path is UNVERIFIED.

Files (profile `mgs1`):

| file | role |
|---|---|
| `agent-eval/live/brain_runner.py` | live runner: drives the game window with a Brain built from a named combo |
| `agent-eval/live/compare.py` | runs combos x start points x attempts as subprocesses, writes a results table |
| `agent-eval/live/start_points.py` | pure start-point planning + glue to `save_ops_live` |
| `game-packs/mgs1/brain-combos.json` | the combos (owned by the skills work; the runner reads it) |
| `tests/agent_eval/test_brain_runner.py`, `test_compare.py` | SYNTHETIC tests |

## brain_runner.py

```
python brain_runner.py <hwnd> --combo <name> [--start new|current|save:<name>] [--cap-s 240]
                       [--max-game-overs 3] [--goal-stage ID | --goal-new-stages N]
                       [--target stock] [--attempt N] [--no-record] [--no-world] [--seed 0]
                       [--combos <json>] [--stop-file <path>] [--allow-close]
```

Modelled on `nav_runner.py` and with the same safety design:

- Input only through `KeyboardMouseAdapter` + `LatchedOutput`. The game is brought to the front once, then a focus guard
  stops the run on focus loss. Every key hold re-checks the stop file and focus every 30 ms. When the game is not in
  front, nothing is sent (tested: focus lost before the first frame, mid-run, mid-combo, and an unarmed guard).
- Stop file (`dock_runner.stop`, the one every runner shares), a time cap (checked BETWEEN moves: a run can overshoot `--cap-s`
  by up to one move's length, e.g. a long wait or combo), focus loss, a refused frame, lost telemetry,
  repeated deaths, a skill that ends the run, or the goal predicate end the run. Keys are released on every exit path.
- Per-attempt video via `target.recorder` into the Aether-runs folder, a run record via `run_record.write_record`
  outside the repo, `finish()` steps each in their own try/except.
- Setup errors (unknown combo, bad goal, bad start spec) are refused before anything touches the game (exit code 2).
- Exit codes: 0 ran, 1 exception, 2 setup refused, 3 start point failed, 4 telemetry unavailable, 5 no frames.

### Moves

Executes `move`, `tap`, `combo` and `wait`. `done` ends the run (`brain_done`), `stop` ends it (`brain_stop: <why>`). Each
Move is re-validated with `skills.base.move_problems` before it is sent. Buttons the key map cannot press are dropped
and counted (`dropped_buttons` in the record), never sent. The key map is the one `nav_runner` uses plus START; BACK
(Escape) is not mapped, so no skill can open the pause menu through this runner.

### Supervision (the runner's, not the skills')

`nav_gate.Gate` is composed, not edited, by `StageGate`:

- skip codec/black with Space only with a fresh label and a still player; START only on the Continue screen with life 0 for
  3 reads; stall clock on play time (15 s without movement stops the run).
- Stage logic works for any stage. The first stage read becomes the gate's stage. A later stage change is logged as a
  `transition` event ({from, to, t}) and the run goes on: a fresh Gate is swapped in for the new stage (the stall clock
  restarts, the death count and "seen play" carry over). The run record lists every transition.
- Deaths: `--max-game-overs N` allows N game overs (the N+1th stops the run). The Gate's own limit
  (`nav_gate.MAX_GAME_OVERS`, 3 at the time of writing) still applies, so the effective limit is `min(N, 3)`; to allow more,
  that constant has to change in `nav_gate.py` (not touched here). The runner prints a `warning` event when N is larger,
  and the run record carries both `max_game_overs` (requested) and `max_game_overs_effective`. A stage change during a death
  sequence keeps the Continue-screen timing (it is carried across the gate swap).
- After a respawn the Brain is reset.

### Goal predicate

Optional `goal` object in the combo entry, or `--goal-stage ID` / `--goal-new-stages N` (command line wins):
`{"stage": "s01a"}`, `{"stage_in": ["s01a","s02a"]}`, `{"new_stages": 2}`. Only stages entered by a transition count, and the stage the run
began in never counts, not even after leaving it and coming back (so a stray stage reading cannot end a run, and a goal
naming the first stage cannot fire). `new_stages` counts distinct stages other than the first. Reaching it stops the run with outcome `goal_stage_candidate`. The runner
never claims a game clear; a person confirms from the recording.

### Models

No model is loaded by this runner: no planner or policy function is plumbed in. `llm_planner` therefore uses the
deterministic stub and `nitrogen_policy` has no model, so every decision comes from the rule fallback. The run record
lists declared models with `backend: none` and `loaded: false`, and `extra.models_loaded` is `false`. Comparing combos
today compares decision structures (rule table, learned table, stub planner, vote), not language or policy models.
Any real model needs its own wrapper, a licence check (the policy model named in the combos is non-commercial research
only) and weights that stay outside the repo. NOT IMPLEMENTED.

### Not wired (NOT IMPLEMENTED)

- `nav_runner`'s bounded safe-exit for low oxygen (it needs `Nav.exit_step`). The Brain's own oxygen pre-emption is the
  only protection.
- A world snapshot is read every loop when the world reader opens (`--no-world` turns it off); its live cost per read is
  not measured.

### Run record (`extra`, read by compare.py; keep the names stable)

`combo, advisor, start, attempt, goal, cap_s, max_game_overs, max_game_overs_effective, models_loaded, why, seconds, goal_reached, steps, game_overs,
stage, first_stage, reads, mean_life_frac, min_life_frac, alerts, stages_seen, stages_reached, transitions[{from,to,t}],
time_to_first_new_stage_s, respawns, skips, skill_steps{}, move_kinds{}, dropped_buttons{}, video, start_result,
refused_frames, world_reader, brain_stats`. Outcome: `goal_stage_candidate`, `stopped:<why>` or `not_started`.

## start_points.py

Pure and read-only planning: `list_start_points(savedgames_dir)` lists the save files newest first (the order the game lists
them: modification time), flags the owner's protected saves, and appends `new`. It never writes, renames or deletes a file.
`plan_start(spec, dir)` returns the `save_ops` steps without sending anything. `apply_start(spec, hwnd)` is the only part that
sends keys, and only by calling `save_ops_live.load_save` / `save_ops_live.new_game` (which own their armed input session and
screen checks); a missing `save_ops_live` gives `ok=False` with "BLOCKED". A new game KILLS and relaunches the game (unsaved progress is lost), so it is refused (`ok=False`, "BLOCKED") unless
`allow_close=True` (`--allow-close` on `brain_runner.py` and `compare.py`); the result carries the new window handle.
`save_ops_live` is imported only for the callable a start needs (a save start needs only the loader, `new` only `new_game`). Row indexes shift whenever a save is written: rows are looked up at the moment of use.

Rule: `apply_start` sends controller output (through `save_ops_live`), so it may only be called from a live runner. The one
caller is `brain_runner.main`; `compare.py` never calls it (it only uses `parse_start`), it launches `brain_runner` instead.
The injectable `loader` / `new_game` parameters keep it testable without keys.

## compare.py

```
python compare.py --combos rule_only,table_learner --starts save:<name>,new --attempts 3 --cap-s 240 --allow-close --dry-run
python compare.py --combos all --starts current --attempts 2 --go        # LIVE
```

Without `--go` it only prints the planned command lines. With `--go` each job is one `brain_runner.py` subprocess (jobs are
interleaved attempt-major so drift hits every combo alike; the game window is found again for every job; after 2 runs in a row
that did not start the matrix aborts; a run that stopped on `telemetry_unavailable` or `no_frames` counts as not started).
When a job exceeds its time limit, the stop file is created first and the runner gets 20 s to release the keys, stop the
recorder and write its record; only then is it terminated (and killed after 10 s more). After such a timeout, check that no
key is left held. Output goes outside the repo to `~/Aether-evidence/compare/<stamp>/`:
`results.json` (schema `aether.brain-compare.v1`: meta, aggregate, runs), `results.md`, and one `run_NN_<combo>_<start>.jsonl`
event log per run.

Per-combo metrics (only runs that started enter the means): stages reached (mean, max), time to first new stage (mean over
runs that had one, and how many), deaths, alerts (rising edges of an alert reading), mean life fraction, goal stage reached
(n / started), stop reasons, plus the same per (combo, start) cell. For a fair comparison use save starts or `new`:
with `current`, later attempts begin wherever the previous one ended.

## Evidence

| claim | label |
|---|---|
| Focus loss, stop file, cap, stage-change logging, goal stop, move execution and aggregation behave as described on fake inputs | UNVERIFIED (passes SYNTHETIC tests only, 61 tests; never seen in the live game or window) |
| Any live run, key delivery, video, run record from a real game, save load / new game start | UNVERIFIED |
| `save_ops_live` start paths | UNVERIFIED (see SAVE-OPS.md) |
| Any combo beating another | NOT IMPLEMENTED (no live matrix has been run) |

## Adding `brain` to trials.py (not done: trials.py is not in this work's file list)

`trials.py` takes a brain name and builds its command in `brain_cmd`. To add this runner as `--brain brain`:

1. in `main()` allow `"brain"` in the accepted set and map it in `script = {..., "brain": "brain_runner.py"}`;
2. in `brain_cmd`, add `if brain == "brain": return [sys.executable, "-u", str(HERE / "brain_runner.py"), str(h), "--combo", COMBO, "--target", TARGET.name, "--cap-s", str(CAP_S)], HERE` with `COMBO` read from a new `--combo` flag (default `rule_only`);
3. the trial's own recording would duplicate the runner's: pass `--no-record` to the runner there.

`compare.py` is the intended entry for combination matrices; `trials.py` stays for the older brains.
