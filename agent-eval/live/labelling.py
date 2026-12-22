"""Tools for labelling footage frames by reading them: templates, contact sheets, a checker and coverage.

The labelled set is what every recognizer is scored against (perception.py), so these tools never fill a label in
themselves. In particular nothing here runs a recognizer to pre-fill labels: a labeller who starts from the
recognizer's answer tends to keep it, and the score would then measure agreement with itself.

- ``template``: one empty row per extracted frame of a source (``prev`` set to the frame before), written to the local
  cache as a work file. The labeller fills ``labels`` for the frames they can read and leaves the rest empty.
- ``contact_sheet``: numbered grids of frames with their times, plus an enlarged radar inset per frame for reading
  cones, so many frames can be read at once. Written to the cache, never committed.
- ``check_rows``: every problem in a label file (unknown source or fact, a value outside its kind, a frame path that
  leaves the cache layout, duplicates, draft rows).
- ``accept``: moves the filled rows of a work file into ``game-packs/<profile>/perception/labels/<source>.jsonl``,
  only when the whole file checks clean.
- ``coverage``: frames and sources labelled per fact, against the counts ``usable_facts`` needs.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath

import perception as pc

LABELLED_BY = ("reading", "telemetry")
SHEET_COLS, SHEET_ROWS = 4, 3
THUMB_W = 320
RADAR_ZOOM = 3
TIME_NAME = re.compile(r"\d{6}\.\d{2}\.png")
RADAR_BOX = (234, 16, 304, 68)  # same pixels as agent_core.radar_crop: the radar in a frame scaled to 320x240


def radar_inset(im):
    """The radar of one frame as agent_core sees it (scaled to 320x240, then cropped)."""
    return im.resize((320, 240)).convert("RGB").crop(RADAR_BOX)


def frame_rel(source: str, frame: Path) -> str:
    return f"frames/{source}/{frame.name}"


def template(source: str, frames: Iterable[Path]) -> list[dict]:
    """Empty label rows for the frames of one source, in time order."""
    ordered = sorted((f for f in frames if TIME_NAME.fullmatch(f.name)), key=lambda f: float(f.name[:-4]))
    rows, prev = [], None
    for f in ordered:
        rows.append(
            {
                "source": source,
                "t": float(f.name[:-4]),
                "frame": frame_rel(source, f),
                "prev": frame_rel(source, prev) if prev else None,
                "labels": {},
                "labelled_by": "reading",
            }
        )
        prev = f
    return rows


def write_jsonl(path: Path, rows: Iterable[Mapping]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, separators=(", ", ": ")) + "\n" for r in rows), encoding="utf-8")
    return path


def _frame_problem(value, source: str, field: str) -> str | None:
    if not isinstance(value, str) or not value:
        return f"'{field}' must be a path under the footage cache"
    p = PurePosixPath(value.replace("\\", "/"))
    if p.is_absolute() or ".." in p.parts or len(p.parts) != 3 or p.parts[0] != "frames" or p.parts[1] != source:
        return f"'{field}' must look like frames/{source}/<time>.png, not {value!r}"
    if not TIME_NAME.fullmatch(p.parts[2]):
        return f"'{field}' file name must be the frame time, like 000063.50.png"
    return None


def _value_problem(fact: pc.Fact, value) -> str | None:
    if fact.kind == "bool" and not isinstance(value, bool):
        return f"{fact.id}: must be true or false, not {value!r}"
    if fact.kind == "lanes" and (not isinstance(value, list) or not all(isinstance(x, str) for x in value)):
        return f"{fact.id}: must be a list of lanes from {list(pc.LANES)}"
    if fact.kind == "count" and (isinstance(value, bool) or not isinstance(value, int)):
        return f"{fact.id}: must be a whole number"
    try:
        pc._normalise(fact, value)
    except (TypeError, ValueError) as err:
        return str(err)
    return None


def check_rows(lines: Iterable[str], known_sources: Iterable[str], where: str = "labels") -> list[str]:
    """Every problem in one label file, as 'where:line: message'. An empty list means the file is clean."""
    known = set(known_sources)
    problems, seen = [], set()
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        at = f"{where}:{n}"
        try:
            row = json.loads(line)
        except ValueError as err:
            problems.append(f"{at}: not JSON ({err})")
            continue
        if not isinstance(row, dict):
            problems.append(f"{at}: a row must be an object")
            continue
        source = row.get("source")
        if source not in known:
            problems.append(f"{at}: unknown source {source!r}; add it to footage-sources.json first")
            continue
        t = row.get("t")
        if isinstance(t, bool) or not isinstance(t, (int, float)) or t < 0:
            problems.append(f"{at}: 't' must be the frame time in seconds")
        for field in ("frame",) + (("prev",) if row.get("prev") is not None else ()):
            msg = _frame_problem(row.get(field), source, field)
            if msg:
                problems.append(f"{at}: {msg}")
        if (
            isinstance(row.get("frame"), str)
            and isinstance(row.get("prev"), str)
            and TIME_NAME.fullmatch(PurePosixPath(row["prev"]).name)
            and TIME_NAME.fullmatch(PurePosixPath(row["frame"]).name)
            and float(PurePosixPath(row["prev"]).name[:-4]) >= float(PurePosixPath(row["frame"]).name[:-4])
        ):
            problems.append(f"{at}: 'prev' must be an earlier frame")
        by = row.get("labelled_by", "reading")
        if by not in LABELLED_BY:
            problems.append(f"{at}: labelled_by must be one of {list(LABELLED_BY)}, not {by!r}")
        key = (source, row.get("frame"))
        if key in seen:
            problems.append(f"{at}: frame {row.get('frame')!r} labelled twice")
        seen.add(key)
        labels = row.get("labels")
        if not isinstance(labels, dict):
            problems.append(f"{at}: 'labels' must be an object")
            continue
        for fid, value in labels.items():
            fact = pc.FACT_BY_ID.get(fid)
            if fact is None:
                problems.append(f"{at}: unknown fact {fid!r}")
                continue
            if value is None:
                continue
            msg = _value_problem(fact, value)
            if msg:
                problems.append(f"{at}: {msg}")
    return problems


def accept(work: Path, labels_dir: Path, known_sources: Iterable[str]) -> tuple[Path | None, int, list[str]]:
    """Move the filled rows of a checked work file into the committed labels. Returns (file, rows added, problems).

    Nothing is written when the work file has any problem. Rows already in the labels file (same frame) are kept
    as they are; a work row for the same frame replaces it, so corrections go through the same path.
    """
    lines = work.read_text(encoding="utf-8").splitlines()
    problems = check_rows(lines, known_sources, str(work))
    if problems:
        return None, 0, problems
    filled = [json.loads(x) for x in lines if x.strip()]
    filled = [r for r in filled if r["labels"] and any(v is not None for v in r["labels"].values())]
    if not filled:
        return None, 0, []
    by_source = {r["source"] for r in filled}
    if len(by_source) != 1:
        return None, 0, [f"{work}: rows from more than one source {sorted(by_source)}"]
    target = labels_dir / f"{by_source.pop()}.jsonl"
    existing = []
    if target.exists():
        existing = [json.loads(x) for x in target.read_text(encoding="utf-8").splitlines() if x.strip()]
    merged = {r["frame"]: r for r in existing}
    for r in filled:
        r["labels"] = {k: v for k, v in r["labels"].items() if v is not None}
        merged[r["frame"]] = r
    rows = sorted(merged.values(), key=lambda r: r["t"])
    after = check_rows([json.dumps(r) for r in rows], known_sources, str(target))
    if after:
        return None, 0, after
    write_jsonl(target, rows)
    return target, len(filled), []


def coverage(rows: Iterable[pc.Row]) -> list[dict]:
    """Labelled frames and sources per fact, and how many more each needs before a score can count."""
    frames: dict[str, int] = defaultdict(int)
    sources: dict[str, set] = defaultdict(set)
    for row in rows:
        for fid, value in row.labels.items():
            if value is not None:
                frames[fid] += 1
                sources[fid].add(row.source)
    out = []
    for f in pc.FACTS:
        need_frames, need_sources = pc.MIN_FRAMES[f.safety], pc.MIN_SOURCES
        out.append(
            {
                "fact": f.id,
                "frames": frames[f.id],
                "sources": len(sources[f.id]),
                "frames_needed": max(0, need_frames - frames[f.id]),
                "sources_needed": max(0, need_sources - len(sources[f.id])),
            }
        )
    return out


def contact_sheet(frames: list[Path], out_dir: Path, source: str, radar: bool = True) -> list[Path]:
    """Numbered grids of frames (SHEET_COLS x SHEET_ROWS per sheet), each captioned with its index and time, with
    the radar enlarged under it when ``radar`` is set. Returns the sheet paths."""
    from PIL import Image, ImageDraw

    ordered = sorted((f for f in frames if TIME_NAME.fullmatch(f.name)), key=lambda f: float(f.name[:-4]))
    per = SHEET_COLS * SHEET_ROWS
    caption = 18
    made = []
    out_dir.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(ordered), per):
        tiles = []
        for i, f in enumerate(ordered[start : start + per], start):
            im = Image.open(f).convert("RGB")
            thumb = im.resize((THUMB_W, max(1, round(im.height * THUMB_W / im.width))))
            parts = [thumb]
            if radar:
                crop = radar_inset(im)
                parts.append(crop.resize((crop.width * RADAR_ZOOM, crop.height * RADAR_ZOOM), Image.NEAREST))
            h = caption + sum(p.height for p in parts)
            tile = Image.new("RGB", (THUMB_W, h), (0, 0, 0))
            ImageDraw.Draw(tile).text((4, 3), f"#{i}  t={float(f.name[:-4]):.2f}s", fill=(255, 255, 255))
            y = caption
            for p in parts:
                tile.paste(p, ((THUMB_W - p.width) // 2, y))
                y += p.height
            tiles.append(tile)
        cell_h = max(t.height for t in tiles)
        used_rows = -(-len(tiles) // SHEET_COLS)
        sheet = Image.new("RGB", (SHEET_COLS * THUMB_W, used_rows * cell_h), (24, 24, 24))
        for j, tile in enumerate(tiles):
            sheet.paste(tile, ((j % SHEET_COLS) * THUMB_W, (j // SHEET_COLS) * cell_h))
        path = out_dir / f"{source}-sheet-{start // per + 1:04d}.png"
        sheet.save(path)
        made.append(path)
    return made
