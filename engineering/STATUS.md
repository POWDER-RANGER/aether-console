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

## Cloud pass (2026-12-22, Linux, Python 3.13): Cradle adapter

- Cradle can pick the AI player's moves (`scripts/cradle_brain.py`, `cradle_host.py`, `cradle_guard.py`), off until the player turns it on. It answers with one move name; the Governor path is unchanged. Design, settings and the live check: `engineering/CRADLE.md`.
- VERIFIED by SYNTHETIC tests on Linux, with the real Cradle code at d7752fc and stand-ins for its third-party packages and models: none of its input functions reach the keyboard or mouse, and a takeback drops the move and the model call behind it.
- UNVERIFIED: Windows with Cradle's real environment, Grounding DINO, a real model, speed, and play in a game. NEXT: the live check in `engineering/CRADLE.md`.

## Cloud pass (2026-12-22, Linux; Windows through CI): Epic Games Launcher and Rocket League cards

- Epic games now dock in the viewport instead of being handed off, and the Epic Games Launcher has its own card. Design, anti-cheat sources, live steps and evidence labels: `engineering/EPIC.md`.
- Epic's launcher preview of October 2026 is reported to have stopped writing the file the library read; the library now reads both formats.
- While an Epic card or a guarded game is open the console removes its keyboard and mouse hooks. The AI player may play a guarded game only when it was started offline: no anti-cheat running and an offline switch in its command line, checked before and every second during play (`scripts/play_mode.py`).
- UNVERIFIED: real launcher, real game, sound, controller and anti-cheat. Nothing here ran on the MSI.
- Live data: in a proven offline start the console reads RLBot's local server when it is running and shows score, clock, boost, ball speed and a small pitch map; the AI player gets the same facts as text, and recordings keep them (`scripts/live_state.py`, `scripts/live_panel.py`). One shape for every game; a test fits the existing Metal Gear Solid reader to it unchanged. RLBot is optional and not installed.
- The game's own Stats API, when switched on, can only take the AI's permission away: any playlist not known to be offline stops it, private matches included.
- UNVERIFIED: all of it against a running game. Steps 13 to 18 in `engineering/EPIC.md`, including friends playing the bot Nexto on this PC.

## VR Missions practice track (2026-12-22, cloud Linux, Python 3.13.18)

Owner's idea: the game's own VR training program is the bot's practice ground. Everything is in `training/mgs_vr/`; the design, sources and the MSI session are in its README.

- Stage list: 300 stages in 45 groups with goal, ending, weapon, limit, skill, order and source. DOCUMENTED, not checked in the GOG program.
- Practice loop, points file, stage ladder, a small learner, and a drawn stand-in room. VERIFIED by 28 SYNTHETIC tests. On 200 unseen rooms per kind, mean of 5 runs: one patrol 2% before and 79% after (careful rule 50%), two patrols 2% and 47% (careful rule 30%), no guard 6% and 85% (walking straight 89%).
- Practice on easier rooms gave a head start on two patrols (45% against 2% with no attempts there), not a better end result.
- Speed: OpenSpeedy control, a speed-ceiling test, promotion at normal speed only, and a stop when a guarded game runs. NOT TESTED on Windows, with the real tool or with a game.
- On the MSI (2026-12-30): OpenSpeedy 3.5.1 installed, never started. The VR program's file was read without starting it: 32-bit, and the tool hooks every clock call it names. VERIFIED from the PC's own output; hashes in the README.
- NOT IMPLEMENTED: the ground for the VR program itself. It needs the restart steps and a read-only profile for its own file, both from the MSI.

## All open branches merged (2026-12-22, cloud Linux, Python 3.11 and 3.13; Windows through CI)

Nothing here ran on the MSI or with a game. The live tests are in `engineering/MSI_CHECKLIST.md`. No branch was deleted.

Merged whole: PR 6 (Cradle), PR 7 (Epic docking and Rocket League data), PR 8 (VR Missions practice), PR 9 (Rocket League
bot training; its learning step is not written yet and its own tests need its own environment, so CI does not run them).
PR 2 and PR 5 held nothing that `main` lacked.

Joining PR 6 and PR 7 showed two gaps, both closed: Cradle did not get the game's own live data (it now goes with the
notes), and Cradle's Windows test had no Epic part. A new test holds Cradle to the same offline-only rule.

PR 3 (`claude/project-thread-a7o3zp`), brought over:
- `OllamaSupervisor` sends `num_ctx` 8192 and `keep_alive`, uses the installed `qwen2.5vl:7b`, loads it in the background,
  and names the installed models when one is missing.
- The Ask box answers Cargo Dock questions from `dock-reference.json` with each fact's label and source.
- Live perception runs once per new game frame; `bench capture` counts repeats.
- Footage labelling, the input recorder with `game-packs/mgs1/input-profile.json`, trail tests in both wall-slide orders,
  the referee section of `RND_PLAN.md`, the README, and "Æther Console" as the window title.

PR 3, left out:

| Part | Why |
|------|-----|
| Renaming `ranger_console.py` to `aether_console.py` | The launcher finds and starts the console by that file name |
| `console_setup.py`, the preflight line, `SwitchableOutput`, `--pad`/`--ds4`/`--keyboard` output choice | The console is controller-only now: the player's pad drives the game and the AI has its own virtual pad |
| Opening at 92% of the screen, `fit_aspect` | Full screen and `dock_size` replaced them |
| `--mirror` and per-monitor DPI | Docking replaced the mirror. The DPI change moves every window position and can only be judged on the MSI's screens |
| Clearing the viewport text under the library | The label is already hidden while the library is open |
| Video catalogue | Already in `main`, identical |

PR 4 (`claude/project-thread-3q2s13`): brought over, the press-to-effect bench (E-11) and the tick contention note.

`claude/project-thread-vlx31c`: brought over, `tools/Get-AppInventory`, a read-only list of a PC's installed apps. Its 94
and 39 checks pass in PowerShell 7.7 on Linux; not run on Windows.

`companion/mgs1-observation-and-research-20261210`, brought over: combat reading, aiming and item policies, rules for
Ocelot and Psycho Mantis, elapsed-time limits in `radar_policy.py`, `trials.py --replay`, the walkthrough lookup, the lift
reference and the research evidence. One test was changed because the Governor now takes a grant id once and only accepts
frames seen after the grant. Left out:

| Part | Why |
|------|-----|
| Console, catalog, overlay and pad changes, the play-screen test and its evidence | Older than the console in `main`, which reads short Bluetooth reports and docks the game |
| `lift_policy.py`, `scene_watch.py`, `trials.py` (beyond `--replay`), `recorder.py` and the lift test | `main` has newer versions, with Codec and evasion labels |
| `route_only_trial.py` | Plays through the keyboard; the AI is controller-only |
| Stock-window observer and its copies of the scene code, `Start-AetherStable.ps1`, `stable-launch-probe.py`, their docs and test | The library starts, checks and docks the hash-pinned game |
| `Launch-Aether.cmd`, `Launch-Companion.ps1` | The launcher installed on the MSI is a separate, possibly newer copy; bring that one in from the MSI |

PR 1 (Dependabot) left out: it edits `companion/history/original_mgsv_prototype`, which is kept byte for byte with recorded
hashes and is never installed or run.

Not included: work that exists only on the MSI (the `codex/console-platform` worktree and the VR training build there).

## The AI's pad in a game that takes one controller (2026-12-22, cloud Linux, Python 3.13; Windows through CI)

- The first live Cradle run reached Windows but not the game. Likely causes, in order: "confirm" pressed the first person view button, and the game listens only to the first controller it finds when it starts. Details and sources: `engineering/CRADLE.md`.
- One fix from two branches: the controller switch in `game-packs/mgs1/pad-turn` (PR 14) hands the game's one slot to the AI on its turn, and the profile's `ai_pad` section picks the buttons. The earlier "AI pad first" button is gone: it would have made the game follow the AI's pad for the whole session. VERIFIED by SYNTHETIC tests only, the DLL under Wine and on Windows.
- The published wrapper list gives a DualSense its own labels (circle confirms, cross cancels) and an Xbox pad another order. The DLL numbers the AI's buttons in the Xbox order, so the AI's confirm is WEST. A test holds the profile, the table and the DLL together.
- A takeback no longer waits for the model on a socket that shutdown does not wake, and the object finder reports its real error. VERIFIED by SYNTHETIC tests only.
- Review of 2026-12-30, after the merge into `main`. One defect in the switch: the DLL let go of its handle to the shared block, so a console that was closed and opened again while the game stayed open wrote to a new block that the game never read. It now keeps the handle. Three weak spots in `check`: a scaled Windows screen gave the wrong part of the window as its picture, a game run as administrator ended the check, and a DualSense that dropped out counted as a press. VERIFIED by SYNTHETIC tests that fail without each fix under Wine or Linux, except the screen scaling, which only the Windows job covers.
- NEXT: `scripts/pad_turn_kit.py check` on the MSI with the DualSense on. Only that can show whether the game loads the switch, which button confirms, and whether the DualSense still drives it.

## Retro arcade, first version (2026-12-22, cloud Linux, Python 3.13): branch codex/retro-game-genie-ngu407

Owner ask: Æther as a Game Genie style platform for free offline retro games. Guide: `docs/RETRO-ARCADE.md`. Nothing here was run on Windows by hand, on the MSI, with a real controller or with a sound card.

- Shelf, downloads, window, cheats, twists, rewind, saves and results: PARTIALLY VERIFIED. SYNTHETIC tests in `tests/retro/` assemble their own cartridge; one test finds the real window on Windows the way the console does. The real window was also driven under Xvfb with key and mouse events.
- The 12 shipped cheats: each was compared with and without in the real game on Linux and did what its label says (for example a second jump in the air, 45 to 86 px; damage taken three times, no heart lost; dashes in 30 s, 3 to 73).
- AI player on Libbet: 31 of 32 games finished and 158 of 160 floors passed, all clean, through the Governor (`scripts/bench/retro_ai.py --games 32`). It reads game memory, not the screen. An earlier 12-game run finished all 12; the larger run found a floor whose door sits behind a dead end. The brain now uses the game's other way out where one exists, and gives the pad back with the reason where none does.
- Console wiring (library shelf, Get it free, docking, AI gesture, STOP): UNVERIFIED beyond hosted Windows tests. Needs a live check on the MSI.
- New optional dependency, for the owner to accept or refuse: `pyboy` (LGPL-3.0) with `PySDL2` and `pysdl2-dll`. The console runs without it.
- NOT IMPLEMENTED: AI players for Tobu Tobu Girl and Carazu; consoles other than Game Boy.

### Tag team (2026-12-30, cloud Linux, Python 3.13)

- The player and the AI player swap the pad in Libbet every 20 to 30 seconds (`scripts/retro_tag.py`). Each AI turn is its own Governor grant; any playing button grabs the pad back.
- PARTIALLY VERIFIED: 16 SYNTHETIC tests; 16 of 16 real Libbet games and 80 of 80 floors with a stand-in player who presses random directions; the real window under Xvfb with key events, a swap to the AI and a grab back.
- UNVERIFIED: playing with a person, the DualSense rumble and the beeps on a real device.

## Outside tools and practice levels (2026-12-22, Linux, Python 3.13)

- AI player: each move now ends with a neutral frame, and the next picture waits until the move has played out. Before, the Governor held every move about 0.54 s past its length and every next picture was taken mid-move. VERIFIED on Linux by tests that fail without the change; NOT TESTED on the MSI or in a game.
- Practice levels: `scripts/practice_level.py` runs the real AI player, Governor and motor model in a ViZDoom maze (optional install, off by default). With a stand-in brain that takes 1 s to answer, passes went from 1 of 40 to 35 of 40 on the same starts. This says nothing about Metal Gear.
- Gemma in those mazes (2026-12-30, MSI, 2c499b2): 1 of 10 passed, against 10 of 10 for the stand-in at the same 1 s and 0 of 10 for random moves. The model's choices are what fails now, not speed. VERIFIED on the MSI, except the random row (Linux).
- At a wall the AI player no longer offers the long form of the move that just failed. VERIFIED by a test that fails without it; NOT TESTED with Gemma.
- Ranked outside tools and fixes still open: `engineering/OUTSIDE-TOOLS.md`.

## Pull requests 11 to 14 merged (2026-12-30)

- Order: the MGS1 pad switch (13, with 14 and the rest of 6 on the same branch), then the retro arcade (12), then move timing and practice levels (11). Each went in only after its checks passed on Windows and Linux on top of the main of that moment.
- VERIFIED by CI and SYNTHETIC tests only. None of the three has been tried in a game on the MSI. The pad switch still needs `scripts/pad_turn_kit.py check` there.
- Move timing and the pad switch now meet in `scripts/ai_player.py`: a move ends with a neutral frame, and on the AI's turn that frame is what the switch hands to the game. Watch for this in the first live run, because walks in Metal Gear may now be too short.

## Rocket League bot training: the learning step (2026-12-30, cloud Linux, 4 virtual cores, no graphics card)

- `training/rocket_league` now trains: `start`, `resume` and `stop`, with PPO in `rltrain/learner.py`. The bot also sees the ball and goal from its own seat (`rltrain/obs.py`), so bots saved before this do not load.
- VERIFIED in simulation, one run, one seed: after 1,050,336 decisions (5 min 37 s), 100% of 200 set starts had a touch, against 5% untrained. It reaches the ball; it does not play a match yet.
- VERIFIED: 63 tests on Python 3.12, run by hand. CI does not run them, because they need the folder's own environment.
- NOT TESTED: Windows, `setup.ps1`, a graphics card, the exported bot in the game.
