# Perception labels

One JSONL file per footage source (or per own recorded run), one row per labelled frame:

```json
{"source": "nrg-pc-dock-tutorial", "t": 63.5, "frame": "frames/nrg-pc-dock-tutorial/000063.50.png", "prev": "frames/nrg-pc-dock-tutorial/000063.00.png", "labels": {"radar_on": true, "alert": false, "cone_lanes": ["DPAD_LEFT"]}, "labelled_by": "reading"}
```

- `frame` and `prev` are paths under the local footage cache (`footage.py`); the frames themselves are never
  committed.
- `labels` uses the fact ids in `agent-eval/live/perception.py` (`FACTS`). Leave a fact out when it cannot be read
  from the frame; never guess.
- `labelled_by`: `reading` (read off the frame by a person or a session looking at it) or `telemetry` (from the
  game-state log of the bot's or the owner's own runs).

No labels yet: on 2026-12-12 the footage could not be fetched from the cloud session (see engineering/RND_PLAN.md,
"Labelled set from public footage").
