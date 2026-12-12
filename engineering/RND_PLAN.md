# Staged R&D plan: Dock to Heliport

Written 2026-12-11 after the owner cancelled the automated R&D runs. Nothing in this plan runs on its own.
Each stage starts only after Curtis says yes to it in chat, runs attended on the MSI, and ends at its cap whether it
passed or not. A stage that fails is reported and fixed before it runs again. The next stage waits for a pass.

Evidence labels: VERIFIED, PARTIALLY VERIFIED, UNVERIFIED, FAILED, BLOCKED, NOT IMPLEMENTED. Every cap and pass check
below is a proposal until Curtis approves the stage.

## Stages at a glance

1. World-state reader: read-only readings match what is on screen while Curtis plays.
2. Typed console commands: each command is acknowledged and visibly changes what the bot does.
3. Start points: back up saves, then save and reload a Dock start that comes back to the same spot.
4. Single skills: each skill does its one job from a fixed start point.
5. Dock sections: the bot clears one stretch of the Dock at a time without an alert.
6. Full Dock to Heliport: one brain combo reaches a playable Heliport, then the combos are compared.

## Rules for every stage

- One attended Claude session per stage on the MSI. No background workflows that fan out to many agents, and no
  unattended or scheduled runs.
- Before a stage: Curtis approves the stage, its cap, and the start point. Before any stage that touches saves: the
  `SavedGames` folder is copied to a dated backup outside the repo.
- During a stage: the shared stop file, the focus guard and the time cap stay on. Every attempt is recorded to the
  Aether-runs folder and writes a run record (outside the repo).
- After a stage: one short report with pass or fail, the attempts used, what the recording showed, and the evidence
  labels that changed. STATUS.md gets the result.
- A stage ends at its cap even when it is close. Two game overs in one attempt end that attempt.

## Stage 1: world-state reader matches the screen

- Goal: the read-only world reader returns readings that match what is on screen.
- Uses: `world_reader.py`, `world_probe.py`, `game-packs/mgs1/world-profile.json`, `telemetry.py` (WORLD-STATE-DESIGN.md).
  No input is sent: Curtis plays by hand.
- Pass, checked against the recording: position changes when the player moves and holds still when he stops; stance
  reads 0 standing and 1 crouched on each change; oxygen falls in the flooded pipe and refills on surfacing; alert mode
  reads 3 when a guard spots the player and returns to 0 after evasion; guard count and rough positions agree with the
  radar. Fields that match are promoted in `world-profile.json`; fields that do not are marked FAILED.
- Cap: one session, 30 minutes of play.
- Curtis approves: running the read-only probe while he plays (it reads game memory and sends nothing).

## Stage 2: typed console commands

- Goal: commands typed in the console's context box reach the bot and change what it does.
- Uses: `directives.py`, `botlink.py`, `agent_runner.py`, `scripts/ranger_console.py` (Take Control and Hand Back).
- Pass: in short runs from the Dock spawn, `sneak`, `run`, `wait 2`, `avoid left`, `pause`, `go` and `stop` are each
  acknowledged in the console and seen in the recording within about 1 second; `stop` releases every key; Take Control
  hands the game to Curtis and Hand Back returns it without a stray key.
- Cap: 3 runs of at most 2 minutes each, 15 minutes in all.
- Curtis approves: the bot sending input in these short runs.

## Stage 3: start points

- Goal: a repeatable Dock start that later stages can return to.
- Uses: `save_ops.py`, `save_ops_live.py`, `menu_state.py`, `start_points.py` (SAVE-OPS.md). The live driver has never
  run; menu recognition is PARTIALLY VERIFIED.
- Pass: after the backup, the driver saves one new named save (never an overwrite), quits, loads it, and the position
  read after loading is within 500 units of the position read before saving. The pause menu, save list and load list
  are each recognised on real frames.
- Cap: 3 tries, 20 minutes.
- Curtis approves: the backup location, the save name, and the driver opening the pause menu.

## Stage 4: single skills

- Goal: each skill does its one job from the stage 3 start point.
- Uses: the skill library (SKILLS-CATALOG.md, STEALTH-SKILLS.md, COMBAT-SKILLS.md), `brain_runner.py`, the stance
  read from fefbd26. Suggested order: `crawl_low` and `water_surface` (the pipe), `goto_point`, `avoid_vision_cone`,
  `skip_codec`, `knock_wall`, then the takedown on the sneezing guard.
- Pass per skill, from the run log and recording: the pipe is crossed with oxygen never at zero; `goto_point` ends within
  500 units of its point; `avoid_vision_cone` passes a guard with no alert; `skip_codec` returns to play within
  5 seconds; `knock_wall` turns the nearest guard toward the knock.
- Cap: 3 attempts per skill, 45 minutes per session.
- Curtis approves: which skills that session tests.

## Stage 5: Dock sections

- Goal: the bot clears the Dock one stretch at a time, with patrol timing.
- Uses: stages 1 to 4, the trail navigator with its height awareness (NAV-FINDINGS.md), the learned Dock directives.
  Sections: spawn through the pipe to the first dry landing; landing past the patrol to the crate corner; crate corner
  to the lift.
- Pass: each section ends at its marked point with no alert in 2 of 3 attempts.
- Cap: 3 attempts per section, 45 minutes per session.
- Curtis approves: each section before it runs.

## Stage 6: full Dock to Heliport, then compare brains

- Goal: one brain combo reaches a playable Heliport.
- Uses: everything above, `game-packs/mgs1/brain-combos.json`, `compare.py`. Start with `rule_only`.
- Pass: the stage id changes from the Dock to the Heliport and the recording shows the player moving there, checked by
  Curtis. No clear is counted on telemetry alone. After one pass, `compare.py` runs the other combos with the same cap.
- Cap: 5 attempts per combo, 1 hour per session.
- Curtis approves: the combo list and any model it loads.

## What these stages do not cover yet

Lift detectors and the lift trigger conflict (timer or panel) are settled inside stage 5 or 6 from what the recordings
show. The practice save with stealth camouflage stays a separate baseline and never counts as a clean run. Mapping
items, routes and triggers for later areas (the owner's request of 2026-12-11) waits until stage 6 passes.
