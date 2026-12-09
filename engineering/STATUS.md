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
