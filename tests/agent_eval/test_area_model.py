"""Area model and scripted crossing policy. Fixtures below are SYNTHETIC unless they load the shipped Dock model."""

import copy
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-eval" / "live"))

import area_model as am  # noqa: E402

SYNTH = {
    "schema": am.SCHEMA,
    "stage": "t00a",
    "name": "SYNTHETIC yard",
    "speed_units_s": 2000,
    "vision": {"range_units": 3000, "half_angle_deg": 45.0, "near_units": 500},
    "radar": {"half_extent_units": 4000},
    "landmarks": [
        {"id": "s", "x": 0, "z": 0, "source": "synthetic"},
        {"id": "m", "x": 4000, "z": 0, "source": "synthetic"},
        {"id": "e", "x": 8000, "z": 0, "source": "synthetic"},
        {"id": "peek", "x": 3000, "z": 1000, "source": "synthetic"},
    ],
    "route": {
        "nodes": ["s", "m", "e"],
        "observation_points": ["s", "m"],
        "peek_points": [{"at": "peek", "from": "m", "source": "synthetic"}],
        "final_requires_seen": ["door_open"],
    },
    "events": [{"id": "door_open"}],
    "guards": [
        {"id": "g1", "present": "from_start", "route": [], "route_status": "to_log", "source": "synthetic"},
    ],
    "facts": [],
}


def policy(doc=SYNTH, **kw):
    return am.AreaPolicy(am.model_from_doc(doc), **kw)


def test_shipped_dock_model_loads_and_is_valid():
    m = am.load_area("s00a")
    assert m.nodes[0] == "start" and m.nodes[-1] == "lift"
    assert {g.id for g in m.guards} == {"patrol_a", "patrol_b", "lift_guard"}
    assert m.final_requires_seen == ("lift_open",)
    assert all(g.route_status == "to_log" for g in m.guards)


def test_validator_rejects_unknown_landmark_bad_status_and_missing_source():
    bad = copy.deepcopy(SYNTH)
    bad["route"]["nodes"].append("nowhere")
    bad["guards"][0]["route_status"] = "guessed"
    bad["landmarks"][0]["source"] = ""
    probs = am.validate_model(bad)
    assert any("nowhere" in p for p in probs)
    assert any("route_status" in p for p in probs)
    assert any("no source" in p for p in probs)
    with pytest.raises(am.AreaModelError):
        am.model_from_doc(bad)


def test_never_seen_guard_is_unknown_and_blocks_the_crossing():
    p = policy()
    d = p.decide((0, 0), now=0.0)
    assert d.action == "hold" and "unknown" in d.reason
    assert d.log["guards"]["g1"]["state"] == "unknown"
    assert d.log["decision"] == "hold"


def test_fresh_guard_facing_away_and_far_allows_the_crossing_with_log_fields():
    p = policy()
    p.see(am.Sighting("g1", (0, 9000), math.pi / 2, seen_at=1.0, visible=True))  # far south, facing south
    d = p.decide((0, 0), now=1.0)
    assert d.action == "cross" and d.target == "m"
    g = d.log["guards"]["g1"]
    assert g["state"] == "fresh" and g["direction"] is not None and g["last_seen"] == 1.0
    assert g["clear_for_s"] >= d.log["window_s"]
    for k in ("position", "from", "to", "crossing_s", "window_s", "decision"):
        assert k in d.log


def test_fresh_guard_looking_at_the_corridor_holds():
    p = policy()
    p.see(am.Sighting("g1", (2000, 2000), -math.pi / 2, seen_at=1.0, visible=True))  # facing north onto the lane
    d = p.decide((0, 0), now=1.0)
    assert d.action == "hold" and "cone covers" in d.reason


def test_stale_guard_with_a_route_is_projected_but_never_approves_a_crossing():
    doc = copy.deepcopy(SYNTH)
    doc["guards"][0].update(route=[[0, 2000], [8000, 2000]], route_status="logged", loop=False)  # near the lane
    p = policy(doc)
    p.see(am.Sighting("g1", (0, 2000), 0.0, seen_at=0.0, visible=True))
    p.lost("g1")
    d = p.decide((0, 0), now=2.0)
    g = d.log["guards"]["g1"]
    assert g["state"] == "stale" and g["projected"] == (4000, 2000)
    assert d.action != "cross"


def test_logged_route_that_never_nears_the_corridor_bounds_the_guard_without_a_sighting():
    doc = copy.deepcopy(SYNTH)
    doc["guards"][0].update(route=[[0, 20000], [8000, 20000]], route_status="logged")
    p = policy(doc)
    d = p.decide((0, 0), now=0.0)
    assert d.action == "cross"
    assert d.log["guards"]["g1"]["clear_for_s"] == math.inf


def test_documented_route_is_not_enough_to_bound_a_guard():
    doc = copy.deepcopy(SYNTH)
    doc["guards"][0].update(route=[[0, 20000], [8000, 20000]], route_status="documented")
    d = policy(doc).decide((0, 0), now=0.0)
    assert d.action != "cross"


def test_unknown_guard_sends_to_a_peek_point_listed_for_the_current_node():
    p = policy()
    assert p.confirm_position((4100, 0))
    d = p.decide((4100, 0), now=5.0)
    assert d.action == "observe" and d.target == "peek"


def test_node_cursor_moves_only_on_a_seen_position_never_on_time():
    p = policy()
    assert not p.confirm_position((1000, 0))
    assert p.at == 0
    for t in range(0, 600, 60):  # time passing changes nothing
        p.decide((0, 0), now=float(t))
    assert p.at == 0
    assert p.confirm_position((3900, 100)) and p.at == 1


def test_final_step_waits_for_the_required_event_to_be_seen():
    doc = copy.deepcopy(SYNTH)
    doc["guards"] = []
    p = policy(doc)
    assert p.decide((0, 0), 0.0).action == "cross"
    p.confirm_position((4000, 0))
    d = p.decide((4000, 0), 0.0)
    assert d.action == "hold" and "door_open" in d.reason
    p.event_seen("door_open")
    assert p.decide((4000, 0), 0.0).action == "cross"
    p.confirm_position((8000, 0))
    assert p.decide((8000, 0), 0.0).action == "done"


def test_guard_present_after_an_event_is_expected_only_after_it():
    doc = copy.deepcopy(SYNTH)
    doc["guards"] = [{"id": "late", "present": "after:door_open", "route": [], "route_status": "to_log", "source": "x"}]
    p = policy(doc)
    assert p.decide((0, 0), 0.0).action == "cross"
    p.event_seen("door_open")
    assert p.decide((0, 0), 0.0).action == "hold"


def test_learn_route_recovers_turn_points_speed_and_back_and_forth():
    samples = []
    t = 0.0
    for _ in range(2):  # SYNTHETIC: walks east 4000, back west, at 1000 u/s, sampled every 0.5 s
        for x in range(0, 4001, 500):
            samples.append((t, x, 0))
            t += 0.5
        for x in range(3500, -1, -500):
            samples.append((t, x, 0))
            t += 0.5
    r = am.learn_route(samples)
    assert r.speed == pytest.approx(1000, rel=0.01)
    assert not r.loop
    assert any(abs(p[0] - 4000) <= 500 for p in r.points)


def test_learn_route_detects_a_loop():
    samples, t = [], 0.0
    square = [(0, 0), (3000, 0), (3000, 3000), (0, 3000)]
    for _ in range(2):
        for (x0, z0), (x1, z1) in zip(square, square[1:] + square[:1], strict=False):
            for i in range(6):
                samples.append((t, x0 + (x1 - x0) * i / 6, z0 + (z1 - z0) * i / 6))
                t += 0.5
    r = am.learn_route(samples)
    assert r.loop and len(r.points) == 4


def test_learn_route_needs_movement():
    with pytest.raises(am.AreaModelError):
        am.learn_route([(0, 0, 0), (1, 0, 0), (2, 10, 0)])
