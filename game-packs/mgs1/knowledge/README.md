# Knowledge pack for profile mgs1

Machine-readable stage graph, doors, items, story route and combat facts for the stock PC build, with a validating loader in `agent-eval/live/knowledge.py`. The pack is data only. It is read by skills and brains and never sends input.

## Evidence policy

Labels used: VERIFIED, PARTIALLY VERIFIED, UNVERIFIED (and FAILED, BLOCKED, NOT IMPLEMENTED, none currently used). Every record in every file carries an `evidence` field.

- VERIFIED is used only for things seen in the live game. Today that is: the five stage ids `s00a`, `s01a`, `s02c`, `s04a`, `s04c` (stage strings read live and matched to the overlay table), the card item slot, and a few memory-slot mappings (see `items.json`).
- PARTIALLY VERIFIED: seen in recorder logs of human runs or checked against a live read, but not fully pinned down (other stage ids seen in the logs, the maximum ammo after the first boss, the guard vision length, run speed).
- UNVERIFIED: read from walkthroughs, the community decompilation of the console build, and the official manual. This is nearly everything: door card levels, item locations, the route, boss tactics, codec frequencies.

The walkthroughs describe the console release. PC differences are unconfirmed. Where sources disagree the record keeps the best estimate and lists the alternative (`card_level_alternatives`, or `route.json` `contradictions`).

All names of the commercial game, its characters and its weapons are replaced by generic roles ("the first boss", "the engineer ally", "the pistol"). A test fails if any appear.

## Files

| File | Schema id | Contents |
|---|---|---|
| `stages.json` | `aether.knowledge.stages.v1` | 72 stage ids with kind (`play`, `cutscene`, `variant`, `overlay_red`), area, parent (variant -> root), directed `exits` with `requires`, and `hazards` |
| `doors.json` | `aether.knowledge.doors.v1` | `card_mechanic`, `card_sources` (levels 1..7: who gives it, where, which event), `doors` (card level, access, items behind) |
| `items.json` | `aether.knowledge.items.v1` | weapons and items with their memory slot and every known `locations` entry (stage ids, door id, quantity, requirement) |
| `route.json` | `aether.knowledge.route.v1` | `events`, `bosses`, `codec` contacts, `stage_implied_events`, ordered `legs`, `contradictions` |
| `combat-facts.json` | `aether.knowledge.combat_facts.v1` | distances, hearing and sight numbers, speeds, attack options, maximum ammo by progress |

### Requirements (`requires`)

An exit or an item location may require: `card_level` (int 1..7, the equipped card must be at least this level), `item` (item id), `any_item` (list, one is enough), `event` (route event id).

### Route legs

Each leg is an ordered stage-id path with its objective. Consecutive stages are exits of `stages.json` and the loader walks the whole route to prove that every exit requirement is met by earlier legs (card level from `card_sources`, items from `pickups`, events from `completes`). Legs flagged `backtrack` are forced returns (the sniper rifle trip and the three laptop trips).

## Memory slots

`items.json` `memory` gives `{kind, index}` as in the memory notes: weapon index 0 pistol, 1 assault rifle, 2 grenade, 3 remote missile, 4 anti-air missile, 5 claymore, 6 C4, 7 stun grenade, 8 chaff grenade, 9 sniper rifle; item index 0..23 (17 is the card, its value is the card level).

## Loader API

```python
from knowledge import load_knowledge, next_objective, doors_requiring, items_in, route_after

k = load_knowledge()  # validated, cached
next_objective("s04a", {"card_level": 2, "items": ["w_c4"]})
doors_requiring(5)  # doors whose estimated level is 5
items_in("s04a")  # item placements in the armory
route_after("s05a")  # legs after the first leg containing the stage
```

`next_objective` infers progress from what memory can show (card level, held items, the stage id) because story events are not readable. For a None, empty or unknown stage id it returns an Objective with `unknown_stage=True` (empty `leg_id`, no `next_stage`) instead of sending the caller back to the start. `Inventory.coerce` is strict (string `items`, non-numeric counts and bool/float levels raise TypeError), `validate_pack` reports malformed containers as problems instead of raising, and the loaded maps are read-only views. Known limit: the three laptop trips in the underground base look identical from stage, card and items, so the loader reports the first of them. Treat the result as advice and confirm with live telemetry.

## Open issues (UNVERIFIED unless noted)

- Per-door card levels for most doors come from one or two walkthroughs; several conflict (thermal goggles room, suppressor room, camera room, box C room).
- Which stage id hosts the cell after the torture (`s03b`, `s03c` or `s03d`) and the heavy gunner arena (`s15a` or `s15c`).
- Whether the PC build keeps console behaviour for the psychic boss, the disc change and the pause-menu save.
- The meaning of the `_RED` overlay suffix (`overlay_red` stages are kept out of the story graph).
- Evidence for the first stage ids: one earlier note named a holding-cell stage as seen live; the recorded memory notes list `s04c` (armory south) instead, so this pack uses `s04c` as VERIFIED. `s03a` appears in recorder logs (PARTIALLY VERIFIED).

## Tests

`tests/agent_eval/test_knowledge.py` validates the shipped data and proves the validator rejects corrupt copies. Those corrupt-data cases are SYNTHETIC. Run with `PYTHONPATH=src python -m pytest tests/agent_eval/test_knowledge.py`.
