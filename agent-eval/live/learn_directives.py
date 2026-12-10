"""Mine the recorded live Dock attempts into per-step stealth directives (guard positions, patrol timing, lanes).

python learn_directives.py <evidence_dir> [failures.json] > dock-directives.json

Only what the logs show is kept: where alerts started, how long a lane stayed watched before it cleared (the patrol
period seen from Snake), where guards stood in the main view when an alert began, and which lane moves were scored
as failures. A step with no evidence gets no directive, so the agent keeps its defaults there. Cover spots are not
guessed: nothing in the logs shows a hiding place that worked (no alert was ever survived), so the only cover the
agent uses is the path it just walked.
"""

from __future__ import annotations

import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

NOT_A_GOAL = ("goal lane", "detour", "alert", "evasion", "takedown", "Game Over", "cutscene", "lift")
WAIT_MIN_S, WAIT_MAX_S = 0.6, 2.4
MAX_EPISODE_S = 8.0  # a longer "watched" stretch is a gap in the log, not a patrol


def decisions(path):
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(raw)
            if row.get("kind") != "brain":
                continue
            line = json.loads(row["line"])
        except (ValueError, KeyError, TypeError):
            continue
        if line.get("kind") == "decision":
            yield line


def goal_names(rows):
    names = {}
    for r in rows:
        why = r.get("reason", "")
        if r["decision"] in ("move", "tap") and not why.startswith(NOT_A_GOAL) and r.get("phase") == "route":
            names.setdefault(r["step"], why)
    return names


def learn(files):
    stat = defaultdict(
        lambda: {"attempts": set(), "alerts": 0, "watched": [], "clear": [], "guards": [], "cones": defaultdict(int)}
    )
    for n, path in enumerate(files):
        rows = list(decisions(path))
        names = goal_names(rows)
        open_at, last_clear = None, None
        prev_scene, prev_step = None, 0
        for r in rows:
            if r["step"] < prev_step or r["scene"] not in ("play", "dock_spawn", "alert", "evasion"):
                open_at = last_clear = None  # a respawn or a cutscene gap is not a patrol cycle
            prev_step = r["step"]
            name = names.get(r["step"])
            if not name or r["phase"] != "route":
                prev_scene = r["scene"]
                continue
            s = stat[name]
            s["attempts"].add(n)
            if r["scene"] == "alert" and prev_scene != "alert":
                s["alerts"] += 1
                for g in r.get("guards", [])[:2]:
                    s["guards"].append(g[:2])
            for lane in r.get("cones", []):
                s["cones"][lane] += 1
            watched = r["reason"] == "goal lane watched"
            if watched and open_at is None:
                open_at = r["t"]
                if last_clear is not None and open_at - last_clear <= MAX_EPISODE_S * 4:
                    s["clear"].append(open_at - last_clear)
            elif not watched and open_at is not None and r["scene"] in ("play", "dock_spawn"):
                if r["t"] - open_at <= MAX_EPISODE_S:
                    s["watched"].append(r["t"] - open_at)
                open_at, last_clear = None, r["t"]
            prev_scene = r["scene"]
    return stat


def directives(stat, failures=()):
    bad = defaultdict(list)
    for _step, move, pen in failures:
        if pen <= -5:
            bad[move].append(pen)
    out = {}
    for name, s in stat.items():
        d = {"attempts": len(s["attempts"]), "alerts": s["alerts"]}
        if s["watched"]:
            d["watched_episodes"] = len(s["watched"])
            d["watched_median_s"] = round(st.median(s["watched"]), 2)
            if s["clear"]:
                d["clear_median_s"] = round(st.median(s["clear"]), 2)
            if len(s["watched"]) >= 2:  # a cone that came and went on this lane: let it pass, crouched, then go
                d["wait_s"] = round(min(WAIT_MAX_S, max(WAIT_MIN_S, st.median(s["watched"]))), 2)
        if s["guards"]:
            d["alert_guard_px"] = [
                round(st.median(g[0] for g in s["guards"])),
                round(st.median(g[1] for g in s["guards"])),
            ]
        if s["cones"]:
            d["cone_lanes"] = {k: v for k, v in sorted(s["cones"].items(), key=lambda kv: -kv[1])}
        if s["alerts"] or s["watched"]:
            d["stance"] = "crouch"
        out[name] = d
    return out


def main():
    ev = Path(sys.argv[1])
    files = sorted(ev.glob("*_agent_attempt*.jsonl"))
    failures = []
    if len(sys.argv) > 2:
        try:
            failures = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            failures = []
    doc = {
        "source": f"{len(files)} recorded live Dock attempts, stock target, 2026-12-10",
        "note": "Derived from run logs only. Cover spots are not listed: no alert was survived in these runs.",
        "failed_lanes_note": "[route step without the takedown, move, penalty]",
        "failed_lanes": [list(f) for f in failures],
        "steps": directives(learn(files), failures),
    }
    print(json.dumps(doc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
