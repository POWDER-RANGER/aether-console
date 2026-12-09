# Prioritized backlog

Updated 2026-12-09 after the first cloud run. Details and evidence labels are in STATUS.md.

0. CI lint gate (owner decision needed). `ruff check .` and `ruff format --check .` fail on `main` because of the imported snapshot: `agent-eval/` (151 lint findings, 17 files unformatted), `companion/` (31 files unformatted; it mirrors the separate powder-ranger-bot repository and has its own CI), plus 7 older files in `scripts/` and 1 in `tests/`. Options: (a) run `ruff format` and safe `ruff check --fix` on all of it, (b) exclude `companion/` from the root ruff run and format the rest. Not done without approval because it rewrites mirrored and experimental code wholesale.
1. Reproduce and fix input delivery in an offline fixture and measure actual end-to-end response.
   - DONE (SYNTHETIC, Linux): Governor-path fixture for the console's one-step, release-frame fix, benchmark `scripts/bench/step_delivery.py`.
   - NEXT (needs Windows/MSI, owner attended): native receiver window fixture that logs key and pad receipt; run the real `ranger_console.py --developer-input-check` step against it under one run id; record intent, Governor decision, adapter emission, receiver receipt and marker movement; include a wrong-focus case. `scripts/step_fixture.py` gives the expected Governor-side timings to compare with.
2. Measure viewport and inference latency; remove redundant copies, queues and calls. BLOCKED in the cloud (needs Windows, native window hosting and capture hardware).
3. Connect existing game-state and knowledge pipelines to the companion; add retrieval and scene recovery tests. Portable starting points: `agent-eval/mgs_campaign.py` and `mgs_scene_retry.py` have no tests; the composer's `answer()` in `ranger_console.py` is keyword matching on one hint string and could read the selected profile's pack through the catalog boundary.
4. Improve learning from recorded outcomes, failure classification, retry and coaching in supported local environments.
5. Validate library navigation, attach/detach, handoff and Linux-compatible pure logic tests.
   - DONE: catalog validation and honest unsupported cards with 17 SYNTHETIC tests; Windows-safe executable identity.
   - NEXT: extract library shelf ordering and launch-decision logic from `ranger_console.launch_game` (attach vs. start vs. refuse duplicate) into a pure function and test it; check the problem text renders in the Tk library on Windows.
6. Document remaining platform-specific requirements and run reproducible benchmarks.
