# PR-REX, the console's native companion brain

Status as of 2026-12-25: built and verified with synthetic models (see "Evidence" below).
Live play, real-model quality and speed are UNVERIFIED.

PR-REX is the companion the platform in `src/` was always meant to be: the console's own
brain, living in this tree, in the same socket the foreign brain (Cradle) plugs into.
`scripts/prrex_brain.py` is the socket; `src/prrex/` is the mind. Where Cradle runs an
outside planner in a child process and pipes one move back at a time, PR-REX runs
in-process and answers `AIPlayer.decide(pictures, prompt, moves)` with the same contract:
one validated move name out, and no path to a controller except back through AIPlayer and
the Governor. The player grant, focus, STOP, takeback, the 10-minute grant and the stuck
and loop checks are the console's, unchanged.

## Two speeds

- **Fast** — the console's built-in brain (`llama_server.LlamaServer`), answering frame by
  frame as it does today. PR-REX passes its answer through untouched, except that the
  prompt it is handed carries the slow layer's context appended: the player's directive,
  the current subgoal, and the lessons loaded for this run.
- **Deliberative** — `prrex.supervisor.deliberation.Deliberator`: holds the player's goal
  as a stack of subgoals (the scaffold `prrex.supervisor.planner.Planner`), each subgoal
  optionally carrying a short plan of console move names. Planned moves are served one
  per look. After every served move the Deliberator **reflects**: it compares what the
  move was supposed to do with what the next frame shows (frame change through the
  console's own `ai_player.changed`, subgoal success checks against the world state) and,
  after two moves in a row that change nothing, retires the plan and asks for a new one.
  Deliberation runs on its own thread and never blocks a look; while it thinks, the fast
  layer plays. Assessments are throttled (`assess_gap_s`, default 4 s); a plan made for a
  grant that has since ended is discarded, never applied.

The supervisor that plans is, by default, the same local model server the built-in brain
uses — resolved exactly as Cradle resolves it, through `cradle_brain.find_models` — asked
planner questions by `prrex.backends.llama_supervisor.LlamaSupervisor`: goal in, a JSON
queue of subgoals with optional move plans out. Plans naming moves outside the console's
move set are filtered at load; moves not on offer at serve time are dropped, never
substituted. A reply that cannot be parsed is zero confidence and no plan — the companion
degrades to its reflexes rather than inventing one. If no supervisor can be reached at
all, PR-REX plays on its fast layer alone and logs `prrex_supervisor state=unavailable`.

## Eyes, ears, hands

- **Eyes** — the frames AIPlayer already hands every brain (the PIL Image contract, radar
  scope last when the console sends one). The planner's perception is the Deliberator's
  `Percept`: newest frame, previous frame, measured screen change, the fast layer's last
  "see" line, and the world-state summary — plus the supervisor's own look at the frame
  when it plans. Nothing here grabs the screen itself; a different capture backend can be
  swapped behind AIPlayer's seam without PR-REX changing.
- **Ears** — the audio guard's events, and only those. `scripts/audio_guard.py` watches
  the sound endpoints: when a controller that is also a sound card takes the default
  output or microphone, the guard hands it back and records an event. The console's report
  loop hands each event to `PrrexBrain.note_audio()` (see the integration patch), and the
  events enter the planner's world text as plain-language cues. That is endpoint custody,
  not game sound: **PR-REX does not hear the game**, and nothing in this build pretends
  otherwise.
- **Hands** — move names only, through AIPlayer's validation into the Governor, exactly
  like the built-in brain and Cradle. PR-REX has no pad access of its own, and nothing in
  this build touches `src/aether/control/`.

## Learning write-back

The wire that was missing. When a grant ends (`cancel()` — AIPlayer writes the run's "end"
row first), PR-REX distills every finished, undistilled run under
`%LOCALAPPDATA%\AetherGameCompanion\runs` on a background thread:
`prrex.supervisor.lessons.distill_rows` replays steps.jsonl into (screen, move, outcome)
records in `bot_memory`'s outcome vocabulary — a move's outcome is its delta row's
screen-changed plus the next step's verdict, the frame beating the verdict where they
disagree, and a move with neither is left unjudged rather than taught — records them into
the same per-game `bot_memory.Memory` the console gave the AI player, and adds one compact
lesson per run to `learned\prrex-lessons.jsonl`. The next grant loads the newest lessons
before its first move: they ride in the planner's world text, in the fast layer's prompt,
and in `hints()`. Proven end to end by
`tests/test_prrex_brain.py::test_a_lesson_from_run_a_is_loaded_before_run_bs_first_move`.

## Directive and hints — foundations only

- `PrrexBrain.directive(text)` hands the planner a goal in the player's own words; it
  wins over the console's goal field until cleared. The integration patch wires the
  console's existing typed `goal: ...` entry to it. This is the seed of the
  spoken-directive layer: **no voice input is built**.
- `PrrexBrain.hints()` returns structured hints — `{kind, text, why, confidence}` —
  drawn only from what the companion has actually observed: the current plan, a stuck
  plan, a reached or timed-out subgoal, a distilled lesson. This is the seed of the
  coaching layer: **no coaching feature is built**, and nothing displays or speaks the
  hints yet.

## Settings

| Setting | Meaning |
| --- | --- |
| `AETHER_PRREX_SUPERVISOR` | `llama` (default: the console's model server) or `ollama` (the `prrex` Ollama supervisor) |
| `AETHER_PRREX_MODEL` | model name to plan with, on either server |
| `AETHER_MODEL_SERVER`, `AETHER_MODEL_KEY` | inherited from Cradle's resolution: a named model server, and its key |

No new model is downloaded and no second server is started: the default supervisor is
the console's own llama-server, already running for the fast layer.

## Evidence

Verified headlessly on the MSI (console venv, synthetic models only), 2026-12-25:

- `tests/prrex/test_deliberation.py` — plan serving and filtering, reflection replans,
  subgoal success/timeout honesty, throttling, world-text composition.
- `tests/prrex/test_llama_supervisor.py` — against the scripted stand-in server
  (`tests/cradle_support/model_server.py`): parsing, move filtering, fenced replies,
  unparseable replies at zero confidence, localhost-only.
- `tests/prrex/test_lessons.py` — distillation pairing, unjudged moves, the lesson store.
- `tests/test_prrex_brain.py` — the socket end to end: plan-before-fast serving, fast
  pass-through and refusal of an off-offer move, hand-back with no models, a full
  AIPlayer + Governor run where planned moves reach the (dry-run) pad and nothing is
  denied, takeback mid-deliberation discarding the plan, a stuck sequence forcing a
  replan, audio cues by both routes, the directive, structured hints, and the learning
  round-trip from a synthetic run A into run B's loaded state.
- The console integration patch was verified separately against a patched copy of
  `ranger_console.py` with the stand-in-console pattern from `tests/test_cradle_console.py`:
  the button cycles BUILT-IN -> PR-REX -> CRADLE -> BUILT-IN, a handoff wires PR-REX's
  decide/cancel, its built-in layer and its memory, and a guarded game still refuses.
  See `PRREX-INTEGRATION.md`.

UNVERIFIED: live play with a real game; whether the local model's plans are any good;
deliberation latency and fast-layer speed on the RTX 4060; behaviour over a full
10-minute grant. The live check is the Cradle one, with PR-REX in the socket: hand a game
over with "AI brain: PR-REX", watch the stage line (LOOKING / FOLLOWING THE PLAN /
DECIDING WHAT IS NEXT), take the game back mid-plan, and read the `prrex_*` rows in the
console log afterwards.
