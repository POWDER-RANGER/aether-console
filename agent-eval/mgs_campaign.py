"""Read-only campaign graph; reference visits cannot authorize game inputs."""

import json
from pathlib import Path

CAMPAIGN = Path(__file__).resolve().parent.parent / "game-packs" / "mgs1" / "mgs1-campaign.intel.json"


def load_campaign(path=CAMPAIGN):
    raw = Path(path).read_bytes()
    if len(raw) > 128000:
        raise ValueError("Campaign too large")
    p = json.loads(raw)
    if (p["schema"], p["game"], p["policy"]["default"]) != (
        "aether.mgs1.campaign.intel.v1",
        "mgs1-gog-2000",
        "reference_only",
    ):
        raise ValueError("Unknown campaign or unsafe execution policy")
    stages, visits = p["stages"], p["visits"]
    if len(visits) != p["stats"]["visits"] or len(stages) != p["stats"]["stage_types"] or not visits:
        raise ValueError("Campaign coverage mismatch")
    if len({v["id"] for v in visits}) != len(visits):
        raise ValueError("Duplicate visit ids")
    if (visits[0]["id"], visits[-1]["id"]) != (p["anchors"]["start"], p["anchors"]["terminal"]):
        raise ValueError("Wrong campaign anchors")
    if visits[0]["stage"] != "dock" or visits[-1]["stage"] != "score":
        raise ValueError("Wrong campaign endpoints")
    seen = {}
    for i, v in enumerate(visits):
        stage = v["stage"]
        seen[stage] = seen.get(stage, 0) + 1
        prior = visits[i - 1]["id"] if i else None
        after = visits[i + 1]["id"] if i + 1 < len(visits) else None
        if stage not in stages or (v["previous"], v["next"]) != (prior, after) or v["visit"] != seen[stage]:
            raise ValueError("Broken visit sequence: " + v["id"])
        if (i and v["live_status"] != "reference") or "actions" in v:
            raise ValueError("Reference visit contains unverified live authority")
    return p


def next_reference(p, visit_id):
    by_id = {v["id"]: v for v in p["visits"]}
    next_id = by_id[visit_id]["next"]
    if next_id is None:
        return None
    v = by_id[next_id]
    return {"id": next_id, "label": p["stages"][v["stage"]]["label"], "live_status": v["live_status"]}
