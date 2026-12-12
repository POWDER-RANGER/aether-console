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

1. The scripted baseline: from a confirmed Dock spawn, through the pipe and on to the lift, every step checked frame by
   frame before the next input.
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

## Stage 1: the scripted baseline

The owner's spec (2026-12-11), in his order. On any failure, go back to baseline: release every key, log the step,
both readings and a frame, and revert to the clean Dock spawn. The attempt ends there and the next one starts at step 1.

### First action at the next MSI session

Record one clean human pass from the Dock spawn through the pipe to the lift, with video and telemetry. It calibrates
the cues (spawn view, radar, cones, camera cuts, stance, oxygen) and the controls (which input moves which way in each
camera view). The script below is built from that recording, not from guesses.

### Steps

1. Start state, before any input. At the Dock spawn on Normal, confirm where the player character is (position), where
   he is facing, his stance, and whether the radar is live. Nothing is sent until all four are confirmed. Crouch is
   toggled only after standing is confirmed.
2. Radar on: use the radar together with the game view. Radar off: switch to what is actually seen on screen (facing,
   motion and orientation). Telling radar-off play apart from a cutscene or Codec call is NOT IMPLEMENTED and is built
   for this stage.
3. Vision cones. Track each visible guard and camera across frames, and move only when the cone will stay clear long
   enough to cross. Cones that are off screen count as unknown, never as safe.
4. Camera changes. After any camera change, recheck which input direction actually moves toward the next landmark
   before moving on. A camera-mode detector is NOT IMPLEMENTED; the human pass gives the reference views.
5. When a crossing cannot be verified: take a known movement route to regain visibility, or abort. Never guess.
6. The pipe: approach, crouch if needed (confirmed), traverse, confirm the exit. The pipe is waypoints 3 to 29 of
   `game-packs/mgs1/dock-trail.json` in the earlier recorded run: under water from about waypoint 9 to 22, where oxygen
   falls, refilling from about waypoint 24, out standing by waypoint 30. Each waypoint is confirmed in position, height
   and oxygen before the next input.
7. Extend to the lift with the same per-frame checks.

That sequence is the scripted baseline.

### Comparisons and separate tests

- Frozen NitroGen stays frozen and separate from the scripted baseline.
- The learner is judged against both the scripted baseline and frozen NitroGen, from the same start (stage 4).
- Radar-off runs are their own test and are never pooled with the baseline results.

### Pass, cap and approval

- Pass: the scripted baseline goes from the confirmed spawn through the pipe to the lift with every step confirmed and
  logged and the recording showing each step, then does it 3 more times in a row.
- Cap: 5 attempts per session, 45 minutes. Two failures at the same step for the same reason end the session, so that
  step is fixed first.
- The owner approves: the human calibration pass first, then the script built from it, and then the bot sending input
  on the Dock.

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
  - Rules baseline: the scripted baseline from stage 1 (the `rule_only` brain combo).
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
