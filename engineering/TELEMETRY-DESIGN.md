# Read-only game-state telemetry for the Dock agent (design, 2026-12-10)

Status: PARTIALLY VERIFIED. All four fields were checked against a recorded human run on the stock copy (2026-12-10, ~70 min,
50k samples; recording kept outside the repository). Numeric thresholds in this note are proposals, NOT FROZEN.

## Why

A diagnosis of eight live attempts (2026-12-10) found the Dock agent was ended by its own stop rules after guards saw it,
and that it navigates from narration with no idea where it is or how hunted it is. The screen is a poor source for both:
the radar is replaced by a red panel during an alert, cones flicker, and the route has no position check. The game
already holds exact answers in memory. Reading them (never writing) replaces guesses with facts.

## Decision (owner, 2026-12-10)

Read process memory of the standalone game, read-only (`PROCESS_QUERY_INFORMATION | PROCESS_VM_READ`, nothing else).
This relaxes the earlier "screen-only observer" rule for the **observer**; it does not touch the controller path. The
Governor remains the only controller-output authority, and nothing here writes to the game, injects code or sends
input. The agent is a driver of the same keys as before.

## Architecture

    game process --ReadProcessMemory--> memtap.ProcessReader --> telemetry.Telemetry --> GameState
    screen frame --> agent_core.perceive --> WorldState --telemetry_fuse.fuse(GameState)--> WorldState --> Agent

- `memtap.py`: `ProcessReader` (read-only handle, module base, region listing) and a SYNTHETIC `BytesReader` for tests.
- `memscan.py`: discovery only. Snapshot-and-diff scanning used to *find* addresses; never run during an attempt.
- `telemetry.py`: decodes a **profile** (`game-packs/mgs1/telemetry-profile.json`) into `GameState`. A profile names the
  SHA-256 of the exact executable; a different build is refused. Every field has a type and a range; an unreadable or
  out-of-range field becomes `None`, never a guess, and is counted for the run record.
- `telemetry_fuse.py`: pure merge. The screen keeps authority over cutscenes, Codec, black and Continue. The game state
  wins on hunted state: alert byte 3 = `alert`, 2 = `evasion`, 0 while the screen said alert/evasion = `play`.
- `agent_loop.Loop(telemetry=...)` calls it once per step and logs `tele`, `tele_note` and every stage-name change.
- `agent_runner` opens it per window, hash-checks the executable, and also polls the alert byte during every 50 ms hold
  check, so an alert releases a hold at once. `--no-telemetry` runs screen-only.

## Fields

| field | where (absolute VA, module base 0x400000) | evidence |
|---|---|---|
| stage name (4 chars) | 0x7227DC | VERIFIED live (reads the Dock stage name) |
| position x, y, z (int16 each) | 0x9942B0 | VERIFIED live: moves with Left/Right and settles on release |
| life, max life (uint16) | 0x78E7F6, 0x78E7F8 | VERIFIED in the human run: drops on damage, 0 on death, 64 after continue |
| enemy status 0 clear, 1 jamming, 2 evasion, 3 alert | 0x995330 | VERIFIED in the human run: 0->3 on alert, 3->2 evasion, ->0 clear (22 alert episodes); jamming not seen |

Leads came from public reverse-engineering notes for the same executable family; they were only leads and each address
above was re-checked live against this exact build. Facing (a 4096-per-turn angle) lives in the control struct reached
through the pointer at 0x99534C; not used yet.

## What the human run showed (measured)

- Running covers about 3000-3500 world units per second; 58 position jumps over 1500 units inside one stage are doors or cutscenes.
- Alerts lasted 12-73 s (usually 20-30 s) from alert to clear. Life reads 0 at death and 64 on continue.
- The stage name sequence was d01a, s01a (the Heliport, reached right after the elevator), s02a, s03a, s16a, s03d, s03b, s03a, s04a, s04b.

## Agent changes that use it (first pass)

1. Exact alert state replaces the red-panel classifier (the false "codec"/"alert" reads and the blind-dither trigger).
2. Cone hysteresis: a cone seen on any of the last 3 radar frames still counts (cones flicker; one empty frame used to
   cancel a "lane watched" retreat).
3. Takedown steps are off by default (`--takedown` re-enables): they walked toward an armed guard.
4. A step counts as "moved" from real displacement (30+ world units, not a teleport) instead of whole-frame pixel change,
   which rain, radar sweeps and moving guards triggered falsely.
5. Stage-name changes are logged, so a real scene transition is a recorded fact, not a pixel guess. A transition is
   still only a *candidate*; a person confirms a playable Heliport from the recording.

## Not done yet (honest list)

- Guard positions and facing (not found for this build), so no true line-of-sight prediction.
- Position-based progress along the route and a collision map; the route is still the narration-derived step list.
- Jamming (value 1) and other difficulty levels or save slots.
- A human waypoint trail for the Dock stage itself (the recorded run started after it).
- Overlay / prediction display.

## Risks

- Addresses are build-specific: the hash gate refuses other executables instead of reading garbage.
- Memory reads race the game's 30 Hz tick: reads are validated and the screen remains the fallback.
- If any later version needed more than read access, it would need a new owner decision.

## Evidence rules

Runs are labelled by what the recording shows. Telemetry makes the log richer; it does not decide a clear. A run counts
only at a visibly playable Heliport confirmed from the recording. Tests of this layer are SYNTHETIC.
