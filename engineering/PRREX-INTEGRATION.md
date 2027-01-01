# Wiring PR-REX into the console: the ranger_console.py patch

`scripts/ranger_console.py` is outside the PR-REX worktree's edit scope, so the console
side of this build ships as a patch: **`engineering/prrex-ranger-console.patch`**, against
the consolidation (6ba8e03). It touches two files: `scripts/ranger_console.py` (the wiring)
and `tests/test_cradle_console.py` (the console-switch tests, updated for the three-way
cycle — see "Verification" below). Apply it at landing time:

```
git apply engineering/prrex-ranger-console.patch
```

If either file has moved since (for example the attribution cleanup on the base branch),
apply with `git apply --3way` or by hand from the summary below — the changes are small,
independent hunks, and none of them touches a line the other crews own.

## What the patch changes

1. **Import** — `import prrex_brain` beside `import cradle_brain`.
2. **State** — `self.prrex` / `self.prrex_stage` beside `self.cradle` / `self.cradle_stage`.
3. **`toggle_brain()`** — the brain button becomes a three-way cycle
   BUILT-IN -> PR-REX -> CRADLE -> BUILT-IN (button text "AI brain: PR-REX"). Turning
   PR-REX on checks `prrex_brain.places()` and refuses with "PR-REX can't run: ..." on the
   status line, exactly as Cradle refuses today. The `ai_brain` log row gains
   `prrex=True/False` beside `cradle=`. A refused Cradle (PR-REX -> CRADLE step) now also
   resets the button to BUILT-IN, since PR-REX was already stopped.
4. **`report_audio()`** — each audio guard event the console pops is also handed to
   `self.prrex.note_audio(kind, details)`. The console keeps sole ownership of the
   `AudioWatch.events` deque; the brain never reads it.
5. **`start_ai()`** — brain selection becomes `self.prrex or self.cradle or self.ai_server`;
   when PR-REX is the brain, `self.prrex.built_in = self.ai_server` (its fast layer is the
   console's own llama-server) and, after `self.ai.memory` is built,
   `self.prrex.memory = self.ai.memory` (finished runs distill into that same per-game
   store). The `AETHER_SKILLS` skill book is withheld for PR-REX as it is for Cradle —
   PR-REX plans its own moves.
6. **Stage line** — the poll loop shows `PR-REX · <stage>` from `prrex_brain.STAGES`,
   mirroring the CRADLE line.
7. **Typed goals** — the existing `goal: ...` entry also calls
   `self.prrex.directive(self.ai_goal)`, so the player's own words steer PR-REX's planner
   directly (the directive foundation; the goal still reaches AIPlayer as before).
8. **Close** — `self.prrex.stop()` beside `self.cradle.stop()`.

Nothing else changes: the facts PR-REX receives are `cradle_facts()` unchanged (goal,
route, notes, player, effect, radar_note), the grant/focus/STOP/takeback rules are
AIPlayer's, and Cradle's wiring is untouched apart from the shared toggle.

## Verification already done (synthetic, headless)

The patch was applied to a scratch copy of the tree (it applies cleanly and reproduces
the intended files exactly) and exercised with the stand-in console pattern from
`tests/test_cradle_console.py`. All 11 console tests pass against the patched copy:
the 7 updated Cradle tests and 4 PR-REX-specific ones verifying that —

- the button cycles BUILT-IN -> PR-REX -> CRADLE -> BUILT-IN, stopping each brain as it
  leaves, and cannot change while the AI plays;
- a handoff with PR-REX on wires `ai.decide`/`ai.cancel` to the PrrexBrain, sets its
  `built_in` to the console's server and its `memory` to the AI's store, and keeps the
  skill book out even with `AETHER_SKILLS=1`;
- a guarded (possibly online) game still refuses the handoff with PR-REX selected.

Why the patch also updates `tests/test_cradle_console.py`: its stand-in consoles are
built without the new `self.prrex` attribute (an AttributeError under the patched
console, fixed by one line in the `console()` helper), and its toggle tests were written
for a two-way switch — they now toggle twice to reach Cradle and assert the PR-REX stop
on the way. No Cradle behaviour assertion was weakened.

## After applying

Run the full suite, then the live check from `engineering/PRREX.md`: hand a game over
with "AI brain: PR-REX" and read the `prrex_ready` / `prrex_step` / `prrex_supervisor` /
`prrex_lesson` rows in the console log. Live behaviour is UNVERIFIED until that check is
done by a person at the machine.
