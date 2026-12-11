# Waypoint navigator: what the live attempts showed, and the upgrade

Scope: `agent-eval/live/trail.py` (Nav), `nav_gate.py` (Gate), `nav_runner.py` (live runner). The three Dock attempts of
2026-12-11 (logs nav1/nav2/nav3, run records in the run-record folder, outside the repo) are the ONLY live evidence. Nothing
reached the final area; no clear is claimed anywhere. Every upgrade below is SYNTHETIC-tested only and UNVERIFIED live.

Evidence labels used: VERIFIED, PARTIALLY VERIFIED, UNVERIFIED, FAILED, BLOCKED, NOT IMPLEMENTED.

Evidence files: the rows in section 1 that name a log or the recording as their source rest on files that are NOT in the
repo and could not be re-opened by the repo reviewers: nav1.log, nav2.log, nav3.log, their run records, and the recorded
human run. They live in the evidence folder kept outside the repo and the run-record folder, so the
coordinator can spot-check them there. From the repo alone those rows are PARTIALLY VERIFIED at best.

## 1. What the three attempts showed

| # | Claim | Label | Source |
|---|-------|-------|--------|
| A1 | Attempt 1 ended with `focus_loss` after 20.9 s, in the flooded pipe (waypoint 24, oxygen 828 and falling about 15 per second). The runner released the keys and left the player character where it was, in the water. | PARTIALLY VERIFIED | nav1.log, run record 124805Z (log; file outside the repo, not re-opened from here) |
| A2 | Attempt 2 stopped itself with "blocked: 40 stuck steps" at waypoint 38, after about 55 s of sliding back and forth around (-8050, -2300) with oxygen full. | PARTIALLY VERIFIED | nav2.log (log; file outside the repo, not re-opened from here) |
| A2b | Why it was blocked there (an obstacle, a stance problem, a door). Attempt 3 passed the same stretch (waypoints 38-43) without trouble. | UNVERIFIED | no cause in the logs |
| A3a | Attempt 3 was hunted (alert 3) around waypoint 67, near (-845, -8205), backed out, and a game over followed at 20.8 s. | PARTIALLY VERIFIED | nav3.log (`hunted` events, `game_over`) (log; file outside the repo, not re-opened from here) |
| A3b | The cause: the trail replays positions only and has no model of the guard's patrol timing, so the same position at a different moment meets the guard. | UNVERIFIED (inference; the owner reached the same reading) | not testable from the logs |
| A3c | After the respawn the second life went through the pipe about 3 to 4 times slower than the human did (about 18 s from waypoint 8 to waypoint 26 against about 5 s on the human's clock) and oxygen fell from 1011 to 773 before it surfaced. The human run's own oxygen only fell from 1022 to 955 over the same section. | PARTIALLY VERIFIED (the logs and the recorded human run exist; the speed ratio is my own comparison of their two clocks, whose alignment was not independently checked) | nav3.log, the recorded human run (kept outside the repo) |
| A3d | Oxygen refilled to 1024 near (-4106, 332) (waypoint 26-27), so the player surfaced there; then the bot stalled at waypoint 27 for about 40 s moving around (-5450..-5360, 446..514) while oxygen drained from 1010 to 650, and the runner stopped itself (blocked, 40 stuck steps) at 91 s. | PARTIALLY VERIFIED | nav3.log (log; file outside the repo, not re-opened from here) |
| A3e | The position during that stall is horizontally within about 330-450 units of waypoints 17 and 18, whose recorded height is about -2400, while its own target (waypoint 27) is recorded at +74. So the bot was in the right place on the map and the wrong place in height. | PARTIALLY VERIFIED (positions are in the log; the geometry is computed here) | nav3.log, dock-trail.json |
| A3f | The player character was about 600 deeper than the human (y about -3000 against about -2400), and drowned after the runner stopped. | UNVERIFIED here: reported by the owner. The nav events did not log y, so the logs cannot show it. | owner report |
| A3g | The runner, on any stop, released the keys and did nothing else. Nobody moved the player character. | PARTIALLY VERIFIED (the pre-change code read at the time showed only a key release on stop; that code is replaced in this checkout, and "nobody moved the player" rests on the logs showing no move events after `stop`) | nav1.log..nav3.log (external); the replaced code is in git history, not in the tree |
| G1 | The recorded human run is stance-sensitive in y: crawl waypoints sit about 700-850 below standing ones (about 250-480 against about 1100). The pipe waypoints go down to about -2420 and come back up to +1054 (waypoints 8-30). | PARTIALLY VERIFIED | dock-trail.json, human run (from the recording; file outside the repo, not re-opened from here) |
| G2 | In the human run oxygen starts to fall when the recorded height is below about -2300 (waypoint 9) and rises again from waypoint 24 (y -981). A surface line near y = -1000 is therefore a reasonable first estimate. | PARTIALLY VERIFIED (one human run) | human run |

## 2. What was built (all SYNTHETIC-tested; none of it live)

### (a) Height awareness (Nav)
- Waypoints carry `y`. Localisation cost = horizontal distance + `HEIGHT_W` (0.6) x |y - recorded y|, used for the
  first reading, after a teleport, when rejoining after a retreat and after a wrong-layer retrace.
- A waypoint counts as reached only when the height is also within `LAYER_DY` (500) of it.
- Wrong-layer detector: if no waypoint from three behind to three ahead of the target (inclusive) is both within `LAYER_NEAR` (1500) horizontally and
  within `LAYER_DY` in height, for `LAYER_STEPS` (4) steps in a row, the player is off-route. The event is logged,
  `mode` becomes `layer`, and the player retraces the crumbs recorded while the height matched. When the height matches
  again (or after `LAYER_RETRACE_MAX` steps) it re-localises by height over the whole trail and carries on. The same
  wrong layer near the same waypoint more than `LAYER_LIMIT` (3) times stops the run with a reason.
- Stance-aware heights: the trail's heights are the human's, taken in the human's stance, and crawl waypoints sit about
  `STANCE_DY` (800) below standing ones (G1). Every height comparison (localisation cost, reached, wrong-layer match)
  first brings the player's height to the waypoint's stance using the navigator's crouch state (which follows the
  game's stance reading), so crouching next to a standing waypoint before a crawl, or standing after one, is not a
  height mismatch; during the few steps after a stance tap the smaller of the raw and adjusted errors counts. Without
  this, a stance-coupled walker stalled at waypoint 41 (the stand-up needs the target past the last crawl waypoint).
  The regression is SYNTHETIC (`test_stance_coupled_height_does_not_stall_the_real_trail_at_a_crawl_boundary`); the
  800 figure comes from one human run (G1) and the coupling is UNVERIFIED live.
- Switched off per point when `y` is missing, for the whole navigator with `Nav(..., layer_dy=None)`.
- Replaying the real trail through a stance-coupled perfect walker (on the target waypoint, height from the trail
  shifted by the stance it is in, oxygen reading full, no guard) produces no wrong-layer events and reaches the final
  waypoint standing (the test above, SYNTHETIC; it replaced an earlier walker that took heights straight from the trail). It says nothing about how a real, imperfect
  player character behaves at the thresholds.
- While an oxygen exit walks (it walks away from the target waypoint) the height bookkeeping is paused, and the wrong
  counters are cleared when the exit starts and ends. A review found the exit used to log a bogus wrong-layer event
  (SYNTHETIC regression test). The stuck counters are cleared when the exit ends too.

### (b) Safe exit and the oxygen budget
- Oxygen budget: with a human oxygen profile per waypoint (point key `o2`, or `build_o2_profile(points, rows)` from the
  human run rows; the runner reads the file given with `--human-run` or the environment variable `AETHER_HUMAN_RUN`),
  oxygen below that profile minus `O2_MARGIN` (120), or below `O2_FLOOR` (450) anywhere (also inside a planned crawl),
  starts a water exit: walk the trail to the nearest waypoint (by trail length, forward or back) at or above
  `SURFACE_Y` (-1000), then stay there, in small moves, until `O2_REFILL` (990). An exit counts as an `oxygen` event and
  more than `O2_LIMIT` (3) of them near the same waypoint stops the run. Without a profile only the floor applies.
- Gate: `Gate.before_stop(gs, why, now)` is asked whenever the runner is about to stop. With oxygen below `O2_FULL`
  (1000) or falling it answers `exit` (once per run). `Gate.exit_check(gs, now)` is then asked every loop: `exit` means
  take one `Nav.exit_step`, `stop` means done (oxygen restored, `EXIT_BUDGET_S` = 25 s spent, died, stage changed,
  telemetry lost for more than `EXIT_MISS_S`).
- Never exits for: stop file, focus loss, a refused frame, telemetry loss, an exception, a stage change, game over
  limits (`NO_EXIT`). Nothing may be sent in those cases, or there is nobody to save.
- The exit ends on refilled oxygen only when the reported height is also at or above `EXIT_SURFACE_Y` (-1000), and a
  missing oxygen reading is tolerated for `EXIT_MISS_S` like a missing position (both from the second review).
- Bounds on the in-step oxygen exit: at most `O2_LIMIT` exits near one waypoint, and one exit lasts at most
  `O2_EXIT_STEPS` (120) steps before the run stops with a reason. The stuck-step stop is suspended while it walks, so
  that step bound (plus the runner's gate stall clock and the run cap) is what ends a blocked exit.
- Runner: `safe_exit(cause)` after the main loop, exception-safe, releases the keys when it ends. Every existing stop
  path and the cleanup order are unchanged; the exit result is logged (`exit_start`, `exit`, `exit_end`) and written to
  the run record (`safe_exit`).

### (c) Retry policy after an alert or wrong layer
- Every alert retreat, wrong layer and oxygen exit is logged with its waypoint (`Nav.events`). The log survives
  `Nav.reset()` (the runner calls it after a respawn); `reset(hard=True)` forgets it.
- A section is the waypoints within `SECTION_SPAN` (6) of a logged event. The n-th time a section is approached after
  n alert events it uses `VARIANTS[(n-1) % 5]`: slow (hold 0.5x), sidestep (first retreat steps go perpendicular for
  `SIDESTEP_STEPS`), fast (1.7x), slow+sidestep, fast+sidestep. Shorter or longer holds change the duty cycle of the
  held direction, not the game's walking speed. Whether this shifts timing enough to avoid a guard is UNVERIFIED.
- The sidestep belongs to the approach that carries its label: an alert during an approach labelled [sidestep]
  (or slow+sidestep, fast+sidestep) starts its retreat sideways; an alert during [slow] or [fast] retreats plainly.
  (A review found the sidestep applied one approach early; fixed, SYNTHETIC-tested for all six labels.)
- Variants are chosen by alert events only (guard timing is what they target). A section that also has an oxygen or
  wrong-layer event is never approached with a hold factor below 1.0 (slower in the water costs oxygen); the label may
  still read [slow] there while the hold is normal. A sidestep left over from a retreat that cleared at once is dropped
  when the retreat ends and only fires for a hunt. `summary()["sections"]` clusters events by the same rule the
  behaviour uses (a gap over `SECTION_SPAN` starts a new section).
- The runner's safe-exit loop now lives in `nav_gate.run_safe_exit` (everything injected) and is SYNTHETIC-tested:
  keys released on refusal, focus loss, stop file, budget end and exception; no exit for stop-file, focus-loss or
  refused stops. `load_o2_profile` has a SYNTHETIC test (missing file, bad JSON, non-dict rows). The runner's own main loop (its
  call of `safe_exit`, the event fields, the run record) still has no unit test: it was checked by ast parse and ruff
  only and is UNVERIFIED live.
- A malformed human-run file (non-dict rows, string oxygen) no longer crashes the runner at startup: the profile
  builder skips bad rows and `load_o2_profile` falls back to "budget rule off" on any parse error.
- Never standing still is kept: every variant is still a move.

### (d) Runner
- `nav` events now carry `y`, `stance` (the game's reading), `crouched` (the navigator's assumption), `mode` and `life`.
- `summary` event and run-record fields `nav_summary` (lives, reached, best, `guard_free_reach`, alerts, wrong layer,
  oxygen exits, stuck total, per-section counts), `safe_exit`, `o2_budget_profile`.
- `guard_free_reach` is the furthest waypoint a life reached before its first alert (or at its end if it never alerted).
- CLI unchanged; new optional `--human-run <jsonl>` (and `AETHER_HUMAN_RUN`).

## 3. Not done / open

- NOT IMPLEMENTED: guard-timing awareness. The retry variants are a blunt way to avoid replaying the same timing; a
  real fix needs the guard's position or patrol phase (memory telemetry for guards is not mapped).
- NOT IMPLEMENTED: a fix for the waypoint-38 block of attempt 2 (cause unknown, A2b).
- UNVERIFIED: every threshold (`LAYER_DY`, `LAYER_NEAR`, `LAYER_STEPS`, `SURFACE_Y`, `O2_MARGIN`, `O2_FLOOR`,
  `EXIT_BUDGET_S`, the variant factors) is a first guess from one human run and three bot attempts. They need a live
  run with the new `y` logging before they can be tuned. In particular a stance mismatch (standing where the human
  crawled) shifts y by about 700-850 and can look like a wrong layer.
- `dock-trail.json` has no `o2` per point yet; the oxygen budget needs `--human-run` (or `o2` added to the trail by
  `build_trail.py`, not owned here). The human run file stays outside the repo.
- The safe exit walks the recorded trail to a surface waypoint. If the player character is below the trail in height,
  the walk may be blocked; it is bounded by `EXIT_BUDGET_S`, then the run stops as before.
- BLOCKED: any claim about drowning, the final area or a clear.
