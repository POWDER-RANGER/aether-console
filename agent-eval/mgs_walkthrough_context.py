"""Query a visit in the campaign walkthrough without actuating the game."""

import argparse
import json
from pathlib import Path

from mgs_campaign import CAMPAIGN, load_campaign


def context_for(atlas, visit_id, observed_stage, lift_path=None):
    visits = {visit["id"]: visit for visit in atlas["visits"]}
    visit = visits[visit_id]
    if observed_stage != visit["stage"]:
        return {"status": "scene_mismatch", "reference_only": True, "visit_id": visit_id}
    stage = atlas["stages"][observed_stage]
    next_id = visit["next"]
    out = {
        "status": "reference",
        "reference_only": True,
        "game": atlas["game"],
        "visit": visit,
        "objective": stage["objective"],
        "verify": stage["verify"],
        "notes": stage.get("notes"),
        "next": visits[next_id] if next_id else None,
        "sources": atlas["sources"],
    }
    if observed_stage == "dock" and lift_path:
        lift = json.loads(Path(lift_path).read_text(encoding="utf-8-sig"))
        if (
            lift.get("schema") != "aether.route-extension-draft.v1"
            or lift.get("game") != atlas["game"]
            or lift.get("authority") != "reference_only_not_enabled"
        ):
            raise ValueError("Not a matching reference-only lift extension")
        out["lift_reference"] = lift
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--atlas", type=Path, default=CAMPAIGN)
    parser.add_argument("--lift", type=Path)
    parser.add_argument("--visit", required=True)
    parser.add_argument("--observed-stage", required=True)
    args = parser.parse_args()
    try:
        result = context_for(load_campaign(args.atlas), args.visit, args.observed_stage, args.lift)
    except (KeyError, ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "reference" else 2


if __name__ == "__main__":
    raise SystemExit(main())
