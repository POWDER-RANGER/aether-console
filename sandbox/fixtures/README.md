# Synthetic fixtures

Use synthetic scenes to exercise interfaces before connecting a real game. Fixtures must be visibly marked `SYNTHETIC` in names, records, reports, and screenshots.

Start from `src/aether/sim/` and the existing test layout. Cover clear cues, ambiguous cues, camera changes, no-motion stalls, focus loss, controller disconnect, player takeover, STOP, and neutral release. Include negative cases where missing or stale observations refuse an action.

Never copy commercial game footage, maps, assets, saves, or memory values into fixtures. A synthetic pass establishes only the behavior it simulates; it does not establish capture accuracy, adapter delivery, or gameplay success.
