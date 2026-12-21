# Runtime contracts

Keep these interfaces game-neutral and versioned. Add executable schemas only alongside a consumer and synthetic validation; this README does not claim those schemas are implemented.

## Game Pack manifest

Each pack should declare its schema version, game/build identity, controller bindings, objectives, checkpoints, recovery options, and teaching references. Each perceptual fact must include a recognizer, evidence source, measured accuracy, and the threshold it passed. Store title-specific data under `game-packs/`, not in this directory or the console.

## Observation

An observation identifies its source frame and time, pack version, recognized facts, confidence, and unknown facts. A recognizer must be able to return `unknown`; absence of a detected object is not proof that it is absent from the game.

## Action proposal

An action proposal names its goal, preconditions, controller intent, bounded duration, expected visible result, and abort conditions. The policy proposes; the Governor validates and emits output. No planner, model, or UI receives a direct controller adapter.

## Run record

Record pack/model versions and separate the proposed intent, Governor decision, adapter delivery, observed screen change, player override, and outcome label. Preserve failed attempts. Promotion of learned behavior requires held-out results and rollback data.
