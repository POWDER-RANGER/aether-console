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

Allowed values: `stance` is `standing`, `crouched` or `crawling`; `player_facing` is the screen direction in the
game picture (`up`, `down`, `left`, `right`, `up-left`, `up-right`, `down-left`, `down-right`); `guard_facing` is a
list of those, one per visible guard, left to right; `player_position` is `[x, y]` on the area map; `null` means the
fact could not be read.

## Workflow (`agent-eval/live/footage.py`)

1. `frames --only ID` extracts the Dock segment's frames into the cache.
2. `template --only ID` writes one empty row per frame to `<cache>/labelling/ID.jsonl` (a work file, not committed).
3. `sheets --only ID` writes numbered contact sheets, 12 frames each with an enlarged radar inset, to
   `<cache>/sheets/ID/`, so frames can be read a dozen at a time.
4. Fill `labels` in the work file for what can be read; leave the rest empty.
5. `accept <work file>` checks the whole file and moves the filled rows here; a row for a frame already labelled
   replaces it. Nothing is written if any row has a problem.
6. `check` checks every file here and prints, per fact, the frames and sources labelled and how many more a score
   needs; `score` then prints the accuracy table.

Recognizer output is never used to pre-fill labels: the labels are what the recognizers are scored against, and a
labeller who starts from the recognizer's answer tends to keep it.

No labels yet: on 2026-12-12 the footage could not be fetched from the cloud session (see engineering/RND_PLAN.md,
"Labelled set from public footage").
