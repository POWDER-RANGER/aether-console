# Development snapshot ? 2026-12-09

Source: MSI aether-platform base 5752dbc plus current game-workbench files, companion snapshot 12afcc7, game packs, evaluation scripts and December 8 handoff.
- Root: platform/workbench. UI entry: scripts/ranger_console.py (?ther game workbench, not the separate Ranger Console).
- companion/: existing Powder Ranger Bot source, assets and tests.
- game-packs/: structured title knowledge; upstream reference index retained, downloaded third-party replay/split files excluded.
- agent-eval/: experimental code and reported model results. Checkpoint weights, logs and raw recordings excluded.
- docs/handoff/: latest owner requirements and prior verification. Prior tests are not new test results.
- Live game acceptance, full autonomous play and current Linux regression status remain unverified for this snapshot.
- External model downloads and local game installations must be supplied separately.
- Existing aether-platform and companion repositories remain unchanged. This is an independent current-source snapshot, not a history mirror.

## Run 2026-12-09 (cloud Linux, Python 3.13.18): branch claude/project-thread-vsk6lh

Labels follow AGENTS.md. Nothing here was run on Windows, on the MSI, with a controller or with a game.

Baseline before changes (VERIFIED, Linux only): root `pytest -q` 265 passed; `companion/` `pytest -q` 132 passed; `build_tokens.py --check` and `check_docs.py` pass. `ruff check .` FAILED with 157 findings (151 in `agent-eval/`, 6 import-order in `scripts/` and `tests/`) and `ruff format --check .` FAILED on 56 files (31 in `companion/`, 17 in `agent-eval/`, 7 in `scripts/`, 1 in `tests/`). CI runs both, so the CI lint step fails on `main` as imported. Left unchanged; see BACKLOG item 0.

Done this run:
- Game catalog (`scripts/game_catalog.py`). VERIFIED on Linux by SYNTHETIC fixtures (`tests/workbench/test_game_catalog.py`, 17 tests). Before: one malformed profile raised KeyError and emptied the library; unknown launch types vanished; executable and hint paths could leave their folders; window ownership compared Windows paths case-sensitively. Now each profile is validated on its own, bad/duplicate/unsupported profiles show as non-launchable cards with the reason, card ids are unique, and `target()` uses `same_executable`. The two shipped example profiles load exactly as before. The Tk library rendering of the reason text is UNVERIFIED (needs Windows).
- Supervised one-step (`scripts/supervised_step.py`, `scripts/step_fixture.py`, `src/aether/sim/receiver.py`). The console's step timing and Governor messages are now portable; `ranger_console.py` calls them with the same values. PARTIALLY VERIFIED: the Governor path and authority sequence pass 29 SYNTHETIC tests (`tests/workbench/test_supervised_step.py`), including focus never arriving, window identity change, focus loss mid-step, STOP at three points and no re-arm after STOP. The console's Tk/Win32 wiring of these functions is UNVERIFIED (py_compile only).
- Defect fixed: the step packet had no release frame, so DPAD_RIGHT stayed held until the console's 0.85 s window halted it. SYNTHETIC benchmark `evidence/step-delivery/20261209T154325Z/result.json` (200 motor seeds): hold 0.432-0.720 s (median 0.636) before, 0.432-0.444 s after, intended 0.450 s. Intent to first receipt 0.120-0.408 s (median 0.204), which is the motor model's humanized reaction delay. Wall clock on this Linux host: start messages median 145 µs, Governor tick median 5.9 µs. None of this measures Windows focus, SendInput, ViGEm, Tk timers or a game.

Still open from this run: the live keyboard-delivery failure in the handoff (focus rejection, zero sampled movement keys) is not reproduced here; it needs the native Windows receiver fixture on the MSI.

## Run 2026-12-09, second pass (cloud Linux, Python 3.13.18): same branch

Curtis said "Continue" after the lint-fix question; the coordinator recommended the reformat option. Added to PR #2 as separate commits because this session may push only to `claude/project-thread-vsk6lh`.

- CI lint (BACKLOG item 0). VERIFIED on Linux: `ruff check .` and `ruff format --check .` pass. Mechanical only: `ruff format` on 56 files left every Python AST unchanged except the module docstring indent in `companion/powder_ranger/cli.py` (not read at runtime); `ruff check --fix` sorted and split imports, removed unused stdlib imports and one `.encode()`; two hand edits in `agent-eval/mgs_autonomous_dock_brain.py` (duplicate `Path` import, lambda default binding with identical behavior). Root 320 and companion 132 tests pass before and after. Hosted CI result pending at the time of writing.
- Launch decision (`scripts/launch_plan.py`). VERIFIED on Linux by 16 SYNTHETIC tests: ignore, launcher handoff, refuse switch, refocus hosted game, attach existing window, wait for the starting process, refuse duplicate, start; also which probes run in which order. `ranger_console.launch_game` keeps the same messages and side effects and adds a `launch_plan` log event. Windows wiring UNVERIFIED (py_compile only). Known limitation kept as before: the duplicate check matches the executable file name only, so two different games both named the same `.exe` block each other.
- Reference campaign and scene recovery (`agent-eval/mgs_campaign.py`, `mgs_scene_retry.py`). VERIFIED on Linux by 20 tests: shipped reference loads and walks start to terminal; SYNTHETIC corruptions are rejected; recovery detectors fail closed on blank and noise frames. Detection of real scenes is UNVERIFIED (no game frames here, by design).
- Totals: root `pytest -q` 356 passed, companion 132 passed, docs and token checks pass.

## Run 2026-12-09, third pass (cloud Linux, Python 3.13.18): same branch

Curtis said "Continue with the next task" after being asked to approve BACKLOG item 3's plan.

- Ask box knowledge (`scripts/companion_knowledge.py`, `game_catalog.py`, `ranger_console.answer`). VERIFIED on Linux by 37 SYNTHETIC tests. A profile's optional `knowledge` path resolves inside `game-packs/` with the same relative-path checks; the file's `stages` are reference text only (input actions and non-`reference_only` policies are refused; 128 KB cap). A question naming a stage gets that stage's objective and check, always followed by "Current stage unconfirmed". Words the composer already handles (route, goal, tip, stop, driving) never select a stage, and with no knowledge every reply is byte-for-byte as before. The example profile names the shipped campaign reference (53 stages load). Tk display in the live console is UNVERIFIED (Windows); answers do not use perception, so the companion still cannot say which stage the player is in.
- Totals: root `pytest -q` 393 passed, companion 132 passed; ruff check/format, docs and token checks pass.
