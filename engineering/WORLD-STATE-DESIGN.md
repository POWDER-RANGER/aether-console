# World state: guards, inventory, doors, items, stance, status flags

Status of this document: design plus field catalogue for the read-only world layer. Everything here was produced offline.
Tests are SYNTHETIC (a fake memory image); they show the decoder is defensive, not that any offset is right. Nothing
in this file was exercised against the running game by this work; the evidence labels below are inherited from the
memory notes (live reads on 2026-12-11 by an earlier session) and from reading the public decompilation. The way to
promote a label is the experiment listed with each field (section 6).

Evidence labels used: VERIFIED, PARTIALLY VERIFIED, UNVERIFIED, FAILED, BLOCKED, NOT IMPLEMENTED. Proposed thresholds are
NOT FROZEN until the owner approves them.

## 1. Files

| file | role |
|---|---|
| `agent-eval/live/world_state.py` | frozen dataclasses (`Enemy`, `Door`, `FloorItem`, `Inventory`, `WorldState`) and geometry helpers; pure |
| `agent-eval/live/world_reader.py` | `WorldReader(reader, profile).read() -> WorldState`; profile loader/validator; read-only live opener |
| `agent-eval/live/world_probe.py` | read-only command-line probe, one decoded line per second |
| `game-packs/mgs1/world-profile.json` | addresses, formats, valid ranges and one evidence label per field |
| `tests/agent_eval/test_world_state.py`, `test_world_reader.py` | SYNTHETIC tests |

Nothing in this layer writes game memory, sends a key or mouse event, reads a clock on its own, apart from `time.perf_counter` timing the read itself for `report.ms` (the clock is a constructor
argument, default `time.monotonic`), or touches a file other than the profile. The live handle is opened by
`memtap.ProcessReader`, which requests only PROCESS_QUERY_INFORMATION | PROCESS_VM_READ; `ReadOnlyReader` wraps it so there
is no write method to call. The profile is pinned to one executable hash, like `telemetry-profile.json`.

## 2. Conventions

* Position: int16 x, y, z; x and z horizontal, y height. Screen axes: UP = -z, DOWN = +z, LEFT = -x, RIGHT = +x.
* Yaw: int16, 4096 per turn; yaw 0 faces +z, yaw 1024 faces +x (measured, memory notes section 3).
* `bearing_deg(a, b)`: degrees [0, 360), 0 = +z, 90 = +x. `angle_diff_deg(a, b)`: a - b wrapped to (-180, 180].
  `facing_error_deg(player_yaw, bearing)`: positive = target is clockwise of the facing (turn in the direction yaw grows).
* `Enemy.dist` / `bearing` are computed by us from positions (horizontal plane), not taken from the guard's own
  `sn_dis` (which tracks within 1 to 3 percent, PARTIALLY VERIFIED). `sn_dis`/`sn_dir` are kept as cross-check extras.
* Unreadable or out-of-range field -> `None`; unreadable actor position -> actor dropped; nothing raises.

## 3. Public API

```
world_state.Enemy(id, x, y, z, yaw, alert, life, dist, bearing, kind, source, sn_dis, sn_dir, act_status, vision_len)
world_state.Inventory(weapon, ammo, magazine, mag_capacity, item, items, card_level, stance, status, weapon_id, item_id,
                      ammo_all, ammo_max, items_zero)
world_state.WorldState(t, stage, player_xyz, player_yaw, life, max_life, alert, o2, inventory, enemies, doors, items)
world_state.Door(id, x, y, z, state, area_mask, g_param, proc_hash, card_level, dist, source)
world_state.FloorItem(id, x, y, z, state, type, item_id, num, name, dist, source)
world_state.dist2d(a, b); bearing_deg(a, b); angle_diff_deg(a, b); facing_error_deg(player_yaw, bearing)
world_state.yaw_to_deg(yaw); deg_to_yaw(deg); enemy_facing_error_deg(enemy, player_xyz); sort_by_dist(objs)
WorldState.nearest_enemy(max_dist=None); .guards(); .enemy_by_id(id); .facing_error(enemy); Inventory.spare, .owns(name), .count(name)
world_reader.WorldReader(reader, profile, clock=time.monotonic).read() -> WorldState   # never raises
world_reader.WorldReader.report -> ReadReport (nodes, cycles, bad_pointers, bad_names, cap_hits, duplicates, torn, ms, by_file ...)
world_reader.load_world_profile(path, exe_path=None, exe_hash=None); validate_profile(p); field_evidence(p)
world_reader.open_for_pid(pid, profile_path); open_for_window(hwnd, profile_path)  # -> (WorldReader, closer)
```

Fields of `Inventory`: `weapon`/`item` are names (`None` = nothing equipped), `ammo` is the total for the equipped weapon
(it includes the rounds in the magazine; spare = ammo - magazine), `magazine`/`mag_capacity` are filled only while weapon id
`mag_weapon_id` (0, the first weapon) is equipped, because that is the only weapon whose magazine address was seen live.
`items` maps owned item name -> count (count >= 1); `items_zero` lists items read as exactly 0 (meaning UNVERIFIED);
`card_level` is items[Card] with not-owned (-1) mapped to 0. `stance` 0/1/2 = stand/crouch/prone. `status` is the raw player
status word; `Inventory.flags` names the known bits.

## 4. How the actors are found

The game keeps 9 actor lists in a static array at 0x6BFC78 (stride 0x44). Each list has a start node (`next` at +4) and an
end node at +0x20. A node is 0x20 bytes: prev, next, act, die, free, filename pointer (+0x14), runtime, count. Walk `next`
from the start until the end node. The actor's source file name identifies its type (`watcher.c` guard, `door.c`,
`item.c`; names are matched case-insensitively by base name). Label: VERIFIED method (memory notes section 4).

Defences, all covered by SYNTHETIC tests:

* every pointer must be inside `ptr_range` (0x10000..0x7FFF0000) and 4-byte aligned, else the list walk stops (`bad_pointers`);
* every node address is remembered: a revisit inside one walk is a cycle (`cycles`), an address already taken by an earlier
  list is a duplicate (`duplicates`); either stops that list;
* caps: `max_per_list` 512 and `max_total` 1024 nodes per read (`cap_hits`), so a corrupted list cannot stall the loop;
* a node whose `prev` does not point back at the node we came from is re-read once (a torn read, `torn` / `link_mismatch`);
* the player position and each actor position are read twice and a disagreement is settled by a third read (`torn`);
* the filename pointer must lead to printable ASCII of length 2..63, else the actor is skipped (`bad_names`);
* a read that fails (unmapped page, process gone) is `None`, never an exception; a reader that raises is treated as unreadable;
* `read()` itself is wrapped, so an internal bug yields an empty `WorldState` and a note in `report.notes`, not a crash.

Actor addresses are heap addresses and change on every stage load or continue; the walk is repeated on every `read()`.
`Enemy.id` is therefore the actor address and is only stable within one stage load. Cost: about 0.3 ms per read on the
synthetic image of 7 nodes; live cost is UNVERIFIED (run the probe and read `ms`).

## 5. Field catalogue

Addresses are absolute virtual addresses of the stock executable (module base 0x400000). Source of each label: the memory
notes (the out-of-repo knowledge notes `memory_notes.md` and `memory_fields.json`) and the offline enemy research. The
label shown is the one stored in `world-profile.json`; `field_evidence(profile)` returns the same table.

### 5.1 Globals

| field | address | fmt | valid range | evidence |
|---|---|---|---|---|
| `stage` | 0x7227DC | `4s` |  | VERIFIED |
| `pos` | 0x9942B0 | `3h` |  | VERIFIED |
| `life` | 0x78E7F6 | `H` | [0, 4096] | VERIFIED |
| `max_life` | 0x78E7F8 | `H` | [0, 4096] | VERIFIED |
| `alert` | 0x995330 | `i` | [0, 3] | VERIFIED |
| `o2` | 0x995348 | `H` | [0, 2048] | PARTIALLY VERIFIED |
| `status` | 0x9942A8 | `I` |  | VERIFIED |
| `control_ptr` | 0x99534C | `I` |  | VERIFIED |
| `weapon` | 0x78E7FC | `h` | [-1, 9] | VERIFIED |
| `item` | 0x78E7FE | `h` | [-1, 23] | VERIFIED |
| `stance` | 0x78E800 | `h` | [0, 2] | PARTIALLY VERIFIED |
| `ammo` | 0x78E802 | `10h` | [-1, 999] | PARTIALLY VERIFIED |
| `ammo_max` | 0x78E816 | `10h` | [-1, 999] | PARTIALLY VERIFIED |
| `items` | 0x78E82A | `24h` | [-1, 99] | VERIFIED |
| `magazine` | 0x995368 | `h` | [0, 100] | VERIFIED |
| `mag_capacity` | 0x995320 | `h` | [0, 100] | VERIFIED |

Notes: `stance` is PARTIALLY VERIFIED: the notes record only values 0 and 2 seen in a log, and 1 (crouch) has no recorded reproduction until experiment E2 is run. `o2` is PARTIALLY VERIFIED: the notes only say the address was given; the range [0, 2048] has no source. `ammo` index = weapon id (0 first weapon, 1 automatic
rifle, 2 grenade, 3 to 9 the remaining launchers, mines, C4, stun, chaff, sniper rifle; see `WEAPON_NAMES`); slot 0 total was
VERIFIED, the other slots PARTIALLY. `items` index = item id (see `ITEM_NAMES`); counts verified against the inventory
screen, the Suppressor slot reading 0 is UNVERIFIED (owned-and-empty or absent). `alert` is the global mode: 0 clear,
1 jamming, 2 evasion, 3 alert. `status` bits (`STATUS_BITS`): 0x1 first person, 0x10 moving, 0x800 attacking were seen
live; 0x20 crouch, 0x40 ground and 0x10000 wall/caution are UNVERIFIED.

### 5.2 Player yaw

| `player_yaw` | *(control_ptr)+0xA | `h` | [-8192, 8192] | VERIFIED |

`control_ptr` points at the player control block, which starts with the position (x, y, z) and holds the yaw at +0xA.
The reader checks that the first 6 bytes of that block match `pos` (tolerance 1200 units, configurable as `pos_tolerance`; the two are read microseconds apart); a pointer that fails the check is stale (it changes on respawn) and yaw is `None` (`player_yaw.stale_pointer`). With no readable `pos` there is nothing to check against, so yaw is also `None` (`player_yaw.no_position_check`).

### 5.3 Guard layout `watcher` (the main guard family; used in every stage seen so far)

| field | offset | fmt | valid range | evidence |
|---|---|---|---|---|
| `pos` | 0x20 | `3h` |  | VERIFIED |
| `yaw` | 0x2A | `h` | [-8192, 8192] | VERIFIED |
| `sn_dis` | 0xC24 | `i` | [0, 200000] | PARTIALLY VERIFIED |
| `sn_dir` | 0xC28 | `i` | [-8192, 8192] | VERIFIED |
| `alert` | 0xB98 | `i` | [0, 255] | PARTIALLY VERIFIED |
| `act_status` | 0xB70 | `i` | [0, 65535] | UNVERIFIED |
| `vision_len` | 0xB90 | `h` | [0, 30000] | PARTIALLY VERIFIED |
| `target_ptr` | 0x900 | `I` |  | UNVERIFIED |
| `life` | *(actor+0x900)+0x26 | `h` | [0, 4096] | UNVERIFIED |

`life` follows the pointer at +0x900 to a target block whose vital value sits at +0x26 (decompilation only). The earlier
guesses +0xB82, +0x92A and +0x972 are untested: the log has no guard hit, so nothing was ruled out. +0x900 -> +0x26 comes
from the decompilation only (UNVERIFIED); the notes list the target at +0x904/+0x94C instead. E5 must raw-diff all of these. `Enemy.life` is `None` unless
the pointer is valid and the value is in range. `alert` is the guard's own counter 0..255 (decompilation: +1 per frame in full
sight, -1 in the fringe, -4 unseen, 255 = alerted); it was seen going 0 -> 3 -> 10, 8, 2 -> 255 -> countdown live, exact
semantics PARTIALLY VERIFIED.

### 5.4 Guard layout `zako` (second family; stages that use it are UNKNOWN to the live notes)

| field | offset | fmt | valid range | evidence |
|---|---|---|---|---|
| `pos` | 0x20 | `3h` |  | UNVERIFIED |
| `yaw` | 0x2A | `h` | [-8192, 8192] | UNVERIFIED |
| `sn_dis` | 0xC2C | `i` | [0, 200000] | UNVERIFIED |
| `sn_dir` | 0xC30 | `i` | [-8192, 8192] | UNVERIFIED |
| `act_status` | 0xB6C | `i` | [0, 65535] | UNVERIFIED |
| `life` | 0xB7E | `h` | [0, 4096] | UNVERIFIED |

Matched by file-name prefix `zako`. Every field is UNVERIFIED: the decompilation differs from the main family by a few words
and no live read has seen one. Disable the kind in the profile (`"enabled": false`) if it ever produces garbage.

### 5.5 Door layout

| field | offset | fmt | valid range | evidence |
|---|---|---|---|---|
| `pos` | 0x20 | `3h` |  | VERIFIED |
| `area_mask` | 0xE0 | `H` |  | PARTIALLY VERIFIED |
| `state` | 0xE2 | `h` |  | UNVERIFIED |
| `g_param` | 0xF4 | `h` |  | UNVERIFIED |
| `proc_hash` | 0x100 | `H` |  | VERIFIED |

The required card level is NOT in the door actor (decompilation: the check is in the stage script, keyed by the procedure
hash at +0x100). `Door.card_level` is therefore `None` unless `door_card_levels.levels` holds an entry keyed
`"<stage>:<proc_hash as 0x..>"` (empty today, label NOT IMPLEMENTED). The `area_mask` values 1, 3, 5, 9 were seen in one stage;
`state` (open/closed/locked) has never been correlated with a visible door and stays UNVERIFIED.

### 5.6 Floor item layout

| field | offset | fmt | valid range | evidence |
|---|---|---|---|---|
| `pos` | 0x20 | `3h` |  | VERIFIED |
| `state` | 0x112 | `B` |  | VERIFIED |
| `type` | 0x113 | `B` | [0, 2] | VERIFIED |
| `item_id` | 0x114 | `h` | [0, 23] | VERIFIED |
| `num` | 0x116 | `h` | [0, 999] | VERIFIED |

`type` 0 = item (index into `ITEM_NAMES`), 1 = weapon, 2 = ammo (index into `WEAPON_NAMES`); `num` is the quantity. One stage
was parsed live and its message strings matched the ids. Whether a picked-up item's actor disappears or only changes `state`
is UNVERIFIED (experiment E7).

## 6. How to verify each field live (exact experiments)

All experiments use the read-only probe and need a human (or a separate runner) playing; the probe sends nothing. Run
`PYTHONPATH=src python agent-eval/live/world_probe.py --json --log <evidence-dir>/probe/<run>.jsonl --raw 3200`
(the log must be outside the repository; `--raw N` adds N raw bytes of the nearest guard so offsets can be re-derived), or
without `--json` for the one-line text view. `--actors` prints a census of actor source file names and exits. To promote a
field edit its `evidence` in `world-profile.json` with the date and the run id in the profile's `evidence` text, and keep the
raw log as evidence.

| id | fields | experiment | pass criterion | promotes |
|---|---|---|---|---|
| E1 | all VERIFIED globals, `status` | stand still, walk, run, aim, fire one round, log 60 s | `pos` tracks movement; bit 0x10 matches movement; 0x800 only on shot frames; `magazine` and `ammo` fall together | keeps VERIFIED |
| E2 | `stance`, status 0x20 and 0x40 | stand, crouch, crawl, stand, 5 s each | `stance` reads 0, 1, 2, 0 exactly while the character is in that pose; note which status bits flip | `stance` (prone value), 0x20, 0x40 |
| E3 | status 0x10000 | press against a wall and lean | bit set only while on the wall | status 0x10000 |
| E4 | `ammo`, `ammo_max`, `items_zero` | open the weapon and item menus, photograph each, probe once each | every number on screen equals the decoded value; record what the Suppressor slot 0 means by equipping it | `ammo`, `ammo_max`, the Suppressor note |
| E5 | `watcher.life` (`target_ptr`) | log with `--raw 3200` while shooting one guard (non-lethal then lethal), then while punching one | `life` falls on hits, reaches 0 or a fixed value at knock-out, and the raw diff shows no other word moving with it | `watcher.life`, `watcher.target_ptr` |
| E6 | `watcher.alert`, `act_status`, `vision_len` | stand in view of a guard from outside the vision range, then inside it, then break line of sight; log 30 s | `alert` rises while seen, falls while unseen; `act_status` changes with patrol, alert and knock-out states; `vision_len` is constant per guard | `alert`, `act_status`, `vision_len` |
| E7 | door `state`, item actors | open a door, close it, pick up an item | `state` changes with the door; the item actor disappears or `state` flips | door `state`, item `state` |
| E8 | door `area_mask`, `g_param`, `door_card_levels` | stand at each door of one stage with a known card level and see which open | fill `levels` as `stage:0xHASH -> level`; a door that opens at level N gets N | `door_card_levels` |
| E9 | `zako.*` | find a stage whose `--actors` census shows a `zako*.c` file; log one | positions/yaw track a visible guard; life and status change when hit | `zako.*` |
| E10 | alert mode timing | log `alert` at 20 Hz through an alert -> evasion -> clear cycle | evasion lasts about 300 ticks (decompilation, UNVERIFIED); record the real duration | a timing note, not a field |
| E11 | walk health | run the probe 10 minutes across stage changes and a continue | `report.cycles` and `bad_pointers` stay 0, `ms` stays small, no exception, ids change on stage load | nothing; records the live cost |

A field is promoted only after the experiment passes in a recorded run (raw log kept outside the repository). One clean run
earns PARTIALLY VERIFIED; the label VERIFIED follows the repository rule (reproduction plus the matching screen or state
evidence).

## 7. What the offline enemy research adds (all UNVERIFIED, read from the decompilation)

Kept here so skills know what the numbers mean; none of it is read from memory by this layer and none is a measured fact.

* Vision (main family): range gate = eye length + 2000 (the live read of `vision_len` was 5000, so the stage overrides the
  default), vertical difference <= 2000, half-angle 512 units (45 degrees), skipped inside 500 units, then line-of-sight
  checks. Stance does not matter. Stealth item, ducts and hidden zones defeat it. `enemy_facing_error_deg(enemy, player)`
  reports the angle to the cone centre only; range and line of sight are not checked.
* Alert counter: +1 per frame in full sight, -1 in the fringe, -4 unseen, clamp 0..255; global mode goes clear -> alert when a
  guard reaches 255, alert -> evasion when the counter returns to 0, evasion -> clear after about 300 ticks.
* Hearing: suppressed shot about 1500 units, unsuppressed about 8000, footsteps only by the nearest guard; crawling is silent.
* Guards evaluate vision one at a time (time-sliced), so alert changes in steps, not every frame.

These are inputs for skills (e.g. approach from outside a guard's 45 degree cone) and each should be tested live before a
skill relies on it.

## 8. Not implemented / known gaps

* Camera, searchlight, IR beam and mine actors are not decoded (NOT IMPLEMENTED); only guards, doors and floor items are.
* Door lock state and door card level (NOT IMPLEMENTED beyond the empty table).
* The target-block table (`GM_TargetDatas`) address on the PC build is unknown; guards are found only through the actor lists.
* Stages with no guard actor in the link map (the notes list several) are unknown.
* The decoder has run only on SYNTHETIC memory. No live run of `world_probe.py` exists yet: live cost, live bad-pointer rates
  and the behaviour across stage loads are UNVERIFIED.
