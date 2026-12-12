"""Learning loop: experience log, automatic outcomes, crossing model, promotion gate, patrol updates. SYNTHETIC."""

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-eval" / "live"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import area_model as am  # noqa: E402
import learning as lr  # noqa: E402


def step(t, action="observe", scene="play", node=0, margin=5.0, pos=(0, 0)):
    log = {"window_s": 2.0, "crossing_s": 1.5, "guards": {"g": {"state": "fresh", "clear_for_s": 2.0 + margin}}}
    return {
        "t": t,
        "decision": {"action": action, "log": log},
        "observed": {"scene": scene, "node": node, "position": list(pos)},
    }


def test_experience_log_writes_rows_frames_and_outcome(tmp_path):
    from PIL import Image

    log = lr.ExperienceLog(tmp_path, "a1")
    log.step(0.0, state={"x": 1}, decision={"action": "cross"}, sent={"buttons": ["DPAD_UP"]}, observed={"scene": "play", "node": 1},
             frame=Image.new("RGB", (8, 8)))  # fmt: skip
    log.step(0.5, state={}, decision={"action": "hold"}, sent={}, observed={"scene": "alert"})
    out = log.close()
    assert out["result"] == "alert" and out["failed_at_step"] == 1 and out["node_reached"] == 1
    rows = lr.read_steps(tmp_path / "attempts" / "a1")
    assert rows[0]["frame"] == "frames/000000.png" and (tmp_path / "attempts" / "a1" / rows[0]["frame"]).exists()
    assert json.loads((tmp_path / "attempts" / "a1" / "outcome.json").read_text())["result"] == "alert"


def test_outcomes_are_labelled_without_a_person():
    assert lr.outcome_of([step(0), step(1, scene="continue")])["result"] == "game_over"
    assert lr.outcome_of([step(0), step(1, scene="evasion")])["result"] == "evasion"
    assert lr.outcome_of([step(i) for i in range(50)])["result"] == "stall"
    assert lr.outcome_of([step(0, node=3)], last_node=3)["result"] == "clear"
    moving = [step(i, pos=(i * 500, 0)) for i in range(50)]
    assert lr.outcome_of(moving)["result"] == "unfinished"


def test_failures_weigh_most():
    steps = [step(i) for i in range(30)] + [step(30, scene="alert")]
    w = lr.step_weights(steps, lr.outcome_of(steps))
    assert w[30] == 3.0 and w[0] == 1.0


def test_crossing_examples_mark_the_crossing_before_an_alert_unsafe():
    steps = [step(0, "cross", margin=8.0), step(1), step(2, "cross", margin=0.2), step(2.5, scene="alert")]
    ex = lr.crossing_examples(steps, lr.outcome_of(steps))
    assert [safe for _, safe, _ in ex] == [True, False]
    assert ex[1][2] == 3.0  # failure weighting


def synthetic_examples(n):
    out = []
    for i in range(n):
        m = (i % 20) - 6.0  # margin from -6 to 13 s; tight margins end in alerts
        out.append(([m, 2.0, 1.5, 1.0, 1.0], m > 1.0, 1.0))
    return out


def test_crossing_model_learns_to_veto_tight_margins_and_round_trips():
    model = lr.CrossingModel.fit(synthetic_examples(200))
    assert model.p_safe([10, 2, 1.5, 1, 1]) > 0.8 and model.p_safe([-5, 2, 1.5, 1, 1]) < 0.2
    again = lr.CrossingModel.from_json(json.loads(json.dumps(model.to_json())))
    assert again.p_safe([10, 2, 1.5, 1, 1]) == pytest.approx(model.p_safe([10, 2, 1.5, 1, 1]))
    assert lr.evaluate_crossing(model, synthetic_examples(100)) > lr.evaluate_crossing(
        lr.CrossingModel(), synthetic_examples(100)
    )


def test_untrained_model_never_vetoes():
    assert not lr.CrossingModel().veto({"window_s": 1, "guards": {}})


def test_registry_promotes_only_a_better_version_and_rolls_back(tmp_path):
    reg = lr.Registry(tmp_path)
    v1 = reg.save("m", {"q": 0.6}, {})
    assert reg.promote("m", v1, lambda d: 0.0 if d is None else d["q"])
    v2 = reg.save("m", {"q": 0.5}, {})
    assert not reg.promote("m", v2, lambda d: d["q"]) and reg.current("m") == v1
    v3 = reg.save("m", {"q": 0.9}, {})
    assert reg.promote("m", v3, lambda d: d["q"]) and reg.current("m") == v3
    reg.rollback("m", v1)
    assert reg.current("m") == v1
    events = [json.loads(x)["event"] for x in (tmp_path / "models" / "registry.jsonl").read_text().splitlines()]
    assert events == ["promote", "refuse", "promote", "rollback"]


def test_held_out_split_is_stable():
    ids = [f"a{i}" for i in range(500)]
    share = sum(lr.held_out(i) for i in ids) / len(ids)
    assert 0.1 < share < 0.3 and [lr.held_out(i) for i in ids] == [lr.held_out(i) for i in ids]


def test_retrain_end_to_end_keeps_versions_and_promotes_when_better(tmp_path):
    for k in range(60):
        log = lr.ExperienceLog(tmp_path, f"att{k:03d}")
        m = (k % 20) - 6.0
        log.step(0, state={}, sent={}, observed={"scene": "play"},
                 decision={"action": "cross", "log": {"window_s": 2.0, "crossing_s": 1.5, "guards": {"g": {"state": "fresh", "clear_for_s": 2.0 + m}}}})  # fmt: skip
        log.step(1, state={}, decision={"action": "hold"}, sent={}, observed={"scene": "alert" if m <= 1.0 else "play"})
        log.close()
    res = lr.retrain_crossing(tmp_path)
    assert res["train"] > 0 and res["held_out"] > 0
    assert res["promoted"] and res["current"] == res["version"]


def test_patrol_routes_from_logged_positions_update_the_area_model(tmp_path):
    src = ROOT / "game-packs" / "mgs1" / "areas" / "s00a-dock.json"
    area = tmp_path / "s00a-dock.json"
    area.write_text(src.read_text())
    samples, t = [], 0.0
    for _ in range(3):  # SYNTHETIC back-and-forth patrol along x
        for x in list(range(0, 4001, 400)) + list(range(3600, -1, -400)):
            samples.append((t, x - 2000, -9000))
            t += 0.3
    res = lr.update_patrol_routes(area, {"patrol_a": samples, "patrol_b": samples[:5]}, history=tmp_path / "h")
    assert res["patrol_a"].startswith("logged") and res["patrol_b"].startswith("kept")
    m = am.model_from_doc(json.loads(area.read_text()))
    g = next(g for g in m.guards if g.id == "patrol_a")
    assert g.route_status == "logged" and g.route is not None and not g.route.loop
    assert math.isclose(g.route.speed, 400 / 0.3, rel_tol=0.05)
    assert len(list((tmp_path / "h").glob("*.json"))) == 1


def test_policy_hands_off_when_a_crossing_fact_is_below_its_bar_and_veto_only_refuses():
    import copy

    import test_area_model as tam

    p = am.AreaPolicy(am.model_from_doc(tam.SYNTH), usable_facts={"radar_on"}, gate_facts=("radar_on", "cone_lanes"))
    d = p.decide((0, 0), 0.0)
    assert d.action == "handoff" and d.log["missing_facts"] == ["cone_lanes"]
    no_guards = copy.deepcopy(tam.SYNTH)
    no_guards["guards"] = []
    p2 = am.AreaPolicy(am.model_from_doc(no_guards), veto=lambda log: True)
    assert p2.decide((0, 0), 0.0).action == "hold"
    p3 = am.AreaPolicy(am.model_from_doc(no_guards), veto=lambda log: False)
    assert p3.decide((0, 0), 0.0).action == "cross"
