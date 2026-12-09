# Development snapshot ? 2026-12-09

Source: MSI aether-platform base 5752dbc plus current game-workbench files, companion snapshot 12afcc7, game packs, evaluation scripts and December 8 handoff.
- Root: platform/workbench. UI entry: scripts/ranger_console.py (?ther game workbench, not the separate Ranger Console).
- companion/: existing Powder Ranger Bot source, assets and tests.
- game-packs/: structured title knowledge; upstream reference index retained, downloaded third-party replay/split files excluded.
- agent-eval/: experimental code and reported model results. Checkpoint weights, logs and raw recordings excluded.
- docs/handoff/: latest owner requirements and prior verification. Prior tests are not new test results.
- Live game acceptance, full autonomous play and current Linux regression status remain unverified for this snapshot.
- External model downloads and local game installations must be supplied separately.
- Existing aether-platform and companion repositories remain unchanged. This is an independent current-source snapshot, not a history mirror.
