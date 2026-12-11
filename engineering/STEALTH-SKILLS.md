# Stealth and world-interaction skills

Module: `agent-eval/live/skills/stealth.py` (registers 10 skills on import). Numbers: `game-packs/mgs1/stealth-params.json`
(profile mgs1). Tests: `tests/agent_eval/test_skills_stealth.py` (all SYNTHETIC).

Evidence: every skill and every number is **UNVERIFIED**. Nothing here has been run in the live game. The enemy numbers come
from offline reading of the decompilation (research r2-enemy); the item-menu and stance key behaviour is a guess. The tests
use a simulated guard, simulated oxygen, a simulated item menu and simple kinematics, so they show only that the logic is
consistent with itself and that the rules below hold.

## Rules every skill keeps (tested)

- Pure: no key send, no clock read (time is `Context.now`), no file or process I/O while a skill runs. `load_params()` is
  a start-up helper and the only file read.
- Never stand still in the open: every `step()` is a `move` or `tap` with buttons, or `done`/`stop`. The only `wait` moves
  are at most 0.6 s, carry `why="exception:..."`, and are bounded: menu settling (inside a game menu), the explicit
  hiding phase of `hide_in_box` (capped by `hide_max_s`), the lift ride of `take_elevator` (capped by `ride_s`), and the
  settle waits of `skip_codec` (a codec label while the player still moves; capped by `max_settle_waits`, then `done`).
- Repeatable: every skill can run again in the same stage. Per-episode state is cleared when an episode ends (`evade_alert`
  time budget, `hug_wall_sneak` segment, `hide_in_box` phase, `pass_door` door, `crawl_low` section); state that must
  outlive an episode is kept apart: the `hide_in_box` cooldown, and the sets of spent doors, sections and wall segments
  (forgotten when the player is far from them or the guard is clear). A failed `hide_in_box` menu plan is the one thing
  that is not retried. Tested with two episodes per skill.
- Play frames: a skill is blocked only on the labels black / continue / codec (`skills.base.is_play_label`) and `no_radar`.
  The labels dock_spawn, alert and evasion are play frames; alert gating uses `alert_level`.
- A menu is a plan (`PlanStep`: buttons, hold, settle, `expect`, timeout). When a label is supplied and the expectation is
  not met in time the plan fails and the skill finishes; it never keeps pressing on a screen that is not the expected one.
- Unknown parameters raise `ValueError`; unknown buttons in the menu map raise `ValueError`; empty or NaN readings never
  raise (the skills answer `done` or `stop`).
- Axes: UP = -z, DOWN = +z, LEFT = -x, RIGHT = +x. Yaw: int16, 4096 per turn, 0 = +z, 1024 = +x.

## Skills

| Skill | Ready when | Inputs | Outputs | How to verify live |
|---|---|---|---|---|
| `crawl_low` | stage has a configured section, player inside it or within `lead_in` | position, stage, stance (0/1/2), `sections` | tap SOUTH (cooldown, max `max_taps`), walk to the exit, stand up after `lead_out`; done | In a low passage log stance (0x78E800) and position while the skill runs; check one SOUTH tap really reaches the wanted stance and that a second tap returns to standing |
| `avoid_vision_cone` | alert <= `max_alert`, a guard's cone covers the player or is within `avoid_margin_deg` | player pos/height, guard x/y/z/yaw | one of 8 directions, `hold_s`; done at `clear_margin_deg` outside every cone | Stand in front of a guard at 3000 units while only reading its alert counter; walk the skill's sidestep and note whether the counter keeps rising. Measures `vision_range`, `half_angle_deg`, the yaw sign |
| `hug_wall_sneak` | alert <= `max_alert`, guard within `guard_near`, a cover segment within `wall_reach` | position, stage, guards, `cover` segments | walk to the wall then along it away from the guard; done at the end / guard clear / alert | Record wall segments from a human run; check the sneaking player does not raise a guard's alert counter |
| `hide_in_box` | clear alert, a box owned, guard within `trigger_dist` with the player near its cone (or within `trigger_close`) | items, equipped item, guards, label, menu map | menu taps, bounded waits tagged `exception:hidden`, un-equip plan; done | First verify the item-menu plan alone. Then measure how far a guard sees a boxed, stationary player and the real kick distance |
| `heal_when_low` | life < `life_low_frac`, a ration owned, clear alert, no guard within `safe_dist` | life/max, items, guards | menu plan; `outcome` ok / no_effect / failed judged later | Run once at low life: life and the ration count must change; capture the item menu frames to confirm the key map |
| `evade_alert` | alert in {2, 3} (memory, world or frame label) | alert, position, guards, `cover_points`, clear crumbs | 8-direction moves away or to cover; done when alert 0 or after `max_s` | Trigger an alert on purpose; time-stamp the alert mode (0x995330) to see how long evasion lasts and whether moving away shortens it |
| `pass_door` | a door within `approach_dist`, requirement known, owned card level >= requirement (or 0) | doors, card_level, equipped item, `requirements` | equip plan if the card is not equipped, walk to and `through_dist` past the door; done | Walk to a door with a lower and a higher card; record the door state byte; fill `requirements` from `knowledge/doors_keycards.json` |
| `take_elevator` | stage has a configured lift | position, stage, `elevators` | walk to `entry`, then `inside`, then panel taps (EAST, choice, EAST), then bounded ride waits; done on stage change | Record a human ride: where the panel shows, which button picks the floor, how long the ride lasts |
| `skip_codec` | label codec or black and the player was still for `still_s` (codec alone if no position) | label, position history, `now` | tap EAST; done when the label goes (or after `max_taps`) | Compare against a recording of a Codec call: does one EAST tap advance one line? Confirm it never fires in play |
| `water_surface` | oxygen known and < `o2_leave` | oxygen, position, height, crumbs recorded while oxygen >= `crumb_o2`, `surface_points` | retrace moves to the newest crumb; done when oxygen >= `o2_refill`, or nothing known | In the flooded pipe: watch oxygen and height while retracing; check the retrace actually ends at a place where oxygen refills |

## Parameters and their sources

All values live in `game-packs/mgs1/stealth-params.json` as `{value, unit, source, evidence}` (all evidence UNVERIFIED);
`load_params()` returns `{skill: {param: value}}` for the constructors. A test checks that the file lists exactly the keys
and values of each class's `DEFAULTS`, so a number is changed in the JSON and the code is not touched.

| Parameter group | Values | Source |
|---|---|---|
| cone: `vision_range` 6000, `vision_margin` 2000, `half_angle_deg` 45, `min_dist` 500, `vert_range` 2000 | eye length 4000 + 2000, 512 of 4096 yaw units, angle test skipped when close, vertical band | research r2-enemy (enemy.c in the decompilation). The vertical band is tested first (a guard on another floor never sees the player). When a guard carries its own live `vision_len` the range is `vision_len + vision_margin`. One live read showed a range of 5000, so a per-stage override is likely |
| `kick_dist` 1500 | a guard this close kicks a stationary box | research r2-enemy |
| stance: `target_stance` 2, `tap_button` SOUTH | SOUTH = Shift = crouch / stance key | task keyboard facts; memory_notes (stance 0 and 2 seen) |
| `panel_button` / `skip_codec.tap_button` EAST | EAST = Space = action, also skips Codec | task keyboard facts |
| `o2_leave` 750, `o2_refill` 990, `crumb_reach` 250 | oxygen full 1024; one human run | `trail.py` (O2_PANIC 700 raised so this skill acts before the arbiter's 700, O2_REFILL). `water_surface` has no surface-height test: it ends on oxygen only, because a gas room drains oxygen on dry land too |
| `hold_s` 0.25, `diag` 350, `stuck_min` 40 | same as the navigator | `trail.py` |
| `menu` (item menu key map) | open LEFT_SHOULDER, cursor DPAD_RIGHT/LEFT, select EAST, cursor starts on the first owned item, owned items listed in item-id order, selecting the equipped item un-equips | **no source, a guess** (UNVERIFIED). `menu_label` / `play_label` are None so nothing is checked until a classifier can name the menu |
| `requirements`, `sections`, `cover`, `cover_points`, `elevators`, `surface_points` | empty | nothing is shipped: they are per-stage calibration data. `requirements` should be filled from `knowledge/doors_keycards.json` (a level N card opens doors <= N; the card must be equipped: two independent sources, outside this repo) |

## Interaction with the brain

- `hide_in_box` (hidden phase) and `take_elevator` (ride) deliberately return `wait` moves. The brain's `max_waits` (default 4
  in a row) will call them stalled. Either raise `max_waits` for these skills or exempt them; this was not changed because
  the brain is not part of this work.
- `water_surface.o2_leave` (750) is above the arbiter's `o2_low` (700) so it gets the first go; `evade_alert` and
  `flee_along_crumbs` overlap on alert 2 and 3 and the brain's priority decides.
- `pass_door.blocked_reason` (and `failed` on several skills) explain why a skill refused, for logs.

## Open points (all need the live game)

1. Does one SOUTH tap cycle stand, crouch, prone? How long does the stance reading lag the key?
2. The item menu: key map, cursor start, whether selecting a ration uses it at once, whether the game pauses in the menu,
   whether the same selection un-equips a box. A menu label is needed from the classifier to turn on the plan's checks.
3. Cone numbers, the yaw sign of a guard against the player's, and whether walls block sight (the skill ignores walls).
4. Whether a Codec tap needs a gap between taps, and what the screen looks like during a lift ride.
5. Where the low sections, wall segments, cover points, lifts and surface points are on each stage.
