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

## Run 2026-12-09, MSI pass (Windows 11, Python 3.11.16, RTX 4060 8 GiB, Ollama 0.40.16): same branch

Unattended; Curtis was not at the machine. Measurements only, no code changes. No virtual controller device was opened: the scratch venv had no `vgamepad`, so `VGamepadAdapter` failed at construction (`output_error: No module named 'vgamepad'` in the run log). No game was launched. `LOCALAPPDATA` was redirected to a scratch folder so the live `AetherGameCompanion` runs folder was not touched. Bench and driver scripts were kept outside the repo.

- Windows test suite. VERIFIED on Windows, Python 3.11 (pinned `requirements-dev.lock`): `build_tokens.py --check` pass, `check_docs.py` pass, root `pytest -q` **393 passed** (20.3 s), `companion/` **132 passed**, `ruff check .` and `ruff format --check .` pass. Python 3.13 (the other CI version) is not installed on the MSI, so it was not run.
- Model latency. `python -m aether.cli_ext bench inference --backend ollama --calls 5` as shipped: **FAILED**, HTTP 404, because `OllamaSupervisor`'s default `qwen2.5vl:3b` is not installed on the MSI (only `qwen2.5vl:7b`). The same `run_inference` code with only the model overridden to `qwen2.5vl:7b`, synthetic 256x256 input, 10 warm calls: VERIFIED (live model, SYNTHETIC input):

  | Request | cold ms | warm median ms | warm p95 ms | loaded size / in VRAM | context |
  |---|---|---|---|---|---|
  | as the supervisor sends it (no `num_ctx`) | 28,740 | 5,836 | 5,946 | 13.4 GB / 5.5 GB | 128,000 |
  | same, `options.num_ctx` 8192 added | 10,620 | 1,643 | 1,651 | 6.2 GB / 5.5 GB | 8,192 |

  The supervisor sends no `num_ctx` (and no `keep_alive`), so Ollama 0.40.16 loads the model's full native context, and most of the model then runs from system RAM. Setting the context cut warm latency 3.6x on this machine. GPU peak 6.6-6.7 GB in both runs. Not a game frame, not a perception result.
- Game Library screens. PARTIALLY VERIFIED on Windows: the real `Console` class was opened by a scratch driver (same code; library opened via `toggle_library`, the Game Library button's command), its window rendered with `PrintWindow`, and Tab/wheel driven by Tk events. Nothing was clicked by a person, and no Play button was pressed.
  - The library opens at startup ("Game Library. Demo paused.", log event `workbench_halt` reason `Game Library`). Reopen 24-102 ms, close 11-53 ms.
  - SYNTHETIC catalog (1 installed, 1 missing, duplicate id, bad id, unsupported `steam`, path outside its folder, non-object entry, uninstalled store title, 10 fillers): every problem shows its reason text on Windows ("Profile problem: duplicate id 'fixture_a'; ...", "launch type 'steam' is not supported ...", "'executable' must be a relative path inside its folder", non-object as "Unnamed profile 7" on a "Needs attention" shelf). This closes the "Tk library rendering of the reason text is UNVERIFIED" item from the first run. Only the installed card's button is enabled; Tab goes Back to Game, Take Control, Hand Back, Ask for Tip, STOP, composer, Play, and skips the 17 disabled cards. Four wheel ticks on the canvas scrolled it (yview 0.000 to 0.123).
  - Shipped catalog on this MSI: both example profiles show as installed and actionable ("Play" for the local title, because its executable exists under the user folder; "Open in launcher" for the store title). Neither was pressed. Note: these two profiles name commercial titles, which AGENTS.md says fixtures and docs should not do.
  - Defect seen (PARTIALLY VERIFIED, PrintWindow only): the viewport label's text "Pick an installed game from Game Library" is painted over the library panel at a fixed spot and stays there while the list scrolls under it. Needs a look on the real screen.
  - The startup line "Controller output unavailable: ..." is overwritten by "Game Library. Demo paused." right away, so the player sees only "Output disconnected" in the status bar, not why.
- Viewport latency. BLOCKED: measuring embedded display latency needs a real or fixture game window hosted with `NativeView` and someone to watch it. Not attempted unattended.
- Live controller input and game footage. Not attempted (need someone at the machine; see BACKLOG item 1).


## MSI live pass 2 (2026-12-09): dock input, trial harness, radar odometry

Real results only. Recordings are personal captures in `%USERPROFILE%\Videos\Aether-runs` (not committed).

- **Input delivery fixture: VERIFIED on the MSI (synthetic receiver windows)** (`agent-eval/live/input_fixture.py`, MGS PC key map, `LatchedOutput`).
  - Delivery n=20: press median 0.92 ms (max 1.21); release median 0.83 ms (max 1.72).
  - STOP→release n=10: median 0.87 ms (max 1.49).
  - No replay after STOP: 0 key-downs reached the target; 3 stale frames refused.
  - Focus loss n=10: detected in median 61 ms; no key-down reached the decoy. The target never received the key-up (10/10), because Windows delivers it to the new foreground window. Fix: `LatchedOutput.arm()` now sends a key-up for every mapped key when the target is back in front, which cleared the stuck key in median 2.7 ms (max 5.7).
- **In-game delivery and neutral release: VERIFIED on the MSI** (`agent-eval/live/game_probe.py`). From GAME OVER/CONTINUE, Return respawned the game at the dock, then 0.35 s pulses were sent:
  - Every direction moved Snake, including Right = Backslash (220), and so did crouch (Shift).
  - Key-down → first on-screen change: 126–306 ms.
  - Key-up → last on-screen change: 150–450 ms (Snake's movement stops); after that the screen stays still.
  - After a focus loss and refocus the game showed no held key (motion 0.0 before and after the release sweep).
- **Trial harness** (`agent-eval/live/trials.py`, `scene_watch.py`, `recorder.py`): one ffmpeg window recording and one timestamped JSONL per attempt. A screen-only observer logs the scene, alert, Game Over, foreground and scene-break events. A clear is only a *candidate* until the recording shows the next scene.
- **Existing brain: 2 uncounted warm-up runs only; the 10 baseline attempts did NOT run yet.**
  - Warm-up 1 stopped at 30.8 s with `escape_or_focus_loss`, waypoint 5 (crawled the pipe); cause not yet found, and foreground logging has since been added.
  - Warm-up 2 hit its time budget after 109 decisions (94 radar waits, 15 inputs) and ended in play, not on Game Over.
  - NitroGen load took ~33 s while Snake stood at the spawn.
  - Neither run reached a new scene.
- **Reset is the blocker for repeatable attempts:** there are no saves (the Load game list is empty), and a stall without Game Over leaves the game in play. Options: radar-guided "get caught" reset, or Quit to main menu → New Game on Normal. Both are still to be built.
- **Radar odometry** (`agent-eval/live/radar_map.py`): the radar is centred on the player. Registering its wall lines against a stitched map gives a map position. Offline on a recorded run: 1017 frames, 16.7 ms per frame, 28 frames unmatched. Not yet used live; the dock map out to the elevator has not been explored (`explore.py` is written but not run).
- **Revised brain, its 10 attempts, the in-console acceptance run and the Game Pack import: NOT IMPLEMENTED in this pass.**

## MSI handoff continuation (2026-12-09, local working tree from 9ebd32d)

- Recovered Claude's committed branch and existing private recordings; no reset, merge or push.
- Implemented pure radar waypoint proposal policy (`agent-eval/live/radar_policy.py`), with confidence, alert, wait and stall bounds. No controller output path added. Calibrated waypoints, Governor integration, and the live revised runner remain NOT IMPLEMENTED.
- Hardened radar map initialization, relocation confidence, bounds and accumulator saturation; fixed scene-candidate continuity and trial preflight; fixed duplicate screenshot acquisition in exploration. Mechanical formatting of the input fixture only.
- VERIFIED on MSI Windows Python 3.11: 402 root tests (9 new SYNTHETIC tests), 132 companion tests, ruff lint/format, token and documentation checks. Python 3.13 interpreter present but pytest missing; Linux regression not rerun here.
- VERIFIED recorded replay only: 1017 source frames, 989 matched, 28 unmatched, 18.9 ms/frame; original Claude benchmark was 16.7 ms/frame. No claim of localization ground-truth accuracy or live improvement.
- VERIFIED passive live probe: exact approved game window in interactive Windows session 2; three observations classified play; not foreground. Used a temporary non-elevated interactive task, removed after the probe. No controls were sent. Local probe evidence retained outside source tree in AetherGameCompanion/handoff-probe-20261209-155207.
- BLOCKED: deterministic reset from ordinary play, reviewed full route/map and revised live runner. No counted dock attempts, no Heliport clear, no new recording. Preserve all earlier evidence.

### Revised dock brain, attempt 1 (2026-12-09, MSI, live)
- `agent-eval/live/dock_runner.py`: no model load (the stock brain spends ~33 s loading NitroGen), bounded cone waits, a 15 s no-visible-change stall stop, and Continue handled itself. Run through `trials.py` with a recording.
- Attempt 1: Continue → verified dock spawn at 8 s → pipe crawl → waypoint 9 at 31 s. Then it stopped on the 15 s stall rule. Steps 6–8 showed 0.0 motion because the fixed 4.75 s crawl timing ended while Snake was still in the pipe (the game's credits were still on screen). Not a clear, no Heliport.
- Change for attempt 2 (written, not yet run): hold Up in the pipe until a camera cut is seen instead of a fixed time.
- After attempt 1 the game window stopped changing: even a full-desktop capture showed the same frame, no input moved it, and the pause menu would not open, although the process reported Responding. So attempt 2 could not run from this state. The game needs a restart from its main menu (not mapped), and the Game Over reset is only reachable by being caught.
- Not done: existing-brain 10 attempts, revised 10 attempts, Heliport, in-console run.

## Cloud pass 4 (2026-12-10, Linux, Python 3.13.18): Dock to Heliport groundwork

Curtis asked for the bot to clear Cargo Dock to the first playable Heliport frame, with his research uploads and his 2026-12-09 voice-call notes as input. This session runs in the cloud and cannot drive the MSI, so nothing below touched the game.

- Dock reference (`game-packs/mgs1/dock-reference.json`, `agent-eval/mgs_dock_reference.py`). VERIFIED (load and validation) by SYNTHETIC tests. Every claim is labeled; the research is mostly narration-only (HEARD) or manual-derived (DOCUMENTED). Two open conflicts are recorded instead of resolved: the transcript and the autosplitter say the Dock lift arrives on a timer (about 120 s, start event unknown), while the owner expects a call-panel interaction; and whether the lift leaves without Snake is unknown.
- Long holds (`agent-eval/live/hold_control.py`). VERIFIED by SYNTHETIC tests: up to 30 s, safety checks every 50 ms by default, release within one check of an abort. Not yet wired into `dock_runner.py` and not run live.
- Lift policy (`agent-eval/live/lift_policy.py`). VERIFIED by SYNTHETIC cue sequences: success only after the ride plus consecutive new-radar play frames. NOT runnable live: the lift present/absent, guard-in-lift, at-lift and on-lift cues have no detectors yet (capture queue items 2 and 3).
- Run records (`agent-eval/live/run_record.py`). VERIFIED by SYNTHETIC tests: model list per run saved outside the repo, outcome tally per model mix. Not yet called by a runner.
- Totals: root `pytest -q` 432 passed, companion 132 passed; ruff and docs checks pass.
- Live game: nothing new proven this pass. Last live state (MSI notes above): the game window stopped updating after revised attempt 1 and needs a restart from its main menu.

## MSI session, 2026-12-10 morning (summarized from that session's own report; not re-run here)

- Runner: removed the three places Snake stood still (the up-to-8 s cone wait, now only logged; the 0.8 s pause after the crawl; the pause after every step). Pushed as be1a9e3. SYNTHETIC tests pass; NOT run in the live game.
- Fast reset: written outside the repo, NOT run live.
- BLOCKED: the game now crashes about 2 s after launch. Its startup log says no hardware rendering devices were found, then it falls back to software mode and exits. A new third display, "USB Mobile Monitor Virtual Display" (1024x768, likely from the phone remote setup), is attached; the session suspects the game picks it first. Not confirmed, and not touched, because it is Curtis's setup.
- Owner rule recorded by that session: no cutscenes, no Codec, no standing still.
- Open question for Curtis: drop the no-input lift recording, or record the lift while Snake keeps moving nearby.

## Cloud pass 5 (2026-12-10, Linux, Python 3.13.18): perceive, decide, act, verify

Owner ask: get the bot past responding to button presses. MSI not connected, so nothing here ran in the game.

- Decision core (`agent-eval/live/agent_core.py`, pure, no output, no clock). Each frame becomes a state: scene label (`scene_watch.classify`), motion since the last frame, camera cut, and which directions a radar vision cone covers next to Snake. The agent picks one bounded action from that state, then checks the next frame for the effect it expected. Route steps are goals with exit cues, not timed holds: the crawl ends on a camera cut, walking steps end on visible movement, taps advance without a visible check.
  - Decides on its own: sidestep away from a cone covering the next lane instead of waiting; detour when two moves in a row show no motion, then retry the goal; break line of sight on an alert, away from the cone; tap START on Game Over and restart the route on the Dock spawn; stop (never wait) when every lane is watched, the detour budget runs out or the scene is unknown.
  - Owner rules: no standing still (no wait decision exists), no cutscenes or Codec (skip tap when a skip key is mapped; the PC skip key is NOT VERIFIED, so it logs that it could not skip).
  - Learning without training: every checked outcome is scored (alert -5, Game Over -10, blocked -1, progress +1); a move that drew an alert or hit a wall at a route step is tried last there next time. `failures()` and `remember()` carry that between runs.
  - VERIFIED by SYNTHETIC tests (23): cone detection and motion use the real code on drawn frames; scene labels come from a stub because real labels need real frames. NOT VERIFIED live.
- Replay tool (`agent-eval/live/replay_frames.py`): runs the core over a folder of frames or a recording (.mp4 through ffmpeg), sends no input, writes one JSON line per frame outside the repo. Recorded game frames are personal and stay on the MSI, so this pass could not test against them; the MSI session can run it on `Videos/Aether-runs`.
- Not wired into `dock_runner.py` yet: the runner still owns output through the Governor path; wiring the core in is the next live step.
- Lift test: owner default taken (2026-12-10): record the lift with Snake moving nearby.
- Totals: 482 root tests pass, ruff check and format pass, docs and tokens checks pass.


## MSI session, 2026-12-11 morning (summarized from that session's transcript and commits; not re-run here)

- Live: three trail-navigator attempts on the Dock (Windows, stock PC copy), none reached the Heliport. A restart left Snake crouched and the navigator's crouch taps stood him up into a low pipe. Fix in fefbd26: stance read from game memory (VERIFIED live: 0 standing, 1 crouched), each attempt recorded outside the repo, game brought forward before input. Oxygen read VERIFIED.
- Cloud fix 0fffa4f: the trail wall test depended on the hash seed (failed on seeds 2 and 5 and in CI). Simulator now steps both axes at once and slides along walls in a fixed order. Open risk, not changed: in the other order the navigator loops between sliding clear and cutting back into the same wall until its stuck limit.
- Offline R&D run (19 pieces, outside the repo under the MSI evidence folder): 12 finished, 7 stopped at the 5-hour usage limit (resets 11:50 AM Central).
  - Finished, all UNVERIFIED in-game: combat research (109 facts), guard vision/hearing/alert research (facts only; its summary file was not written), progression research (99 facts: card doors, boss tactics, codec frequencies, route), and the core skills build (138 SYNTHETIC tests reported by that session; not re-run here and not in the repo yet).
  - Stopped: combat skills build, stealth and world skills build, world-state reader, knowledge pack, brain harness, and both save-tools reviews (rules and correctness).
- Not run: the owner's 7:19 AM request (item locations by coordinates, efficient route, combat patterns, camera and trap bypasses, cutscene, codec and progression triggers; footage first, then public recordings and walkthroughs for gaps).
- Next: rerun the 7 stopped pieces from the workflow cache, then the 7:19 AM mapping request.

## Cloud pass 2026-12-13 (Linux, Python 3.13.18): branch claude/project-thread-a7o3zp, stacked on PR #2

Curtis asked for improvements to the console from recent conversations; the coordinator scoped this pass to software
items that need neither the MSI nor footage. Nothing here touched a game, a controller or the MSI. Baseline on PR #2's
head (c36f65c): 1205 passed, 1 skipped; ruff clean.

- Supervisor speed (BACKLOG 2 and 8). VERIFIED on Linux against a local fake Ollama server that records each request
  (`tests/prrex/test_ollama_supervisor.py`, SYNTHETIC): `OllamaSupervisor` now sends `options.num_ctx` 8192
  and `keep_alive` "30m", takes extra `options` from settings, and defaults to `qwen2.5vl:7b`, the model installed and
  measured on the MSI. A model that is not installed raises `ModelNotInstalled` naming the installed models (it was a
  bare HTTP 404). `companion` checks the model before the run and refuses to start on a missing one; an unreachable
  Ollama only warns. `bench inference` takes `--model`, `--num-ctx` and `--keep-alive` and records the request in its
  evidence. ENV-02 settings use the measured values. The companion also loads the model in the background at start, with the same options (`OllamaSupervisor.warm`), so the first assessment does not pay the cold start (10.6 s with `num_ctx` on the MSI); 13 tests in all. Expected effect from the 2026-12-09 MSI bench: warm 5.8 s to
  1.6 s per call. NOT re-measured on the MSI with this code.
- Ask box Dock answers (BACKLOG Dock 9). VERIFIED on Linux by 32 SYNTHETIC tests plus one load of the shipped file
  (`tests/workbench/test_area_reference.py`). Profiles may name `references` (pack-relative, at most 8, same path
  rules as `knowledge`); `companion_knowledge.load_reference` reads `aether.<area>.reference.v1` files with policy
  `reference_only` and answers questions about source conflicts, guards, hazards, items, entry and exit cues and
  control cards. Every answer carries its label and source, for example "(HEARD; PC speedrun tutorial; 02:46-03:28)",
  and ends "Reference only; I can't see where you are yet." With no reference loaded, every reply is as before. The
  shipped MGS profile names `mgs1/dock-reference.json` (16 facts). Console wiring is py_compile only (Windows Tk).
- Console status (BACKLOG 5). The status bar keeps a short reason when the virtual controller cannot open
  (`supervised_step.output_unavailable`, 4 SYNTHETIC tests), and the viewport text is cleared while the library is
  open. Both seen only through PrintWindow on 2026-12-09; the fix is py_compile only and needs a look on screen.
- Footage labelling tools (perception, RND_PLAN "Labelled set"). VERIFIED on Linux by 32 SYNTHETIC tests
  (`tests/agent_eval/test_labelling.py`): `footage.py template`, `sheets`, `accept` and `check`
  (`agent-eval/live/labelling.py`). Label values for stance, facing and position are now fixed lists, and
  `perception._normalise` refuses anything else. Recognizer output is never used to pre-fill labels. Ready for the
  first footage; nothing labelled yet.
- Navigator wall loop (open risk from the 2026-12-11 MSI notes). NOT reproduced: with the simulator's slide order
  reversed, the current navigator clears four wall shapes in about 100 moves, as with the original order. 8 SYNTHETIC
  tests now run both orders (`tests/agent_eval/test_trail.py`), so a regression shows. Live game behaviour unchanged
  and unverified.
- BACKLOG Dock 7 was stale: failure carry-over between runs already exists in `agent_runner.py` (2026-12-10).
- Totals: root `pytest -q` 1294 passed, 1 skipped; ruff check and format, docs and token checks pass. Windows and
  Python 3.11 not run in this pass; hosted CI covers both.
- Held, unchanged: footage fetch and labelling (this session cannot reach YouTube), every MSI live step, and the 10
  runner changes (paused 2026-12-12 until perception shows which gates can run).

## Cloud pass 2026-12-13, second part: console hardening (Gate G0 of the owner's pasted audit)

The owner pasted an external audit of this repository. Each claim was checked against the code before changing it.
Nothing here ran on Windows, the MSI or a game; the Win32 and Tk parts are py_compile only.

- Naming. VERIFIED by tests: the workbench is the Æther Console. `scripts/ranger_console.py` is now
  `scripts/aether_console.py`; the old name stays as a 10-line launcher that runs the new file, so the MSI shortcut
  keeps working. Window title "Æther Console", header "ÆTHER CONSOLE". README names this repository and says the
  Ranger Console is the separate VM application. `pyproject.toml` package `aether-console`; the workstation check's
  default remote is this repository. "Powder Ranger Bot" stays: it is the companion's name, not the Ranger Console.
  Historical records (charter, decisions, ecosystem map, old evidence) keep the names they had.
- Startup input. Audit confirmed: `--story-keys` sent a one-key map, DPAD_RIGHT to the Right arrow, and on the PC
  port Right is Backslash (the Right arrow did not move Snake, 2026-12-10), so that check could never move Snake.
  Now each game names an input profile (`game-packs/mgs1/input-profile.json`, `aether.control.input_profile`): 11
  bindings with evidence labels, 10 of them tested on the MSI; Backslash added to the key table. The console picks
  the output when a game attaches (`console_setup.output_plan`): the profile's adapter (keyboard for this game,
  since a virtual pad has not been shown to reach it), or `--pad`, `--ds4`, `--keyboard`/`--story-keys`. A
  keyboard is never given a guessed map: without a profile it sends nothing and says why. The virtual pad is still
  made at console start, before any game launches. Switching output goes through `SwitchableOutput`, which writes
  neutral and closes the old adapter first. A preflight line on attach names the pad, the output and its reason,
  the controls not sent, and whether the game has focus; the same goes to the run log (`output_preflight`). 34
  SYNTHETIC tests (`tests/control/test_input_profile.py`, `tests/workbench/test_console_setup.py`).
- Focus gate. Not changed. The audit suggested counting the console's own window as focus; then keys would go to
  whatever has focus inside the console, such as the Ask box. The embedded game's focus already counts:
  `NativeView.has_focus` accepts focus on the game window or its children while the console is in front.
- Viewport. The 950x775 cap is gone: the console opens at 92% of the monitor's work area
  (`console_setup.console_geometry`). The process asks for per-monitor DPI awareness (v2), falling back to the old
  system-wide call. Docked mode now scales to the game's own aspect ratio instead of a fixed 4:3
  (`console_setup.fit_aspect`). New opt-in `--mirror` mode (`native_view.MirrorView`): a DWM thumbnail scales the
  game into the play view while the real game window keeps its own size, so captures and perception are unchanged;
  the game window sits behind the play view and the console stays on top while the mirror is on, so the game can hold
  keyboard focus. Geometry VERIFIED by SYNTHETIC tests; the DWM and DPI calls are UNVERIFIED (Windows only).
- Sustained neutral stop (aether-platform #14, commit 0852dea). A halted Governor here writes a neutral frame on
  every tick and `close()` writes neutral before closing the adapter, which is that behaviour. Whether this snapshot
  contains that exact commit could not be checked: aether-platform is outside this session's repository access.
- Totals: root `pytest -q` 1328 passed, 1 skipped; ruff, docs and token checks pass.

Manual checks for the next MSI session (in this order):
1. `python scripts\ranger_console.py` and `python scripts\aether_console.py` both open "Æther Console", larger than
   before, sharp on each monitor.
2. Launch the game from the library: the status line shows "Preflight • Pad: ... • Output: keyboard, 11 keys ...".
   With the game focused, "Demo: one step right" (`--developer-input-check`) moves Snake right.
3. `--dock`: the game fills the play view at 4:3 with no stretching. `--mirror`: the scaled picture fills the play
   view, the real window stays 800x600, keyboard input still reaches the game, and the console stays visible.
4. `--pad`: preflight says the pad was made after the game started; check whether the game reads it.
5. Repeated frames: see `engineering/MSI_CHECKLIST.md`, check 5 (`bench capture` now reports new pictures against
   repeats). The full five-step list with commands, pass criteria and what to send back is in that file.

## Cloud pass 2026-12-13, third part: repeated frames

The owner noted that the game draws about 30 frames per second, so a 120 Hz capture returns each picture four
times. Checked in the code: `FrameBuffer` gave every capture a new sequence number, so `ReflexLoop` ran perception
(and the reflex model) on repeats whenever it was free, and `dock_plan.FrameFeed` classified every grab.
`agent_core` already treated an identical frame as "no news" rather than "no movement".

- `FrameBuffer(dedupe=True)`, used by the companion's live capture: a capture identical to the newest frame gets no new
  sequence number, so perception and the reflex run once per new game frame; the frame keeps the time its picture
  first appeared and counts the repeats dropped before it. A still screen is passed on again every 0.25 s
  (`repeat=True`), so nothing waiting on frames starves on a menu or a pause, and a stall detector still sees no
  change while moving. The Governor's 120 Hz output tick is separate and unchanged. Off by default, so the simulator,
  the benches and existing tests behave as before.
- `dock_plan.FrameFeed` (live Dock runners) skips a repeated grab the same way: no new seq, no classification, no
  motion sample; a still screen still passes every 0.25 s.
- The check compares every pixel against a private copy of the last frame (a capture library may reuse its buffer):
  0.3 ms per 800x600 capture on the cloud host, against 2.0 ms for hashing the pixels.
- VERIFIED by 9 SYNTHETIC tests (`tests/perception/test_frame_repeats.py`): a simulated 30 fps game captured at
  120 Hz gives 30 new frames per second, not 120, and the reflex loop runs perception 5 times for 5 game frames, not 20.
- NOT measured on the MSI: the real game's frame rate and repeat share, and the effect on perception time. Manual
  check: run the companion on the Dock for a minute and read the `frames` counts (new versus dropped_repeats) in the
  `capture.heartbeat` events; expect about three repeats per new frame at 120 Hz.

## Cloud pass 2026-12-13, fourth part: MSI checklist

The MSI sessions stopped on the morning of 2026-12-13, so the five manual checks are written up for the owner to run
by hand: `engineering/MSI_CHECKLIST.md` (command, pass criterion and what to send back for each).

- `bench capture` (E-07) now counts new pictures against exact repeats (`RepeatCounter`, record key `pictures`:
  `new_frames`, `repeat_frames`, `none_frames`, `new_per_second`, `repeats_per_new`, `repeat_share`), so check 5 is one
  command that reads the game's real frame rate. VERIFIED by 5 SYNTHETIC tests
  (`tests/perception/test_capture_repeat_count.py`); the DXcam path is UNVERIFIED (Windows only).


## Cloud pass 2026-12-14: input recorder

`scripts/record_inputs.py` with `src/aether/recording/pad_recorder.py`: records the owner's pad (SDL through
pygame-ce, so a DualSense works with or without Steam Input/DS4Windows; then XInput; then the profile's keyboard
keys) at 120 Hz, in the bot's action names, with the keys each action sends through the game's input profile and the
actions the profile does not send. Optional screen capture saves each new game picture with its time; `sync` pairs
every frame with the input held then (dataset.jsonl); an OBS video can be placed on the same clock. `--overlay`
lights the controller overlay with the owner's presses. VERIFIED by 15 SYNTHETIC tests (mapping, sync, OBS timing,
the sync command). Windows parts (SDL pad, XInput, capture, overlay) UNVERIFIED: MSI checklist check 6.
