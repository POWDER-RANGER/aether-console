# Prioritized backlog

Updated 2026-12-09 after the first cloud run. Details and evidence labels are in STATUS.md.

0. CI lint gate. DONE on this branch (reformat option, mechanical, tests unchanged). If the owner prefers excluding `companion/` instead, revert commit 41fdef8's `companion/` changes and add the exclusion.
1. Reproduce and fix input delivery in an offline fixture and measure actual end-to-end response.
   - DONE (SYNTHETIC, Linux): Governor-path fixture for the console's one-step, release-frame fix, benchmark `scripts/bench/step_delivery.py`.
   - NEXT (needs Windows/MSI, owner attended): native receiver window fixture that logs key and pad receipt; run the real `ranger_console.py --developer-input-check` step against it under one run id; record intent, Governor decision, adapter emission, receiver receipt and marker movement; include a wrong-focus case. `scripts/step_fixture.py` gives the expected Governor-side timings to compare with.
2. Measure viewport and inference latency; remove redundant copies, queues and calls. BLOCKED in the cloud (needs Windows, native window hosting and capture hardware).
3. Connect existing game-state and knowledge pipelines to the companion; add retrieval and scene recovery tests.
   - DONE: tests for the campaign reference validator and walk, and fail-closed tests for the scene-retry detectors.
   - DONE: Ask box answers from the selected profile's read-only knowledge pack (37 SYNTHETIC tests).
   - NEXT: connect a verified scene signal to the composer so it can say which stage is current, instead of "Current stage unconfirmed". Needs owner-approved, redacted sample frames or a live session on the MSI (BLOCKED here). Real-scene detection tests are blocked for the same reason.
4. Improve learning from recorded outcomes, failure classification, retry and coaching in supported local environments.
5. Validate library navigation, attach/detach, handoff and Linux-compatible pure logic tests.
   - DONE: catalog validation and honest unsupported cards with 17 SYNTHETIC tests; Windows-safe executable identity.
   - DONE: launch decision as a pure function (`scripts/launch_plan.py`) with 16 SYNTHETIC tests.
   - NEXT (needs Windows): check the problem text and launch messages render in the Tk library; run the attach/detach and handoff paths against a synthetic window on the MSI. Consider matching duplicates by full executable path where the OS allows it.
6. Document remaining platform-specific requirements and run reproducible benchmarks.
