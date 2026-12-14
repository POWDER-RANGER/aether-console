# Prioritized backlog

Updated 2026-12-09 after the first cloud run. Details and evidence labels are in STATUS.md.

0. CI lint gate. DONE on this branch (reformat option, mechanical, tests unchanged). If the owner prefers excluding `companion/` instead, revert commit 41fdef8's `companion/` changes and add the exclusion.
1. Reproduce and fix input delivery in an offline fixture and measure actual end-to-end response.
   - DONE (SYNTHETIC, Linux): Governor-path fixture for the console's one-step, release-frame fix, benchmark `scripts/bench/step_delivery.py`.
   - NEXT (needs Windows/MSI, owner attended): native receiver window fixture that logs key and pad receipt; run the real `aether_console.py --developer-input-check` step against it under one run id; record intent, Governor decision, adapter emission, receiver receipt and marker movement; include a wrong-focus case. `scripts/step_fixture.py` gives the expected Governor-side timings to compare with.
2. Measure viewport and inference latency; remove redundant copies, queues and calls.
   - DONE (MSI, live model, SYNTHETIC input): inference bench. As shipped it FAILS (default `qwen2.5vl:3b` not installed). With `qwen2.5vl:7b`: warm 5.8 s without `num_ctx`, 1.6 s with `num_ctx` 8192.
   - DONE 2026-12-13 (SYNTHETIC, fake Ollama server): the supervisor sends `num_ctx` 8192 and `keep_alive` 30m by default, defaults to the installed `qwen2.5vl:7b`, and a missing model raises `ModelNotInstalled` naming the installed ones; the companion refuses to start on it. `bench inference --model --num-ctx --keep-alive` records the request. NEXT (MSI): rerun the bench as shipped to confirm about 1.6 s warm.
   - BLOCKED (needs Curtis attending): embedded viewport latency against a fixture window hosted by `NativeView`, then a game.
3. Connect existing game-state and knowledge pipelines to the companion; add retrieval and scene recovery tests.
   - DONE: tests for the campaign reference validator and walk, and fail-closed tests for the scene-retry detectors.
   - DONE: Ask box answers from the selected profile's read-only knowledge pack (37 SYNTHETIC tests).
   - NEXT: connect a verified scene signal to the composer so it can say which stage is current, instead of "Current stage unconfirmed". Needs owner-approved, redacted sample frames or a live session on the MSI (BLOCKED here). Real-scene detection tests are blocked for the same reason.
4. Improve learning from recorded outcomes, failure classification, retry and coaching in supported local environments.
5. Validate library navigation, attach/detach, handoff and Linux-compatible pure logic tests.
   - DONE: catalog validation and honest unsupported cards with 17 SYNTHETIC tests; Windows-safe executable identity.
   - DONE: launch decision as a pure function (`scripts/launch_plan.py`) with 16 SYNTHETIC tests.
   - DONE (MSI, SYNTHETIC catalog, PrintWindow): problem text renders; Tab skips disabled cards; wheel scrolls.
   - DONE 2026-12-13 (py_compile and 4 SYNTHETIC tests; confirm on screen): the viewport text is cleared while the library is open, and the status bar keeps a short output-unavailable reason.
   - NEXT: decide whether the shipped example profiles should name commercial titles (AGENTS.md says no).
   - NEXT (needs Windows, attended): launch messages in the Tk library; run the attach/detach and handoff paths against a synthetic window on the MSI. Consider matching duplicates by full executable path where the OS allows it.
6. Document remaining platform-specific requirements and run reproducible benchmarks.
7. Gate G0 from the owner's pasted audit (2026-12-13). DONE in the cloud, SYNTHETIC tests only: Æther Console naming,
   per-game input profile with a startup preflight, no window cap, per-monitor DPI, aspect-kept docked view and an
   opt-in DWM mirror. NEXT (MSI): the four manual checks at the end of STATUS.md; then make the mirror the default if
   it works.

## Needs Curtis at the MSI (from the 2026-12-09 MSI pass)
- Live controller input test: Curtis at the machine with the DualSense, an approved virtual pad (ViGEmBus present, `vgamepad` in the runtime venv) or the `--story-keys` keyboard adapter, and a fixture receiver window first, then the game. Curtis approves opening the virtual device, watches STOP, takeover (3 s) and hand-back (5 s), and confirms the receiver/game actually moved.
- Game footage: Curtis decides whether any recording is allowed (AGENTS.md: no personal captures committed), starts the game himself, and keeps footage local; only redacted excerpts go into evidence.
- Viewport latency: a hosted fixture window or the game in `NativeView`, plus a capture method he approves.

## Dock to Heliport (owner priority, 2026-12-10)
Order set by the owner: playable window, one proven input, resume from the last verified Dock landmark, lift to a playable Heliport. Success counts only when the Heliport is visibly playable.

From 2026-12-11 the work runs in owner-approved stages, one at a time: see `RND_PLAN.md`. Automated R&D runs are cancelled.

0. BLOCKED on Curtis (2026-12-10): the game crashes about 2 s after launch since a "USB Mobile Monitor Virtual Display" appeared; disconnect or disable it, then relaunch. Suspected cause, not confirmed.
1. BLOCKED on the MSI: restart the game from its main menu to a normal Dock state (standalone GOG executable, not Galaxy) and confirm the window updates. Back up the existing saves first.
2. BLOCKED on the MSI: one bounded input that visibly moves Snake, logged as sent versus seen (`game_probe.py` already does this).
3. BLOCKED on the MSI: wire `hold_control.py` into `dock_runner.py` (crawl until the camera cut, wall holds while a patrol passes) and call `run_record.write_record` at the end of every run.
4. BLOCKED on the MSI (owner chose 2026-12-10: keep Snake moving): record the lift with Snake moving near it, from a known Dock state (capture queue 2), then the lift present, on-lift, ride and first Heliport frames (queue 3), to build the lift cue detectors `lift_policy.py` needs.
5. Practice baseline (owner approved 2026-12-10): a community Dock save with stealth camouflage for mapping movement safely. Only from a source we can inspect, never running an executable from the pack, after backing up his saves, kept as a separate baseline that never counts as a clean run. Needs the MSI.
5a. BLOCKED on the MSI: replay `agent_core.py` over the recorded attempts with `replay_frames.py`, check its scene, cone and motion reads against the video, then wire it into `dock_runner.py` behind the Governor and run one supervised Dock attempt. Map and verify a skip key for cutscenes and Codec.
6. Perception still missing (owner notes): camera-mode changes (wall press, crawl, under a vehicle), facing after a camera switch, HUD states such as the O2 meter.
7. Learning (owner notes): outcome scores and per-step move penalties DONE in `agent_core.py` (SYNTHETIC). Carry-over DONE since 2026-12-10: `agent_runner.py` saves `failures()` to `agent_failures.json` beside its runs and loads it on the next attempt (found 2026-12-13; this line was stale). The wider learning loop is `learning.py` (RND_PLAN).
8. Supervisor model: send `num_ctx` and `keep_alive` and pick an installed model (MSI bench: 1.6 s warm with `num_ctx` 8192 versus 5.8 s without).
9. Companion role: DONE 2026-12-13 (SYNTHETIC plus the shipped file): the Ask box answers guard, hazard, lift, item, exit and control questions from `dock-reference.json`, each with its evidence label and source, and says it cannot see where the player is. NEXT: once a scene or position fact is usable (perception gate), name the next move for the player's actual place; Tk display on Windows UNVERIFIED.
