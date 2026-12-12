# R&D plan: one milestone, in the owner's order

Dictated by the owner on 2026-12-11, after the automated R&D runs were cancelled. The stages and their order are his.
Each stage gets a pass check, a cap, and what the owner approves before it starts. Nothing in this plan runs on its
own: every stage runs attended on the MSI, only after the owner says yes to it, and ends at its cap whether it passed
or not. A failed stage is reported and fixed before it runs again.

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

1. A complete pipe traversal from a clean Dock start, with every step confirmed on screen before the next input.
2. Record human demonstrations of the lift: approach, boarding and departure.
3. Log what Æther sent separately from what the player character actually did.
4. Compare three versions from the same checkpoint on unseen runs: a simple rules baseline, frozen NitroGen (the released
   frame-to-action model, unmodified, no fine-tuning) and a small learner trained on demonstrations and human corrections.
5. Only if a cue stays unreliable on screen: run a separate read-only game-state experiment, so we know whether better
   observations or better learning made the difference.
6. Once a version reliably wins the benchmark: freeze it and expand one checkpoint at a time.
7. Carry the training process forward to the next game, not the first game's specific rules.

## Rules for every stage

- One attended Claude session per stage on the MSI. No background workflows that fan out to many agents, and no
  unattended or scheduled runs.
- Before any stage that touches saves, the `SavedGames` folder is copied to a dated backup outside the repo. The
  practice save with stealth camouflage stays a separate baseline and never counts toward the milestone.
- During a stage: the shared stop file, the focus guard and the time cap stay on. Every attempt is recorded to the
  Aether-runs folder and writes a run record listing the models it loaded (outside the repo).
- After a stage: one short report with pass or fail, attempts used, what the recording showed and which evidence labels
  changed. STATUS.md gets the result.

## Stage 1: complete pipe traversal from a clean Dock start

The owner's spec (2026-12-11): a complete traversal of the flooded pipe from a clean Dock start, with visible
confirmation at each step. Æther recognises the spawn, the stance and the camera first, crouches only after standing is
confirmed, reads the radar or notices that it is gone, tracks the vision cones of guards and cameras that come into
view, and on any failure reverts to the clean start. Launch reliability is part of this stage: every attempt starts
from a fresh, confirmed clean start.

The pipe is waypoints 3 to 29 of `game-packs/mgs1/dock-trail.json` (the recorded human run): in at about height 250,
down to about -2420 under water (waypoints 9 to 22, where oxygen falls), up past about -1000 (waypoint 24, where oxygen
refills), out standing at about +1050 (waypoint 30). The human took about 8 seconds for it.

### Rules for every step

- One step at a time. Æther sends the step's input only after the previous step's check has passed, and checks the
  result on the next frames before the step after it. No step is assumed.
- Each check needs two sources that agree: what is on screen (frame classifier, radar, camera cut) and the read-only
  telemetry (stage, position, height, stance, oxygen, alert). A step whose two sources disagree fails.
- Each step has a time limit (about 3 times the human's time for that stretch). Running out of time fails the step.
- Any failure: release every key, log the step, both readings and a frame, then revert to the clean start. The attempt
  ends there; the next attempt starts from step 1.
- Every input is logged as sent, and every check as seen (the stage 3 log format, started here).

### Steps

1. Clean start (the baseline). Launch the standalone executable, or revert, and reach the Dock spawn on Normal.
   Confirm: the frame classifier reads the Dock spawn view, the telemetry stage is the Dock, the position is within
   500 units of the recorded start, oxygen is full, alert is clear, and the game window keeps updating. Until the save
   driver passes, the clean start is a new game reached with Space taps (VERIFIED: 9 launches, 20 to 126 s).
2. Step 2 of the owner's explanation: placeholder. His description was cut off on the call; he is finishing it, and it
   goes here before any input is sent.
3. Read the stance. Confirm the stance reads 0 (standing) on two readings in a row. No crouch tap is sent until this
   passes. A reading of 1 (crouched) or anything else here fails the step.
4. Recognise the camera. Confirm the frame matches the spawn camera view. A camera-mode detector (overhead, corner,
   wall press, first person) is NOT IMPLEMENTED; until it is built, the camera is confirmed by the spawn match here and
   by the camera cuts in steps 7 and 10.
5. Read the HUD. If the radar is present (the green radar test passes), read it: the player's dot, guard dots and vision
   cones. If play continues with no radar (a difficulty mode without radar, or jamming), mark the HUD as radar-off and
   use the fallback: guard and camera positions, facing and vision length from the read-only world reader (PARTIALLY
   VERIFIED fields), plus guards seen on screen. Today a missing radar is read as a cutscene or Codec call; telling
   radar-off play apart from those is NOT IMPLEMENTED and is built for this stage.
6. Walk to the pipe mouth (waypoints 1 to 3). Before each move, check the vision cones of every guard and camera in
   view: no move into a watched lane. Confirm: within 450 units of waypoint 3, still standing, alert clear.
7. Crouch and enter. With standing confirmed (step 3 rule), tap crouch. Confirm stance 1 before the next input. Move
   in. Confirm: a camera cut on screen, and the height starts falling.
8. Under water (waypoints 4 to 22). Move waypoint to waypoint. Confirm each: within 450 units across and 500 in height
   of the waypoint, and oxygen no more than the agreed margin below the human's oxygen at that waypoint. Oxygen below
   that margin fails the step before it gets dangerous.
9. Surface (waypoints 23 to 27). Confirm: height above about -1000 and oxygen rising.
10. Stand and exit (waypoints 28 to 30). With crouch confirmed (stance 1), tap stand. Confirm stance 0, height about
    +1050, the camera back on the Dock view, alert clear and life unchanged.

### Pass, cap and approval

- Pass: one complete traversal, steps 1 to 10, with every step confirmed and logged, and the recording showing each
  step. Then 3 more in a row before stage 2, so the pass is repeatable.
- Cap: 5 attempts per session, 45 minutes. Two failures at the same step for the same reason end the session, so that
  step is fixed before more attempts.
- The owner approves: the clean-start method, his step 2, the oxygen margin and the time limits, and the bot sending
  input on the Dock.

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

- Goal: find out which of the three versions does best from the same checkpoint on runs it has not seen.
  - Rules baseline: the `rule_only` brain combo.
  - Frozen NitroGen: the released NitroGen frame-to-action model (reads game frames, chooses controller actions),
    unmodified, with no fine-tuning. It plugs into the `nitrogen_policy` combo; no model has been loaded or tested in
    it yet, and its controller output still has to be mapped to the skills the brain can choose.
  - Small learner trained on demonstrations and human corrections: the `table_learner` combo exists, but it learns only
    from run outcomes. Training on the stage 2 demonstrations and on the owner's corrections still has to be built.
- Uses: `brain_runner.py`, `compare.py`, `game-packs/mgs1/brain-combos.json`, stages 1 to 3.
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
