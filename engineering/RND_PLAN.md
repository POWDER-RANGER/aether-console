# R&D plan: one milestone, in the owner's order

Dictated by the owner on 2026-12-11, after the automated R&D runs were cancelled. The stages and their order are his.
Each stage gets a pass check, a cap, and what the owner approves before it starts. Nothing in this plan runs on its
own: every stage runs attended on the MSI, only after the owner says yes to it, and ends at its cap whether it passed
or not. A failed stage is reported and fixed before it runs again.

Update 2026-12-12 (owner, on the call): the human calibration pass is no longer required. Public sources and the
recorded human run of 2026-12-10 already give the map and the patrol shape, so learning stays on recognise and decide
instead of re-proving the game. The PC build is treated as the same game as the original for layout, guard routes and
timings. The next MSI deliverable is a repeatable autonomous Dock-to-Heliport clear that uses one shared map and patrol
model, under every locked rule below. The first autonomous run also confirms that model and fills in the guard routes
from its own logs.

Update 2026-12-12, later (owner, on the call): the gates assumed perception the bot does not have yet ("you are giving
something a gate that has no idea what the gate is"). So perception comes first. Every fact a gate reads now has a
recognizer, a labelled test set built from public gameplay footage, and an accuracy bar; a gate may use only facts
whose recognizer met its bar, and any fact below the bar hands control to the owner live instead of failing silently
or guessing. A learning loop sits on top of the scripted baseline so the bot improves from its own attempts between
sessions. The baseline itself does not change: Æther's own scripted Dock route under the locked rules. Other game
bots are listed at the end as reference only. The runner changes are paused until perception says which gates can
run.

Evidence labels: VERIFIED, PARTIALLY VERIFIED, UNVERIFIED, FAILED, BLOCKED, NOT IMPLEMENTED. Caps and pass checks are
proposals until the owner approves the stage they belong to.

## The milestone

The standalone GOG build, on Normal difficulty, reaches the first playable Heliport frame from a repeatable Dock
start, without glitches.

## Benchmark (the owner's definition, used in stages 4 to 6)

- Same checkpoint for every version, on runs it has not seen.
- Score, in this order: visibly playable Heliport success first; then alerts; then recovery time.
- A success counts only when the recording shows the player character moving in the Heliport. Telemetry alone never
  counts as a clear.

## Stages at a glance

1. The scripted baseline: from a confirmed Dock spawn, through the pipe and on to the lift, every step checked frame by
   frame before the next input.
2. Record human demonstrations of the lift: approach, boarding and departure. Replaced on 2026-12-12 by the shared model
   (lift facts from public sources) and the first autonomous run's own recording of the lift.
3. Log what Æther sent separately from what the player character actually did.
4. Compare three versions from the same checkpoint on unseen runs: a simple rules baseline, frozen NitroGen (the released
   frame-to-action model, unmodified, no fine-tuning) and a small learner trained on demonstrations and human corrections.
   NitroGen is deferred as of 2026-12-12 (license and decision below).
5. Only if a cue stays unreliable on screen: run a separate read-only game-state experiment, so we know whether better
   observations or better learning made the difference.
6. Once a version reliably wins the benchmark: freeze it and expand one checkpoint at a time.
7. Carry the training process forward to the next game, not the first game's specific rules.

## Rules for every stage

- Input is always a virtualized controller, for every policy and every run, never keyboard. The one interface:
  `VGamepadAdapter` in `src/aether/control/adapters.py`, set to a virtual Xbox 360 pad (`kind="x360"`) on the
  ViGEmBus driver through the `vgamepad` package; it passed the 26 of 26 control check on the MSI. All three policies
  send through that one adapter layer and the Governor, so the driver can be swapped later without changing results
  logging. Today every live runner sends keyboard input; see "Input path today" below.
- Every trial, for every stage and every policy, starts from a verified Dock spawn on the standalone GOG build at
  Normal, with a reset to that state between runs. A failed reset or a failed spawn check is logged as a setup failure
  and kept out of every policy's score.
- No timer alone can advance a step. A step advances only on its visible confirmation. A timeout may only trigger
  recover or abort, never mark a step passed. This holds for every stage and every policy.
- Three policies stay separate in code, logs and scoring: the scripted route, frozen NitroGen and the learner. Results
  never mix them, and never mix input devices.
- One attended Claude session per stage on the MSI. No background workflows that fan out to many agents, and no
  unattended or scheduled runs.
- Before any stage that touches saves, the `SavedGames` folder is copied to a dated backup outside the repo. The
  practice save with stealth camouflage stays a separate baseline and never counts toward the milestone.
- During a stage: the shared stop file, the focus guard and the time cap stay on. Every attempt is recorded to the
  Aether-runs folder and writes a run record listing the models it loaded (outside the repo).
- After a stage: one short report with pass or fail, attempts used, what the recording showed and which evidence labels
  changed. STATUS.md gets the result.

## Stage 1: the scripted baseline

The owner's spec (2026-12-11), in his order. On any failure, go back to baseline: release every key, log the step,
what was sent, what was seen and a frame, then revert to the clean Dock spawn. The attempt ends there and the next one
starts at step 1.

### Next MSI deliverable: a repeatable autonomous Dock-to-Heliport clear

No human pass first. The bot clears the Dock to the first playable Heliport frame on its own, from a verified Dock
spawn, using the shared map and patrol model (next section), with every locked rule in force: verified spawn and reset
between runs, the virtual controller only, a visible confirmation for every step, no timer advancing anything, a
crossing only inside a predicted clear window, unknown means no crossing, and stale cones projected from their routes
but never approving a crossing on their own. The runner work that has to land first is listed under "Runner changes
before the MSI run". As of 2026-12-12 the run also waits on perception: each gate it uses must have its facts usable
(see "Perception first"); a step whose facts are not usable is handed to the owner live.

### The shared map and patrol model

One model per area, shared by every policy: `game-packs/mgs1/areas/s00a-dock.json`, read by
`agent-eval/live/area_model.py` (`load_area`, `AreaPolicy`). Tests: `tests/agent_eval/test_area_model.py` (SYNTHETIC
fixtures plus the shipped Dock model).

- (a) A persistent area map in coordinates that do not move with the player character: world units in the frame the
  position memory field uses (north is -z). The radar is a window onto that map, centred on the player character; what
  is outside the window is not seen. The Dock map's landmarks and route nodes come from the recorded human run (start,
  water exit, stand, west lane, north lane, east lane, the north-east hold, the lift wait, the lift). The radar window's
  size in world units is measured on the first run (radar odometry against the position field).
- (b) The script starts with what is visible at spawn and moves to defined observation points to bring cones into view.
  Unknown means do not cross; moving to an observation point is allowed, because an observation point is reached
  without a crossing (the current route node, or a peek point the model lists for that node).
- (c) A cone that leaves the radar window is logged as stale, and its position is projected along its guard's patrol
  route. A stale projection can choose where to observe from but never approves a crossing by itself. A guard whose
  route was logged live and never comes within vision range of the crossing corridor counts as bounded; a route that is
  only documented does not. Timers still advance nothing: the node cursor moves only when the seen position reaches
  the next node.
- (d) The calibration pass is replaced by the first autonomous run: it logs every guard's position and facing
  (read-only, for the map only), `learn_route()` turns those logs into turn points, speed and loop or back-and-forth,
  and the routes are written back into the model as `logged`.

What the public sources give for the Dock, and what they do not, is in the model's `facts` list with a source per
fact. In short: two guards patrol the open dock from the start and a third comes down in the lift; the water-side guard
sneezes partway through his patrol; a wall knock or a puddle splash draws the corner guard; puddles are loud; diving
into the water ends a chase; the forklift by the lift is cover; the lift comes down about 120 s in (the recorded human
run boarded at about 122 s on its own clock). No public text gives patrol coordinates or turn timings, so those come
from the first run's guard logs.

### Decision source

Every decision in this stage comes from what is on screen. The memory readings (position, stance, oxygen, alert)
are logged next to the screen reads and used only to check that the screen reads were right. Reading game memory to
decide is the separate experiment in stage 5. Whether stage 1 may decide from the memory readings is an open question
for the owner (see the end of this file).

### Steps

1. Start state, before any input. At the Dock spawn on Normal, confirm where the player character is, where he is
   facing, his stance and whether the radar is live. Nothing is sent until all four are confirmed on screen. Crouch is
   toggled only after standing is confirmed. Screen detectors: the spawn view exists (`mgs_scene_retry.dock_spawn`)
   and the radar test exists (`scene_watch`); facing and stance from the screen are NOT IMPLEMENTED.
2. Radar on: use the radar together with the game view.
3. Vision cones and triggers. Each one is modelled by its direction, its sweep and its timing relative to the player
   character, tracked across frames. The script advances only when a cone is tracked and predicted clear for a full
   crossing window, never on a cone being seen or not seen alone. The crossing window: the time until the cone's edge
   reaches the lane, from its sweep measured across frames, must be at least the crossing time (lane width divided by
   the measured speed) times a margin the owner sets. `AreaPolicy` computes this per crossing from the model. Measured so far: about 2,700 units per second on foot (median
   over 114 standing stretches of the recorded human run in `dock-trail.json`). Crawl speed on land and the sweep
   period of each cone are not measured; they come from the first autonomous run's guard logs.

   "Cone tracked" in data terms, per cone: its direction, its sweep phase, the timestamp it was last seen, and its
   predicted clear window. Every crossing decision logs, as required fields: those four for each cone in play, the
   player character's position and stance, and the decision taken (cross, wait or abort) with its reason. A decision
   with a missing field is refused and counted as a failure of the step.

   In radar-off runs, every crossing decision also has a required field naming the visual cue that substituted for the
   radar (for example guard facing, motion or orientation), or the value "unknown". "unknown" forces an abort, never a
   cross.
4. Camera change. A game camera-angle change is a reacquire trigger: re-confirm position, facing and input direction
   before the next move. It is never evidence that the pipe has been exited. To recheck which input direction actually
   moves toward the next landmark: a short probe press (about 0.1 s, about 300 units at the measured speed) in the
   intended direction, then
   confirm the displacement on screen (the radar dot with the radar on; the player's sprite with it off). The probe is
   sent only when no vision cone covers the probe distance; otherwise the bot backs out (step 7).
5. Radar off: switch to what is actually seen on screen: facing, motion and orientation. Telling radar-off play apart
   from a cutscene or Codec call is NOT IMPLEMENTED. Radar-off runs are a separate test and never pooled with the
   baseline results.
6. Off-screen cones count as unknown, never as safe. A lane next to an unknown cone is not crossed.
7. When a crossing cannot be verified: take a known movement route to regain visibility, or abort. Never guess. Known
   routes: the positions walked earlier in this attempt while every cone was verified (the crumbs `trail.Nav` already
   keeps), and the shared model's route. Abort: release every key, log it, revert to the clean start.
8. The large pipe: approach, crouch if needed (confirmed), traverse, confirm the exit. The exit landmark is the model's
   `stand` node, confirmed by the seen position reaching it, plus reference frames saved from the first run that
   reaches it, with a short written description beside them. The exit
   is confirmed by matching those frames, never by a camera change. Two walkthroughs place the start
   in or beside the water, with the pipe to crawl under right after the spawn (see the facts below). The recorded human
   run of 2026-12-10 instead went through water with oxygen falling; which route the baseline takes is an open
   question for the owner.
9. Extend to the lift with the same per-frame checks. The last step starts only when `lift_open` is seen on screen:
   the lift door open and the arriving guard walked off. That detector is NOT IMPLEMENTED (runner change 7).

That sequence is the scripted baseline.

### Comparisons and separate tests

- Frozen NitroGen stays frozen and separate from the scripted baseline.
- The learner is judged against both the scripted baseline and frozen NitroGen, from the same start (stage 4).
- Radar-off runs are their own test and are never pooled with the baseline results.

### Pass, cap and approval

- Pass: the scripted baseline goes from the confirmed spawn past the pipe (and, once unblocked, to the lift) with every step confirmed on
  screen and logged, the recording showing each step, then does it 3 more times in a row.
- Cap: 5 attempts per session, 45 minutes. Two failures at the same step for the same reason end the session, so that
  step is fixed first.
- The owner approves: the script and the shared model, then the bot sending input on the Dock.

### Facts used in this stage, with sources

| Fact | Source | Label |
|---|---|---|
| The Dock start: walk left and crawl under the large pipe, then sneak north-east through the cargo | GameFAQs walkthrough by AstroBlue (console release), Dock section | DOCUMENTED |
| Stepping on puddles alerts the guards | same walkthrough; official PC manual, Easy and Normal tips | DOCUMENTED |
| Diving into the water during an alert or evasion ends the chase | official PC manual, Easy and Normal tips | DOCUMENTED |
| The lift is not open at once; stay hidden until it comes down | official PC manual, Easy and Normal tips | DOCUMENTED |
| The lift comes down about 120 s in (3600 ticks at 30 per second) | community autosplitter notes; the recorded human run boarded at about 122 s | DOCUMENTED |
| The water-side guard sneezes partway through his patrol; a wall knock or puddle splash draws the corner guard | PC speedrun tutorial (heard), in `dock-reference.json` | DOCUMENTED |
| Hard and Extreme have no radar; Easy and Normal do | message-board post and public Extreme no-radar runs; the manual's radar notes | DOCUMENTED |
| Exit the water and crawl into the open; two patrolling guards; a third guard arrives by the elevator, then take it | community wiki walkthrough, Cargo dock section | DOCUMENTED |
| A Codec call near the elevator; hide behind the forklift; a guard comes down after a long wait, then run to the lift; a cutscene plays during the ride | AstroBlue walkthrough, Dock section | DOCUMENTED |
| The underwater duct where oxygen drains is in the Tank Hangar, a later area | both walkthroughs (Tank Hangar sections) | DOCUMENTED |
| The recorded human run went under water for about 8 s with oxygen falling (trail waypoints 9 to 22) | `dock-trail.json`, NAV-FINDINGS.md G1 and G2 | PARTIALLY VERIFIED (telemetry; video on the MSI) |
| Crawl under the pipe beside the spawn; camera cut on leaving it | `dock-reference.json` (manual), `cargo-dock.intel.json` (bot run, partial) | DOCUMENTED / PARTIALLY VERIFIED |
| Stance reads 0 standing and 1 crouched from memory | fefbd26, live | VERIFIED |
| Foot speed about 2,700 units per second | `dock-trail.json` timestamps | PARTIALLY VERIFIED (positions only) |
| Guard vision about 45 degrees half-angle, range eye length plus 2000 | `stealth-params.json` (community decompilation) | DOCUMENTED |

## Stage 2: human lift demonstrations

- Goal: recordings of the owner playing the lift approach, boarding and departure, from the repeatable Dock start.
- Uses: `recorder.py`, the telemetry logger (positions, stance, oxygen, alert), the Dock reference with its open lift
  conflicts (timer or panel; whether the lift leaves without the player).
- Pass: at least 3 demonstrations, each with video and telemetry from the start point to the first Heliport frame. Each
  one settles, from the recording, how the lift was called and whether it left without the player.
- Cap: one session, 45 minutes of play.
- The owner approves: recording his play, and where the recordings are kept (outside the repo).

## Stage 3: sent versus seen

- Goal: every run logs what Æther sent (button, hold time, time sent) separately from what the player character did
  (position, stance, facing, scene label on the next frames).
- Uses: `run_record.py`, `agent_loop.py`, `telemetry.py`, the step-delivery fixture.
- Pass: on 3 short bot runs, every sent input has a matching seen row; a press that moved nothing shows as "no effect"
  rather than being dropped; the two logs line up with the recording to within about 0.1 seconds.
- Cap: 3 runs of at most 2 minutes, 20 minutes in all.
- The owner approves: the bot sending input in these short runs.

## Stage 4: compare three versions on the benchmark

- Goal: find out which of the three versions does best from the same checkpoint on runs it has not seen. The learner is
  judged against both the scripted baseline and frozen NitroGen. Radar-off runs are scored separately.
  - Rules baseline: the scripted baseline from stage 1.
  - Frozen NitroGen: the released NitroGen frame-to-action model (reads game frames, chooses controller actions),
    unmodified, with no fine-tuning. It plugs into the `nitrogen_policy` combo; no model has been loaded or tested in
    it yet, and its controller output still has to be mapped to the skills the brain can choose.
  - Small learner trained on demonstrations and human corrections: the `table_learner` combo exists, but it learns only
    from run outcomes. Training on the stage 2 demonstrations and on the owner's corrections still has to be built.
- Uses: `brain_runner.py`, `compare.py`, `game-packs/mgs1/brain-combos.json`, stages 1 to 3.
- Must exist before this runs (none of it is built for the live game):
  - Frozen NitroGen: the release and checkpoint chosen and its license checked; the model served on the MSI (the
    backend talks to a local NitroGen server); frames sent in the model's input format; its gamepad output going to
    the virtual pad through the Governor; the checkpoint's hash written into every run record so "frozen" can be
    checked.
  - Learner: a demonstration format that lines up frames, the owner's pad inputs and the game state by timestamp;
    a way to log the owner's corrections (take-control moments and what he did); a training step that runs outside
    the live session; a held-out set of runs it never trains on.
  - All three: the same verified start, the same caps, and setup failures kept out of the scores.
- Pass: every version gets the same number of attempts from the same checkpoint, and the results table ranks them by
  the benchmark order. The stage passes when the table is complete and matches the recordings. No version has to win.
- Cap: 5 attempts per version, 1 hour per session.
- The owner approves: the checkpoint, the held-out runs, the NitroGen release and its checkpoint file, and the training data for
  the learner.

## Stage 5: read-only game-state experiment (only if needed)

- Runs only if a cue the versions depend on stays unreliable on screen in stage 4 (for example the lift, the alert or the
  camera mode).
- Goal: rerun the stage 4 comparison with the read-only world reader supplying that cue, so the result shows whether
  better observations or better learning made the difference.
- Uses: `world_reader.py`, `world_probe.py`, `game-packs/mgs1/world-profile.json` (reads game memory, sends nothing).
- Pass: the cue from the reader matches the recording on every run checked, and the comparison table is rerun with the
  reader's cue in place of the screen cue.
- Cap: one session, 1 hour.
- The owner approves: reading game memory, and which cue is swapped.

## Stage 6: freeze the winner, then expand one checkpoint at a time

- Goal: once one version reliably wins the benchmark, freeze it and move to the next checkpoint.
- Pass: the frozen version reaches the milestone in at least 4 of 5 held-out runs (the owner sets the bar for
  "reliably" before this starts). Each new checkpoint is added only after the previous one passes.
- Cap: 5 runs per checkpoint per session.
- The owner approves: the freeze, and each new checkpoint.

## Stage 7: carry the training process to the next game

- Goal: reuse the process (demonstrations, sent-versus-seen logs, the three-version comparison, the benchmark), not the
  first game's specific rules, on the next game.
- Pass: the next game's Game Pack is set up through the same stages 1 to 4 without copying the first game's rules.
- Cap: set when the owner picks the next game.
- The owner approves: the next game.

## Input path today (checked 2026-12-11)

The virtual controller exists: `VGamepadAdapter` in `src/aether/control/adapters.py` (virtual X360 or DS4 through
ViGEmBus), VERIFIED on the MSI by XInput read-back, 26 of 26 controls, 3 runs (`docs/verification/M1-CONTROL.md`). Not
checked: whether the game itself reads the virtual pad, and its button layout in the game. The NitroGen backend
(`src/prrex/backends/nitrogen.py`) already outputs gamepad frames.

Every live runner sends keyboard input today, through `KeyboardMouseAdapter`:

- `agent-eval/live/agent_runner.py`, `brain_runner.py`, `dock_runner.py`, `nav_runner.py`, `explore.py`,
  `game_probe.py`, `save_ops_live.py` (pause menu and save tooling)
- `scripts/ranger_console.py` (a one-key check)
- older trial scripts: `agent-eval/mgs_autonomous_dock_brain.py`, `mgs_autonomous_radar_trial.py`,
  `mgs_shadow_trial.py`, `play_mapped_mgs_tas.py`

Before any bot run in stage 1: the runners switch to `VGamepadAdapter`, the game is shown to accept the virtual pad,
and the pad's button map is recorded (runner change 1).

## Timer advances in the current code (checked 2026-12-11, not changed)

Places where a timer or a fixed duration marks a step done today, against the rule above:

- `agent-eval/live/dock_runner.py`: the pipe crawl holds until a camera cut or the 14 s cap (`CRAWL_MAX_S` in
  `dock_plan.py`); on the cap it logs `no_cut` and still moves to the next step. This is the crawl timeout that failed
  silently. Every other step holds for its fixed route time and then advances, even when the frame showed no movement
  (after one 0.25 s nudge).
- `agent-eval/mgs_dock_brain.py` (`DockBrain`): a step advances once its accumulated hold time reaches `goal_s`.
- `agent-eval/live/agent_core.py`: a walking goal advances once seconds of seen movement reach its `need_s`, not on
  reaching a place; a tap goal (crouch, stand) advances with its effect not checked. The crawl goal is already
  compliant (it advances only on a camera cut and stops when its time runs out), though under the new rules a camera
  cut alone is not proof of the pipe exit either.
- `agent-eval/live/skills/stealth.py`: item-menu plan steps check a screen label only when one is supplied; the menu and
  play labels are not set yet, so those steps advance after their settle time.

Compliant already: `trail.py` advances on position, the lift policy succeeds only on frames of the new area, and the
agent core's lift pacing ends in a stop when its budget runs out.

## Runner changes before the MSI run (in order, with size)

Paused on 2026-12-12 until perception shows which gates can run (next section). Sizes: S is under half a day of
work, M about a day, L two days or more. Change 1 (the virtual pad layer) was started and is held locally, not
committed.

1. One controller layer: the Dock runner sends through `VGamepadAdapter` only, with the pad's button map in the game
   pack; every keyboard path is removed from the live loop (the list above). M. The first minutes of the MSI session
   confirm the game reads the virtual pad and record the map.
2. Timer advances out: `dock_runner.py` fixed-time steps and the crawl cap end in recover or abort, never the next step
   (S); `agent_core.py` walking goals advance on reaching a node and tap goals on a seen effect (M); `DockBrain` is
   kept out of the live path (S).
3. Position from the screen: radar odometry (`radar_map.py`) gives the position on the stitched Dock map; register that
   map to the model's world frame once, from the first run's position log, so `AreaPolicy.confirm_position` takes
   screen positions. M.
4. Cones to guards: turn the radar cone mask into one `Sighting` per guard (direction, last seen, on or off screen) by
   nearest-track matching, and mark a guard stale the frame its cone leaves the window. M.
5. Radar window size in world units, measured with change 3 against the position field and written into the model. S.
6. Start state from the screen: facing and stance at spawn (radar-live and the spawn view already exist). M.
7. `lift_open` from the screen: lift door open and the arriving guard walked off. M.
8. Guard logging and route learning: log each guard's position and facing at about 10 Hz from the read-only memory
   reader (map only, never a decision input in stage 1), then a small tool runs `learn_route()` and writes the routes
   into `areas/s00a-dock.json` as `logged`. S.
9. Verified spawn and reset between runs through the virtual pad: the reset path in `save_ops_live.py` moves from
   keyboard to the pad, and a reset that does not end on a confirmed spawn is logged as a setup failure. M.
10. The loop itself: each frame, feed sightings and seen events to `AreaPolicy`, act on its decision (move toward the
    target node with the pad, hold, or abort), log every decision's fields, and let a caller timeout only recover or
    abort. M.

Rough total: about 8 to 10 working days, most of it in changes 1, 3, 4 and 10. Changes 5 and 8 complete themselves
on the first run.

## Perception first: the facts the gates read

`agent-eval/live/perception.py` names every fact a gate depends on, the recognizer that reads it, where its ground
truth comes from and its accuracy bar. `score()` runs the recognizers over a labelled set and `usable_facts()` keeps
only facts that met their bar on enough frames (200 for a fact whose miss can cause an alert, 100 otherwise) from at
least 3 different players or runs. Bars are starting values, tunable as data comes in.

| Fact | Recognizer today | Bar | Measured |
|---|---|---|---|
| radar on | `scene_watch.classify` (radar colour counts) | 0.98 | not measured |
| alert | `scene_watch.classify` (red radar panel) | 0.98 | not measured |
| evasion | `scene_watch.classify` (olive timer) | 0.98 | not measured |
| Game Over | `scene_watch.classify` via `continue_selected` | 0.99 | not measured |
| Codec call | `scene_watch.classify` (green panel) | 0.95 | not measured |
| Dock spawn view | `mgs_scene_retry.dock_spawn` | 0.98 | not measured |
| cone lanes | `agent_core.cone_directions` (radar cone mask) | 0.97, lane recall and precision both | not measured |
| guards in view | `agent_core.guard_blobs` | 0.90 | not measured |
| camera change | motion share from `scene_motion`, threshold refitted on labels | 0.95 | not measured |
| facing of the player character | none | 0.95 | NOT IMPLEMENTED |
| stance | none on screen (memory reads it, VERIFIED) | 0.95 | NOT IMPLEMENTED |
| position on the area map | none on screen (radar odometry exists, not scored) | 0.95 | NOT IMPLEMENTED |
| guard facing | none | 0.90 | NOT IMPLEMENTED |
| out of the large pipe | none (a camera cut is not proof) | 0.98 | NOT IMPLEMENTED |
| lift open, its guard gone | none | 0.98 | NOT IMPLEMENTED |

Gates and the facts they read (`perception.GATES`):

- start state: Dock spawn view, radar on, facing, stance.
- crossing: radar on, cone lanes, guards in view, guard facing, alert, position.
- camera reacquire: camera change, facing, position.
- pipe exit: out of the large pipe. Lift boarding: lift open. Failure stop: Game Over, alert, evasion. Codec skip:
  Codec call.

Usable gates today: none, because no fact has been measured yet. Every recognizer above was tuned on the owner's
three recorded Dock runs of 2026-12-10 only.

### The gate rule

A gate runs only when every fact it reads is usable. `AreaPolicy` takes the usable facts and the gate's facts; when
one is missing it returns `handoff`, which the runner turns into a take-control request to the owner, with the step
and the missing facts named. It never guesses and never fails silently. The owner's play during a hand-off is logged
like any other attempt, so it also feeds the learning loop.

### Labelled set from public footage

The main source is public gameplay video, PC or console, from several players: tutorials, no-alert runs, speedruns
and full runs that cover the Dock. The owner's own recordings are a cross-check only. The list with links is
`game-packs/mgs1/perception/footage-sources.json` (5 videos from 4 players so far, plus a guide index). `footage.py
fetch` downloads them and `footage.py frames` cuts the Dock segment, crops the game picture and extracts frames, all
into a local cache outside the repository (videos, frames and logs are also in `.gitignore`). Labels go in
`game-packs/mgs1/perception/labels/*.jsonl`, one row per frame with the facts read off it, and `footage.py score`
prints the table above with measured numbers. Only the source list, labels, scores and code are committed.
Labelling tools (2026-12-13, `labelling.py`): `footage.py template` and `sheets` give a work file of empty rows and
contact sheets with enlarged radar insets in the cache; `accept` moves checked rows into the labels; `check` prints
per-fact coverage against the 200/100 frames and 3 sources a score needs. Recognizers never pre-fill labels, so the
scores stay independent of the recognizers they measure.

BLOCKED in the cloud session on 2026-12-12: its network does not reach YouTube, and YouTube refused playback in its
browser. The fetch step has to run on a machine that can reach YouTube (no game needed), or YouTube has to be allowed
in the cloud session's network settings. Labelling and scoring then run anywhere.

## The learning loop (on top of the scripted baseline)

`agent-eval/live/learning.py`, tests in `tests/agent_eval/test_learning.py` (SYNTHETIC data):

1. Experience log: every attempt writes one row per decision: the recognised state, the decision and its reason
   (with `AreaPolicy`'s crossing log), the controller input sent and what was observed after, with the frame saved
   beside it. Local cache only, never committed.
2. Automatic outcomes, no human labelling: Game Over, alert, evasion, stall (no movement over 40 decisions), clear,
   and the furthest route node reached. The steps just before a failure weigh three times as much.
3. Retraining between sessions: every crossing the policy took becomes an example (safe unless an alert, evasion or
   Game Over followed before the next crossing and within twice the crossing time). A small crossing model learns
   from them, failures weighted most. It can only veto a crossing the locked rules allowed, never approve one they
   refused. Recognizers with a single colour or motion cue are refitted on the labelled footage plus the bot's own
   frames (`perception.fit_threshold`). The cone mask and guard detector keep fixed thresholds until enough labels
   exist to refit them the same way.
4. Promotion gate: each retrained version is kept with its scores. It replaces the current one only if it scores
   higher on held-out attempts (a fixed fifth of attempts, chosen by id, never trained on). Every promotion, refusal
   and rollback is logged, and any kept version can be made current again.
5. Patrol model learning: guard positions logged in live runs become the area model's guard routes (turn points,
   speed, loop or back and forth, pauses) with status `logged`; the previous model file is kept beside it.

## Decisions taken 2026-12-12 (tunable)

These were open questions; the coordinator relayed the owner's instruction to decide them.

1. Route past the pipe: the walkthroughs' dry route, walk left and crawl under the large pipe. The water is an escape
   option only, as the PC manual describes. The model's first two nodes come from the human run's water stretch; the
   dry crawl's own nodes are logged on the first run and replace them.
2. Stage 1 decides from the screen; memory readings are logged as a check and used for labels and patrol routes.
3. The bot may hold still while it waits for a crossing window.
4. Crossing margin: the cone must stay clear 1.5 times the crossing time (`AreaPolicy(margin=1.5)`), tunable.
5. Radar-off tests run on Hard (no radar on Hard and Extreme).
6. NitroGen is deferred. Its weights are under NVIDIA's one-way non-commercial license; its output (two sticks, 17
   buttons) maps onto the X360 virtual pad.

## Prior art (reference only, not the baseline)

None of these is the baseline or the plan's core; they are listed so the design is checked against what others did.

- VPT (OpenAI, Minecraft): a small inverse-dynamics model labels online video with actions, then behaviour cloning,
  then fine-tuning by play. https://arxiv.org/abs/2206.11795
- NitroGen (NVIDIA and partners): a vision-to-gamepad model trained by behaviour cloning on about 40,000 hours of
  public gameplay across over 1,000 games, actions read from on-screen controller overlays; sees only the last frame,
  no long-horizon planning; non-commercial weights license. https://huggingface.co/nvidia/NitroGen,
  https://github.com/MineDojo/NitroGen
- SIMA 2 (Google DeepMind): a Gemini-based agent that sets its own tasks, scores its own attempts and trains the next
  version on that experience. https://deepmind.google/blog/sima-2-an-agent-that-plays-reasons-and-learns-with-you-in-virtual-3d-worlds/,
  https://arxiv.org/abs/2512.04797
- Claude Plays Pokemon and Gemini Plays Pokemon: a language model over the screen and game memory, keeping its own
  notes and map, reasoning step by step.
- What this plan takes from them: learn perception from public footage (VPT, NitroGen), keep experience and promote
  only better versions (SIMA 2), keep a persistent map and notes (the Pokemon agents). One search found no public
  footage of this game with a controller overlay; the Dock tutorial in the source list draws a keyboard overlay.

## Ground truth from game memory (added 2026-12-14, replaces "smallest step that shows improvement")

Why: the map and patrol model above rests on the owner's recollection of the game, and a run is judged by eye. Both
are weak. This section takes the game's own state from its memory and scores every run on outcomes the game itself
records. Nothing here has run on the MSI. Labels follow AGENTS.md.

Hard rule (owner, 2026-12-14): the agent plays like a person. It sees only the screen and acts only through the
visible virtual controller. Game memory is read only by a separate referee process that resets runs and scores them
(success, alerts, time). No memory value reaches the agent's perception, planner or policy, and the referee's trace is
written where the agent's code does not read it. A test in the runner fails if any agent module imports the referee.

### What public reverse engineering gives (sources read 2026-12-14)

| Value | PC 2000 build (`MGSI.EXE`), from MrSapps/msgi | PS1 Integral (SLPM-86247), from FoxdieTeam/mgs_reversing |
|-------|------------------------------------------------|----------------------------------------------------------|
| Snake position (x, y, z, 16-bit each) | `0x9942B0` `gSnakePos` | `GM_PlayerPosition` (symbol; address from the build's linker map) |
| Current stage (hashed name) | `0x7227D8`, also `0x78E7EC` in the game state block | `GM_CurrentMap` / stage name |
| Times spotted (alert count) | `0x78E87C` | in `GM_GameStatus` block |
| Enemies killed, continues, saves | `0x78E87E`, `0x78E88E`, `0x78E890` | same block |
| Snake health / max | `0x78E7F6` / `0x78E7F8` | same block |
| In-game time | `0x78E896`, `0x78E898` | same block |
| Game state block (0x180 bytes) | `0x78E7E0` | `GM_GameStatus` |
| Alert phase (off / jamming / evasion / alert) | not named in msgi | `GM_AlertMode` (0, 1, 2, 3) |
| Guard positions, facing, vision | actor list only, not a fixed address | enemy actors in stage overlays, partly decompiled |

Sources: https://github.com/MrSapps/msgi (`Source/MgsLib/Actor_GameD.hpp`, `MGS_VAR` lines; commit dd0dd09) and
https://github.com/FoxdieTeam/mgs_reversing (`source/game/g_extern.h`, `g_define.h`; commit e70da46).

Which apply to the owner's build:
- The GOG release runs `mgsi.exe`, the 2000 PC port of Integral, which is what msgi reverses. Whether GOG's exe is
  byte-identical to the retail exe msgi used is UNVERIFIED. The harness checks it before trusting any address
  (step 1 below).
- The mgs_reversing symbols are for the Japanese PS1 Integral disc. They do not map to PC addresses; they are used
  for meaning (field names, alert values) and as the fallback route through an emulator.
- Alert phase and guard state: no fixed PC address in the sources read. Default: count alerts from `gTimesSpotted`
  (it increments when Snake is seen, which is the score that matters) and keep alert phase from the screen until a
  PC address is found with a scan (step 1). Guard positions stay out of the first version.

### Established practice this follows

- Reinforcement learning environments (Gym / Gymnasium, https://gymnasium.farama.org): `reset()` to a fixed start,
  `step(action)` returns an observation, a reward and a done flag. Progress is a number over many episodes, compared
  with a baseline. Adopted: the runner gets a reset, a done test and a score per episode.
- Stable-Retro (Farama, https://github.com/Farama-Foundation/stable-retro): each game integration names RAM
  variables (address and type) in `data.json` and defines reward and done conditions on them in `scenario.json`,
  starting from save states. Adopted: `game-packs/mgs1/memory.json` (variables) and `dock-scenario.json`
  (start, done, score), same shape.
- TASVideos practice (https://tasvideos.org): RAM watch, frame advance, and input movies that replay exactly.
  Adopted: RAM watch (the trace below) and input logs per run for replay. Frame advance is not available in the PC
  build; it is available only on the emulator route.
- Go-Explore (Ecoffet et al., https://arxiv.org/abs/1901.10995; Nature 2021, "First return, then explore"): for sparse
  rewards, keep an archive of cells reached (here: stage and a coarse Snake position grid), return to a promising cell,
  then explore from it. Adopted later, after determinism is measured, because returning to a cell needs either a
  save state or an exact replay.

### The harness (default choices, tunable)

1. Verify the build (one time, about 5 minutes on the MSI). Hash `mgsi.exe` and record it. Read the stage hash,
   health and Snake position at the msgi addresses while standing at the Dock; move Snake and check that x or z
   changes and health matches the life bar. If any read fails, stop: addresses are wrong for this exe. Optionally
   find the alert phase with a value scan (0 normal, 3 alert) while triggering one alert.
2. Reset. The PC build has no save states. Default: an in-game save at the Dock start, loaded through the menu by a
   fixed key script, and the episode clock starts when the stage hash reads Dock and Snake can move. The random seed
   in the game state block is recorded per episode, so runs that differ by seed are visible.
3. Read state at every game frame (once per new frame, as the capture now does): stage, Snake x/y/z, health,
   times spotted, kills, in-game time. Read-only process memory (`ReadProcessMemory`); nothing is written to the game.
   Each episode writes one JSONL trace and its input log outside the repo.
4. Done when: the stage hash changes to the Heliport (success), health reaches 0 or a continue is counted (failure),
   or 6 minutes of in-game time pass (timeout).
5. Score per episode: success (0 or 1), alerts (times spotted delta), in-game time to the Heliport, kills.

### Success metric (replaces "smallest step that shows improvement")

- Baseline: the current runner, 10 episodes from the same save.
- Primary: success rate with zero alerts over 10 episodes. Secondary: median in-game time on successful runs.
- A runner change is kept only when its 10-episode success rate is higher than the baseline's, or equal with a lower
  median time. Every result is stored with the exe hash, the runner commit and the seeds.
- Determinism check first: the same input log replayed twice from the save. If the two traces match, exact replay
  works and Go-Explore can return to cells by replay. If they diverge, results are always reported over 10 episodes,
  never one.

### Fallback route (only if the PC addresses fail or determinism is too poor)

PS1 Integral in an emulator with save states, frame advance and input movies (PCSX-Redux, which mgs_reversing
already scripts with Lua), reading `GM_PlayerPosition` and `GM_AlertMode` from the build's symbol map. It needs the
owner's own disc image of the Japanese Integral release and a controller path into the emulator, so it is a second
choice.

### Learning without hundreds of thousands of runs

The referee makes progress measurable; these make it fast. Sources and what each costs:

- Imitation from demonstrations (behaviour cloning). VPT (https://arxiv.org/abs/2206.11795) trained a small
  inverse-dynamics model on about 2,000 hours of labelled play, then labelled 70,000 hours of public video with
  actions and cloned them. For one room, the cheap version is the owner's own play: the console already logs
  `player_input` beside the frames, so every run the owner plays is a labelled demonstration with no labelling model.
  Public longplays need the inverse-dynamics step and are a later add.
- Curriculum from starting points (Go-Explore, https://arxiv.org/abs/1901.10995; "First return, then explore",
  Nature 2021). Start episodes from checkpoints along the route instead of always from the beginning, so the hard
  part gets most of the practice. The PC build has no save states, so the checkpoints are in-game saves made at
  points along the Dock (start, past the first patrol, at the lift). The referee checks that each save loads to the
  stage and position it claims.
- Planning by a vision-language model from the screen (Cradle, https://arxiv.org/abs/2403.03186; SIMA 2, cited above).
  No game-specific training, but each decision takes seconds: the supervisor measured 1.6 to 5.8 s per call on the
  MSI (STATUS, 2026-12-09), far slower than a patrol turning. Used for slow decisions only (which waypoint next,
  why a run failed), never for timing a dash.

Default to try first: demonstrations plus checkpoint curriculum. The owner plays the Dock about 10 times through the
console (inputs and frames recorded, referee scoring each run). The runner's navigator is fitted to those runs
(waypoints, wait times at each patrol, stance), then practised from the checkpoints, and kept only when its 10-episode
score beats the previous version. Reason: it needs tens of runs, not thousands; it starts from how a person actually
clears the room rather than from memory; and every part already exists except the referee and the fitting step. The
VLM stays the slow supervisor. Public-video imitation comes after one room works.

### Costs and limits

- Cloud work: `memory.json`, the scenario file, the reader and the scorer, tested against recorded traces and a fake
  process. No MSI needed.
- MSI work: step 1 (5 minutes), then 10-episode batches. Nothing starts on the MSI until the owner says so.
- Not copied: no game code, binaries, footage or saves enter the repository; only addresses and field meanings.

## Extending the same model to later areas

- The story route for the whole game is already data: `game-packs/mgs1/knowledge/` (72 stage ids, doors, card sources,
  items, 34 route legs, bosses with tactics and required items). `agent-eval/live/dry_run.py` walks it offline in data
  terms and checks, before each leg, every stage exit, every pickup behind a card door, every boss's required items
  and every hazard's counter items. Run on 2026-12-12: 34 legs, 41 distinct stages, 0 blocked legs, 0 warnings, card
  level 7 at the end, after three route fixes it found (a ration taken before the card that opens its room, and the
  thermal goggles and body armour that later bosses list but the route never picked up). Tests:
  `tests/agent_eval/test_dry_run.py`.
- Each later area gets an area model in the same schema (`areas/<stage>-<name>.json`): landmarks and route nodes in
  world units, observation and peek points, guards (and cameras as guards that do not walk), the events the policy must
  see before a step, and facts with sources. The dry run reports which stages on the route have one; today only the
  Dock (1 of 41).
- Order: the stages the milestone path needs next (Heliport, then the Tank Hangar), then outward along the route. Each
  live session verifies one stretch; the first run through an area logs its guards and fills its routes, the same way
  as the Dock.
- Nothing game-specific goes into `area_model.py` or `dry_run.py`; the next game brings its own pack and area files.

## Added track: practice in VR Missions (owner's idea, 2026-12-22)

The game's own VR training program is the bot's practice ground: short stages with one goal each, easy ones first, then
what was learned is carried to the main game. It adds to the stages above and changes none of them. Every rule for every
stage holds there too. Design, stage list, stand-in results and the MSI session: `training/mgs_vr/README.md`.

## Open questions for the owner

None open. The six earlier questions were decided on 2026-12-12 (see "Decisions taken 2026-12-12"); the owner can
change any of them.
