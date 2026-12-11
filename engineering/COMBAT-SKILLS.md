# Combat skills (profile mgs1)

Module `agent-eval/live/skills/combat.py`, parameters `game-packs/mgs1/combat-params.json`, tests `tests/agent_eval/test_skills_combat.py` (SYNTHETIC only).

**Evidence: every skill and every parameter here is UNVERIFIED** (read from the decompilation notes in the private knowledge folder outside the repo (the `r1-combat` notes; the `r1-combat/summary.md` strings in the params file and annotations point there and cannot be opened from this repository) and from recordings of human runs), except where the parameter table says PARTIALLY VERIFIED. Nothing was run in the live game. The tests drive a simulated player and a simulated guard (position, yaw, view cone); they prove the logic, not the game. Section 7 lists the live experiments that would promote each parameter.

## 1. What "CQC" means here

The game has no CQC system as such. The owner's "CQC" is the attack sequence plus the throw, so the skills are: the three-press punch combo, grab-from-behind then choke or neck snap, the throw, and shooting, plus the approach, the wall knock lure and a hold-up skill. A research pass found no hold-up or surrender mechanic in the code or the manual, so `hold_up` is disabled by default and is only an experiment (section 7, H1).

## 2. Inputs

Controller output exists only in the live runners (KeyboardMouseAdapter + LatchedOutput). A skill only returns a `Move`; the runner turns the GamepadFrame button names into key presses.

| GamepadFrame button | PC key | Used for | Known? |
|---|---|---|---|
| `DPAD_UP` / `DPAD_DOWN` / `DPAD_LEFT` | Up / Down / Left arrow | move (UP = -z, DOWN = +z, LEFT = -x) | PARTIALLY VERIFIED: used by earlier navigation runs whose recordings are kept outside the repo, no committed run record is cited yet |
| `DPAD_RIGHT` | Backslash | move (+x) | PARTIALLY VERIFIED: same earlier runs, no committed record |
| `EAST` | Space | action: punch, knock on a wall (also skips Codec) | owner's key map; the punch and knock effects are UNVERIFIED |
| `SOUTH` | Shift | crouch / crawl (not used by combat skills yet) | owner's key map |
| `WEST` | not decoded for this install (platform button name WEST; the stock keyboard layout uses Ctrl) | weapon button: choke / throw unarmed, aim and fire armed | UNVERIFIED: the `weapon_button` parameter and the runner's key map must be set after experiment C2 |
| `START` | Return | menu confirm (does nothing in play) | not used here |
| `BACK` | Escape | pause menu | not used here |

Move kinds produced: `move` (hold d-pad buttons for `hold_s`), `tap` (one press, weapon button or weapon button plus a direction), `combo` (a fully specified, bounded tuple of `Step(buttons, hold_s, gap_s)`, at most 16 steps and 6 s), `wait` (animation settling only, at most 0.6 s, used for the grab animation and the reload), `done`.

## 3. Skills

All are registered in the skill registry on import of `skills.combat`; none is `terminal` (a `done` Move means only this skill finished; read `finish_reason` and `success` on the instance). A step after a finished episode starts a new one; `on_enter` always starts a fresh run (clock and run state reset) and `on_exit` drops the state of a run that was cut short (pre-emption), so a pre-empted skill never resumes mid-run. `ready()` does not depend on a previous finish: a finished skill is selectable again as soon as its preconditions hold for the current guards. `set_target(id)` pins a guard; otherwise the nearest eligible guard is chosen and kept.

Common abort path (every skill, checked on every step, answered with `Move("done")` and `success = False`): a cutscene / Codec / black / Continue frame (`non_play_frame`), no readable world (`no_world`), own life under `life_floor_frac` (`own_life_low`), the life reading falling since the last step (`player_hit`), the alert level reaching `abort_alert` (`alert_escalated`), `max_duration_s` of runner time (`timeout`), the target gone or down before the attack (`target_gone` / `target_down`). After the skill's own attack input, the target going down or gone is a success.

| Skill | Purpose | Inputs (buttons / keys) | Preconditions (`ready`) | Output and own aborts |
|---|---|---|---|---|
| `approach_target` | Close in on a guard that has not noticed the player, staying outside every known view cone, ending behind it | d-pad (arrows / Backslash) | world readable; a guard with known position and yaw, not aware (alert counter 0), within `approach_max_dist`, not already within `arrive_dist` and behind it; global alert below 2 | `move` steps along a cone-free path (visibility graph of waypoint rings around the target, replanned every `replan_steps` or when a guard moves or turns); success `arrived_behind`; aborts `target_alerted`, `blocked` (no displacement), `no_safe_path`, `step_limit`, `no_yaw` |
| `punch_combo` | The timed punch, punch, kick sequence | `EAST` (Space) plus d-pad to close in and turn | guard within `engage_dist` | `move` to close in (to `punch_dist_max`) and turn (when more than `auto_turn_deg` off the facing), then one `combo` of three `EAST` presses at `chain1_tick` and `chain2_tick`, then a recover gap; success `combo_complete` after `max_combos`; aborts `cannot_close`, `cannot_face` |
| `grab_hold` | Move to the grab position behind the guard, grab / choke, then neck snap or release | `WEST` (weapon button, no direction held) | unarmed (inventory weapon None); guard within `close_in_max`, within `behind_half_angle_deg` of straight behind, not aware; alert below 3 | `move` to `grab_behind_dist` behind it, `tap` `WEST`, short `wait`, then `combo` of `snap_taps` `WEST` taps (finish `snap`) or nothing (finish `release`); success `snap_issued` / `grip_released`; aborts `weapon_equipped`, `cannot_close`, `target_alerted` before the grab |
| `throw` | Throw a guard that is in the front boxes, then step away | `WEST` plus one d-pad button (`direction` rule) | unarmed; guard within `close_in_max`; player yaw known | `move` to line up (within `throw_forward_max` ahead and `throw_lateral_max` aside), `tap` `WEST` + direction, `retreat_steps` moves away; success `thrown`; abort `cannot_align`, `weapon_equipped` |
| `pistol_shot` | Face the guard, hold to aim, release to fire, reload, respect ammo | `WEST` (hold to aim, release fires) plus d-pad to turn | a listed weapon equipped (`weapon_slots`, default slot 0 = the pistol, an index into `world_state.WEAPON_NAMES`); total ammo not 0; magazine or spare rounds above 0 when readable; guard within `auto_aim_range` | `move` to turn when more than `auto_aim_half_deg` off; one-step `combo` (hold `WEST` `aim_hold_s`, release, `shot_gap_s`); `wait` while the magazine reads 0 (at most `reload_wait_steps`); aborts `no_ammo`, `no_weapon`, `reload_stuck`, `shot_limit`, `out_of_range`, `cannot_face` |
| `hold_up` | Draw the weapon at a guard and keep the aim for a bounded time (experiment; no such mechanic was found) | `WEST` held | `enabled` true (default false), a listed weapon, guard between `hold_dist_min` and `hold_dist_max` | `move` holding `WEST` for `hold_step_s` up to `hold_steps_max` times; success `hold_ended`; the release fires one shot |
| `knock_wall` | Lure a guard with a knock | d-pad into the wall, `EAST` (Space) | alert below 2; `wall_dir` set (`set_wall()`; the wall bit alone is not enough because the lean needs a direction); an unaware guard between `lure_dist_min` and `lure_dist_max`; player outside every view cone | `move` into the wall until the status word shows the wall bit, `combo` of `knock_count` `EAST` presses, `watch_steps_max` more lean moves; success `knocked`; aborts `no_wall`, `seen`, `no_wall_dir` |

`never standing still`: every step is a `move` or `tap` with real buttons, a validated `combo`, a `wait` of at most 0.6 s inside a bounded run of waits (the grab settle, the reload), or `done`. A fuzz test checks this on random states for every skill.

## 4. Engage selector

`engage_selector(ctx, table=None, instances=None, only=None) -> Selection(skill, reason, target_id, ranking)` ranks the options whose `ready()` is true for the nearest guard and returns the best name with a reason, or `skill=None` with the reason (no world, not in play, own life under the floor, no guard, nothing ready, with the missing weapon or ammo named). `EngageAdvisor.choose(ctx, candidates)` wraps it as a Brain advisor.

| Situation | Order of preference (score) |
|---|---|
| Guard unaware | `grab_hold` 95, `throw` 75, `approach_target` 70, `punch_combo` 50, `knock_wall` 45, `pistol_shot` 20 (loud), `hold_up` 10; `prefer_throw` swaps grab and throw |
| Guard aware (own alert counter above 0 or global alert 2 or more) | `punch_combo` 85 within 1000 units (else 60), `pistol_shot` 80 beyond 1500 units (else 60), `throw` 70, `grab_hold` 30 |
| Adjustments | `pistol_shot` +10 within 45 degrees of facing, -15 with total ammo at or under `low_ammo`, +10 when own life is under `low_life_frac`; melee options -10 when own life is under `low_life_frac` |
| Disengage | own life under `life_floor_frac` (0.25), no readable world, a Codec / black / Continue frame |

The scores are engineering choices (UNVERIFIED), not game data.

## 5. Geometry conventions

Positions int16 `x, y, z` with `x` and `z` horizontal; UP = -z, DOWN = +z, LEFT = -x, RIGHT = +x. Yaw int16, 4096 per turn, yaw 0 faces +z, 1024 faces +x. "Behind" a guard means opposite its yaw (`back_angle_deg` 0 = straight behind, 180 = straight in front). A guard's view cone is the half angle `vision_half_angle_deg` around its yaw out to its `vision_len` (read from the actor when available, else `vision_range`), widened by the margins. Collision boxes in the source are axis-aligned and the code shows no explicit behind test for the choke, so `arrive_back_deg` and `behind_half_angle_deg` are conservative guesses.


## 6. Parameters

Every number below lives in `game-packs/mgs1/combat-params.json` (value, unit, source, evidence, experiment) and is loaded with `combat.load_params()`; a test checks that the file and the code defaults agree. Section `common` applies to every skill. All are UNVERIFIED except where a recording measured them (PARTIALLY VERIFIED).

### Common (every combat skill)

| Parameter | Value | Unit | Source | Evidence | Calibration experiment |
|---|---|---|---|---|---|
| `life_floor_frac` | 0.25 | fraction of max life | engineering choice of this skill (not a game value) | UNVERIFIED | C0: replay a damaged run, confirm the life reading scale and that 25% leaves room to flee |
| `own_hit_drop` | 1 | life units | engineering choice of this skill (not a game value): any fall of the life reading between two steps counts as being hit | UNVERIFIED | C0: take one known hit, check the drop is seen on the next step |
| `step_hold_s` | 0.25 | s | trail.HOLD_S (0.25 s walking hold used by the navigator); key-down to motion 126-306 ms in dock-reference.json | PARTIALLY VERIFIED | C1: hold a direction 0.25 s 20 times, record displacement per step |
| `step_len` | 500.0 | world units per step | recorded human runs: combat.md section 3 (run speed about 3250 units/s) times 0.25 s, minus start-up latency | PARTIALLY VERIFIED | C1: same experiment; set to the median displacement |
| `stuck_min_move` | 40.0 | world units per step | trail.MOVE_MIN (40) | UNVERIFIED | C1: displacement while pressed against a wall |
| `stuck_limit` | 8 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | C1 |
| `aware_threshold` | 0 | guard alert counter 0..255 | world_state.Enemy.alert doc (counter, 255 = fully alerted); offset UNVERIFIED | UNVERIFIED | A1: log the counter while a guard notices the player |
| `blocked_labels` | ["black", "continue", "codec"] | frame labels | skills.base.NON_PLAY_LABELS | UNVERIFIED | C0 |
| `weapon_button` | WEST | GamepadFrame button | platform button name WEST; the PC key of this install is not decoded (stock layout: Ctrl, GOG forum post) | UNVERIFIED | C2: find the PC key bound to the weapon button in the install's options and fix the key map |
| `action_button` | EAST | GamepadFrame button | owner: EAST = Space (action; also skips Codec); platform button EAST | PARTIALLY VERIFIED | C2: confirm a Space tap punches in play |

### `approach_target`

| Parameter | Value | Unit | Source | Evidence | Calibration experiment |
|---|---|---|---|---|---|
| `max_duration_s` | 40.0 | s | engineering choice of this skill (not a game value) (bounded duration) | UNVERIFIED | per-skill experiment |
| `abort_alert` | 2 | alert level 0..3 (99 = never) | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `max_steps` | 160 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | A1 |
| `ring_min` | 1200.0 | world units | engineering choice of this skill (not a game value): radius of the innermost waypoint ring around the target | UNVERIFIED | A1 |
| `sample_step` | 300.0 | world units | engineering choice of this skill (not a game value): spacing of the cone checks along a path segment | UNVERIFIED | A1 |
| `replan_steps` | 6 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | A1 |
| `wp_reach` | 400.0 | world units | engineering choice of this skill (not a game value) | UNVERIFIED | A1 |
| `no_path_limit` | 2 | replans | engineering choice of this skill (not a game value): consecutive replans without a cone-free path before the skill gives up | UNVERIFIED | A1 |
| `vision_half_angle_deg` | 45.0 | degrees | r1-combat/summary.md (decompilation read, UNVERIFIED live): vision half-angle 512 of 4096 = 45 | UNVERIFIED | A1: find the angle at which the guard's alert counter starts to rise |
| `vision_range` | 5000.0 | world units | guess when Enemy.vision_len is unreadable; stage-script eye length not in the decompilation | UNVERIFIED | A1: find the distance at which an idle guard notices a player standing in front |
| `cone_margin_deg` | 10.0 | degrees | engineering choice of this skill (not a game value) | UNVERIFIED | A1 |
| `range_margin` | 300.0 | world units | engineering choice of this skill (not a game value) | UNVERIFIED | A1 |
| `cone_penalty` | 6000.0 | planner cost units | engineering choice of this skill (not a game value) | UNVERIFIED | A1 (synthetic tests tune it) |
| `switch_penalty` | 40.0 | planner cost units | engineering choice of this skill (not a game value) | UNVERIFIED | A1 |
| `behind_dist` | 400.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): the player slides to 300 units behind the guard | UNVERIFIED | A1/G1: grab succeeds from this spot |
| `arrive_dist` | 700.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): choke box half-size 501 on x and z, guard centre within about 800 | UNVERIFIED | G1: largest distance with 10/10 chokes, minus margin |
| `arrive_back_deg` | 75.0 | degrees off straight behind | engineering choice of this skill (not a game value); no behind test was found in code | UNVERIFIED | G1: sweep the bearing, record when the choke fails |
| `approach_max_dist` | 9000.0 | world units | engineering choice of this skill (not a game value) | UNVERIFIED | A1 |

### `punch_combo`

| Parameter | Value | Unit | Source | Evidence | Calibration experiment |
|---|---|---|---|---|---|
| `max_duration_s` | 8.0 | s | engineering choice of this skill (not a game value) (bounded duration) | UNVERIFIED | per-skill experiment |
| `abort_alert` | 99 | alert level 0..3 (99 = never) | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `punch_dist_max` | 1000.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): hit box reach about 1300 forward, minus margin | UNVERIFIED | P1: farthest distance with 10/10 hits |
| `engage_dist` | 1600.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): auto-turn to the nearest guard within 2000 units | UNVERIFIED | P1 |
| `auto_turn_deg` | 90.0 | degrees | r1-combat/summary.md (decompilation read, UNVERIFIED live): auto-turn within +-90 degrees at punch start | UNVERIFIED | P1: punch from 60, 90, 120 degrees off |
| `turn_steps_max` | 4 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `turn_hold_s` | 0.1 | s | engineering choice of this skill (not a game value) | UNVERIFIED | S1 |
| `close_steps_max` | 8 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `tick_s` | 0.03333333333333333 | s per game tick | combat.md section 2: 30 ticks/s from recorder timing | PARTIALLY VERIFIED | P1: video frame count of one punch |
| `press_hold_s` | 0.05 | s | engineering choice of this skill (not a game value) (about 1.5 ticks) | UNVERIFIED | P1 |
| `chain1_tick` | 3 | ticks after press 1 | r1-combat/summary.md (decompilation read, UNVERIFIED live): chain window ticks 0-5 | UNVERIFIED | P1: sweep 1..5 |
| `chain2_tick` | 9 | ticks after press 2 | r1-combat/summary.md (decompilation read, UNVERIFIED live): chain window ticks 6-12 | UNVERIFIED | P1: sweep 6..12 |
| `recover_ticks` | 15 | ticks | r1-combat/summary.md (decompilation read, UNVERIFIED live): kick impact at tick 22 of the sequence | UNVERIFIED | P1 |
| `max_combos` | 1 | count | engineering choice of this skill (not a game value) | UNVERIFIED | P1 |

### `grab_hold`

| Parameter | Value | Unit | Source | Evidence | Calibration experiment |
|---|---|---|---|---|---|
| `max_duration_s` | 8.0 | s | engineering choice of this skill (not a game value) (bounded duration) | UNVERIFIED | per-skill experiment |
| `abort_alert` | 3 | alert level 0..3 (99 = never) | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `require_unarmed` | true | bool | r1-combat/summary.md (decompilation read, UNVERIFIED live): barehanded weapon button = choke / throw | UNVERIFIED | G1: press the weapon key armed and unarmed |
| `require_behind` | true | bool | engineering choice of this skill (not a game value); code shows no behind test | UNVERIFIED | G1 |
| `allow_aware` | false | bool | engineering choice of this skill (not a game value) | UNVERIFIED | G1: grab an aware guard |
| `behind_half_angle_deg` | 70.0 | degrees off straight behind | engineering choice of this skill (not a game value) | UNVERIFIED | G1 |
| `grab_dist_max` | 700.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): choke box centre within about 800 | UNVERIFIED | G1 |
| `close_in_max` | 1600.0 | world units | engineering choice of this skill (not a game value) | UNVERIFIED | G1 / T1 |
| `close_steps_max` | 8 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `grab_behind_dist` | 300.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): slide to 300 units behind | UNVERIFIED | G1 |
| `grab_press_s` | 0.12 | s | engineering choice of this skill (not a game value) | UNVERIFIED | G1 |
| `settle_s` | 0.2 | s | r1-combat/summary.md (decompilation read, UNVERIFIED live): slide takes 4 ticks, wait at most 0.6 | UNVERIFIED | G1 |
| `finish` | snap | snap / release | engineering choice of this skill (not a game value) | UNVERIFIED | G1 |
| `snap_taps` | 10 | count | r1-combat/summary.md (decompilation read, UNVERIFIED live): neck snap takes 10 weapon-button taps | UNVERIFIED | G1: 8, 10, 12 |
| `snap_hold_s` | 0.04 | s | engineering choice of this skill (not a game value) | UNVERIFIED | G1 |
| `snap_gap_s` | 0.1 | s | r1-combat/summary.md (decompilation read, UNVERIFIED live): grip breaks after 9 ticks (0.3 s) with the button up | UNVERIFIED | G1: 0.06..0.2 |

### `throw`

| Parameter | Value | Unit | Source | Evidence | Calibration experiment |
|---|---|---|---|---|---|
| `max_duration_s` | 8.0 | s | engineering choice of this skill (not a game value) (bounded duration) | UNVERIFIED | per-skill experiment |
| `abort_alert` | 99 | alert level 0..3 (99 = never) | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `require_unarmed` | true | bool | r1-combat/summary.md (decompilation read, UNVERIFIED live): barehanded weapon button = choke / throw | UNVERIFIED | G1: press the weapon key armed and unarmed |
| `close_in_max` | 1600.0 | world units | engineering choice of this skill (not a game value) | UNVERIFIED | G1 / T1 |
| `throw_forward_max` | 1100.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): throw boxes 600 ahead, half 400 | UNVERIFIED | T1 |
| `throw_lateral_max` | 700.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): boxes at +-400 sideways, half 400 | UNVERIFIED | T1 |
| `align_steps_max` | 6 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | T1 |
| `throw_hold_s` | 0.15 | s | engineering choice of this skill (not a game value) | UNVERIFIED | T1 |
| `direction` | toward_target | toward_target / away_from_target / button | r1-combat/summary.md (decompilation read, UNVERIFIED live): throw needs a direction held; which one is unknown | UNVERIFIED | T1: all 4 directions |
| `retreat_steps` | 4 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | T1 |

### `pistol_shot`

| Parameter | Value | Unit | Source | Evidence | Calibration experiment |
|---|---|---|---|---|---|
| `max_duration_s` | 25.0 | s | engineering choice of this skill (not a game value) (bounded duration) | UNVERIFIED | per-skill experiment |
| `abort_alert` | 99 | alert level 0..3 (99 = never) | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `weapon_slots` | [0] | slot indices into world_state.WEAPON_NAMES (0 = the pistol, 1 = the rifle) | world_state.WEAPON_NAMES order | UNVERIFIED | S1 |
| `auto_aim_range` | 6000.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): auto-aim finds a guard within 6000 units | UNVERIFIED | S1: 3, 6, 9 m |
| `auto_aim_half_deg` | 45.0 | degrees | r1-combat/summary.md (decompilation read, UNVERIFIED live): auto-aim within +-45 degrees | UNVERIFIED | S1: 0, 30, 60 degrees off |
| `aim_hold_s` | 0.5 | s | engineering choice of this skill (not a game value); aim animation duration is not in code | UNVERIFIED | S1: shortest hold that always fires |
| `shot_gap_s` | 0.3 | s | engineering choice of this skill (not a game value); shot animation duration is not in code | UNVERIFIED | S1 |
| `max_shots` | 14 | count | engineering choice of this skill (not a game value) (guard life 384 / 64 per hit = 6, up to 9 for tougher overlays) | UNVERIFIED | S1 |
| `mag_capacity_default` | 12 | rounds | r1-combat/summary.md (decompilation read, UNVERIFIED live): magazine 12 | UNVERIFIED | S1 |
| `reload_wait_s` | 0.5 | s per wait step (max 0.6) | engineering choice of this skill (not a game value) | UNVERIFIED | S1: time the reload |
| `reload_wait_steps` | 5 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | S1 |
| `turn_steps_max` | 4 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `turn_hold_s` | 0.1 | s | engineering choice of this skill (not a game value) | UNVERIFIED | S1 |
| `close_steps_max` | 6 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |

### `hold_up`

| Parameter | Value | Unit | Source | Evidence | Calibration experiment |
|---|---|---|---|---|---|
| `max_duration_s` | 12.0 | s | engineering choice of this skill (not a game value) (bounded duration) | UNVERIFIED | per-skill experiment |
| `abort_alert` | 99 | alert level 0..3 (99 = never) | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `enabled` | false | bool | engineering choice of this skill (not a game value): no hold-up mechanic found in code or manual | UNVERIFIED | H1 |
| `weapon_slots` | [0, 1] | slot indices into world_state.WEAPON_NAMES (0 = the pistol, 1 = the rifle) | world_state.WEAPON_NAMES order | UNVERIFIED | S1 |
| `hold_dist_min` | 1000.0 | world units | engineering choice of this skill (not a game value) | UNVERIFIED | H1 |
| `hold_dist_max` | 6000.0 | world units | engineering choice of this skill (not a game value) | UNVERIFIED | H1 |
| `hold_step_s` | 0.5 | s | engineering choice of this skill (not a game value) | UNVERIFIED | H1 |
| `hold_steps_max` | 8 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | H1 |
| `auto_aim_half_deg` | 45.0 | degrees | r1-combat/summary.md (decompilation read, UNVERIFIED live): auto-aim within +-45 degrees | UNVERIFIED | S1: 0, 30, 60 degrees off |
| `turn_steps_max` | 4 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `turn_hold_s` | 0.1 | s | engineering choice of this skill (not a game value) | UNVERIFIED | S1 |

### `knock_wall`

| Parameter | Value | Unit | Source | Evidence | Calibration experiment |
|---|---|---|---|---|---|
| `max_duration_s` | 8.0 | s | engineering choice of this skill (not a game value) (bounded duration) | UNVERIFIED | per-skill experiment |
| `abort_alert` | 2 | alert level 0..3 (99 = never) | engineering choice of this skill (not a game value) | UNVERIFIED | per-skill experiment |
| `wall_dir` | null | d-pad button or null | set by the caller from the map (no wall map exists yet) | UNVERIFIED | K1 |
| `wall_status_bit` | 65536 | status word bit mask | r1-combat/summary.md (decompilation read, UNVERIFIED live): 0x10000 = wall (world_state names it caution) | UNVERIFIED | K1: log status while leaning |
| `lean_hold_s` | 0.3 | s | r1-combat/summary.md (decompilation read, UNVERIFIED live): knock after 8 ticks against the wall | UNVERIFIED | K1 |
| `lean_steps_max` | 4 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | K1 |
| `trust_without_status` | false | bool | engineering choice of this skill (not a game value) | UNVERIFIED | K1 |
| `knock_count` | 2 | count | engineering choice of this skill (not a game value) | UNVERIFIED | K1 |
| `knock_hold_s` | 0.08 | s | engineering choice of this skill (not a game value) | UNVERIFIED | K1 |
| `knock_gap_s` | 0.35 | s | engineering choice of this skill (not a game value) | UNVERIFIED | K1 |
| `lure_dist_min` | 1500.0 | world units | engineering choice of this skill (not a game value) | UNVERIFIED | K1 |
| `lure_dist_max` | 8000.0 | world units | r1-combat/summary.md (decompilation read, UNVERIFIED live): guards hear a knock within 8000 units | UNVERIFIED | K1 |
| `watch_steps_max` | 3 | steps | engineering choice of this skill (not a game value) | UNVERIFIED | K1 |
| `watch_hold_s` | 0.3 | s | engineering choice of this skill (not a game value) | UNVERIFIED | K1 |
| `vision_half_angle_deg` | 45.0 | degrees | r1-combat/summary.md (decompilation read, UNVERIFIED live): vision half-angle 512 of 4096 = 45 | UNVERIFIED | A1: find the angle at which the guard's alert counter starts to rise |
| `vision_range` | 5000.0 | world units | guess when Enemy.vision_len is unreadable; stage-script eye length not in the decompilation | UNVERIFIED | A1: find the distance at which an idle guard notices a player standing in front |

### `engage_selector`

| Parameter | Value | Unit | Source | Evidence | Calibration experiment |
|---|---|---|---|---|---|
| `prefer_throw` | false | bool | engineering choice of this skill (not a game value) | UNVERIFIED | T1/G1 |
| `low_ammo` | 6 | rounds | engineering choice of this skill (not a game value) | UNVERIFIED | S1 |
| `low_life_frac` | 0.5 | fraction of max life | engineering choice of this skill (not a game value) | UNVERIFIED | C0 |

## 7. Live calibration experiments

Run one at a time in a session where the owner has the game up. Each trial is logged with video and the telemetry rows. An experiment promotes a parameter to VERIFIED only when the stated success count is met and the result is stored with the run record; until then the label stays UNVERIFIED. Experiments with an idle (non-alerted) guard use a guard that does not patrol.

| Id | Experiment | Promotes |
|---|---|---|
| C0 | Replay a damaged run and a known hit: confirm the life reading scale, that the life reading falls on being hit, and that frame labels `codec`, `black`, `continue` block play | `life_floor_frac`, `own_hit_drop`, `blocked_labels` |
| C1 | Hold each direction 0.25 s, 20 times in the open and against a wall; record displacement per step | `step_hold_s`, `step_len`, `stuck_min_move`, `stuck_limit` |
| C2 | Press the candidate weapon key and `Space` in play with and without a weapon equipped; find the PC key of the weapon button and set it in the runner's key map | `weapon_button`, `action_button` |
| A1 | One idle guard; run `approach_target` 10 times from 6 start bearings; log the guard's alert counter, the player's angle in the guard's cone and the distance each step | `vision_half_angle_deg`, `vision_range`, margins, `behind_dist`, `arrive_dist`, `aware_threshold`, planner numbers |
| P1 | From 1.0 m fire the combo 10 times at an idle guard (30 fps video); sweep `chain1_tick` over 1..5 and `chain2_tick` over 6..12; also punch from 60, 90, 120 degrees off | the chain ticks, `punch_dist_max`, `engage_dist`, `auto_turn_deg`, `recover_ticks` |
| G1 | Approach from behind, the side and the front at 0.5, 0.7, 0.9 m and press the weapon key; then count neck snaps for `snap_taps` 8, 10, 12 and `snap_gap_s` 0.06..0.2; armed and unarmed press | `grab_dist_max`, `behind_half_angle_deg`, `require_unarmed`, `snap_*`, `grab_behind_dist`, `settle_s` |
| T1 | Guard 0.4..1.4 m ahead and 0..1 m aside; weapon key with each of the four directions and with none, 10 trials per cell | `throw_forward_max`, `throw_lateral_max`, `direction`, `retreat_steps` |
| S1 | At 3, 6 and 9 m fire a full magazine at an idle guard 5 times each; log hits to drop him, shots until the magazine reads 0, the reload time, auto-aim turning from 0, 30, 60 degrees off | `auto_aim_range`, `auto_aim_half_deg`, `aim_hold_s`, `shot_gap_s`, `reload_wait_*`, `max_shots`, `mag_capacity_default` |
| H1 | Enable `hold_up` in a test copy; aim at an idle guard from 2, 4, 6 m for 3 s and watch for any reaction | `hold_up` (otherwise mark the mechanic FAILED) |
| K1 | Stand at a wall 3, 6, 9 m from an idle guard, knock twice, log the guard's counter and heading for 10 s; log the status word while leaning | `wall_status_bit`, `lean_*`, `knock_*`, `lure_dist_max` |

## 8. Using the skills

```python
import skills.combat as combat            # registers the skills in skills.base's registry
table = combat.load_params()               # reads game-packs/mgs1/combat-params.json (file I/O, once)
skills = combat.build_skills(table)        # {name: instance}
sel = combat.engage_selector(ctx, table, skills)   # Selection(skill, reason, target_id, ranking)
if sel.skill:
    sk = skills[sel.skill]; sk.set_target(sel.target_id); sk.on_enter(ctx)   # set_target is required: the skill's own pick can differ from the selector's nearest guard
    move = sk.step(ctx)                    # one bounded Move per frame; "done" ends the skill
```

Naming note: the skill ids and params avoid the game's weapon names; weapons are addressed by slot (`weapon_slots`) into `world_state.WEAPON_NAMES`, which holds the in-game strings.

Known gaps (nothing here is a live finding): equipping a weapon is not a skill yet (needs the weapon menu, NOT IMPLEMENTED), so `pistol_shot`, `hold_up` need a weapon already equipped and `grab_hold` / `throw` need none; walls are unknown to the planner (a blocked path ends in `blocked`); other guards without a readable yaw are not avoided; the wall status bit is named `caution` in `world_state.py` and `wall` in the research notes; the guard "down" state is not read (a knocked-down guard is only recognised through life 0, absence from the guard list, or the skill's own combo count); shot and reload animation durations are not in the code.
