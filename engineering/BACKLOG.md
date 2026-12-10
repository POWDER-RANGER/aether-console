# Prioritized backlog

Updated 2026-12-09 after the first cloud run. Details and evidence labels are in STATUS.md.

0. CI lint gate. DONE on this branch (reformat option, mechanical, tests unchanged). If the owner prefers excluding `companion/` instead, revert commit 41fdef8's `companion/` changes and add the exclusion.
1. Reproduce and fix input delivery in an offline fixture and measure actual end-to-end response.
   - DONE (SYNTHETIC, Linux): Governor-path fixture for the console's one-step, release-frame fix, benchmark `scripts/bench/step_delivery.py`.
   - NEXT (needs Windows/MSI, owner attended): native receiver window fixture that logs key and pad receipt; run the real `ranger_console.py --developer-input-check` step against it under one run id; record intent, Governor decision, adapter emission, receiver receipt and marker movement; include a wrong-focus case. `scripts/step_fixture.py` gives the expected Governor-side timings to compare with.
2. Measure viewport and inference latency; remove redundant copies, queues and calls.
   - DONE (MSI, live model, SYNTHETIC input): inference bench. As shipped it FAILS (default `qwen2.5vl:3b` not installed). With `qwen2.5vl:7b`: warm 5.8 s without `num_ctx`, 1.6 s with `num_ctx` 8192.
   - NEXT (owner decides): make the supervisor model configurable and send `num_ctx` (and a `keep_alive`) so the model stays on the GPU; pick a model that is installed.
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
   - NEXT: fix the viewport label text that paints over the library panel (seen in PrintWindow; confirm on screen); keep the "Controller output unavailable" reason visible; decide whether the shipped example profiles should name commercial titles (AGENTS.md says no).
   - NEXT (needs Windows, attended): launch messages in the Tk library; run the attach/detach and handoff paths against a synthetic window on the MSI. Consider matching duplicates by full executable path where the OS allows it.
6. Document remaining platform-specific requirements and run reproducible benchmarks.

## Needs Curtis at the MSI (from the 2026-12-09 MSI pass)
- Live controller input test: Curtis at the machine with the DualSense, an approved virtual pad (ViGEmBus present, `vgamepad` in the runtime venv) or the `--story-keys` keyboard adapter, and a fixture receiver window first, then the game. Curtis approves opening the virtual device, watches STOP, takeover (3 s) and hand-back (5 s), and confirms the receiver/game actually moved.
- Game footage: Curtis decides whether any recording is allowed (AGENTS.md: no personal captures committed), starts the game himself, and keeps footage local; only redacted excerpts go into evidence.
- Viewport latency: a hosted fixture window or the game in `NativeView`, plus a capture method he approves.
