# MGS PC game-brain prototype

Flow: verified window pixels -> NitroGen prediction plus radar -> dock waypoint planner -> contextual pulse learner -> focus-checked D-pad adapter -> visual progress feedback.

- `mgs_autonomous_dock_brain.py` is the Windows integration runner; it requires a verified window handle, the pinned local NitroGen checkpoint, and `--bounded-play`. Start at the opening Cargo Dock spawn. No account, network, recording, game-file edits, or save changes.
- `mgs_dock_brain.py` owns the route and refuses free exploration off it. Core movements are first-pass calibrated at the dock, not a complete level solver. Exposed segments pause on a radar cone, retry a stalled move with bounded backtracking, and stop on alert. Motion measured from pixels is a proxy, not a proof of correct position.
- `mgs_pulse_learner.py` applies a small contextual bandit to three allowed pulse sizes at exposed waypoints. It persists numerical rewards only. It learns timing choices, not level geometry. Training does not change model weights.
- Press Escape, switch the game out of foreground, or create a `mgs_autonomous_dock_brain.stop` file alongside the runner to abort. Remove the stop file before a separately authorized run. The adapter releases held keys at shutdown.
- Exit is not a win. A Heliport transition must be separately observed. Do not present an alert, stuck route, or time cap as a clear.

## Cover and distractions

- Knock is a single Action press while holding toward a mapped wall. The prototype checks for two recent stationary approach samples before trying it, then needs two consecutive clear radar reads before resuming. A clear lane is not proof the guard reacted to the knock.
- If an alert appears, the bot can reverse a short, recently observed dry-route movement once; otherwise it releases the controls. It stops after the retreat rather than guessing its location.
- Nonlethal knockouts are a later step. Live inputs do not include melee or equipment unless inventory and target proximity are positively recognized. Neither is recognized by this build.
- Checked with synthetic contact, cone, timeout, and alert inputs. Actual wall contact, guard response, and successful escape remain to be verified in live gameplay.

## Automatic retry and patrol timing

- Two consecutive matches for the selected Game Over Continue option trigger one Return pulse. The bot then requires two matching dock-spawn frames, resets route and cover state, and retains its learned pulse data. The live retry is capped at two resets per launch. Escape, focus loss, a stop file, or an unrecognized screen stops inputs.
- If a run stalls but **no Game Over screen appears**, the bot waits briefly and stops. A separate, visually verified pause-menu reset is not implemented.
- The experimental patrol clock starts at a verified spawn. It records the time bin, route waypoint, candidate radar-cone centers relative to the player, and whether the planned lane is blocked. It needs three distinct attempts at a matching waypoint/time before even reporting a forecast. A forecast never overrides a live radar hazard. Unanchored crate resumes don't train the clock.
- Timing and radar-blob checks passed on fixtures. Patrol periods and dock-to-Heliport completion are not established.
