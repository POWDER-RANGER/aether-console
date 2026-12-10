"""SYNTHETIC tests for the Dock reference, long holds, the lift policy and run records.

No game, frames or controller: cues are hand-written observation sequences. Passing these says the
logic is bounded and honest about success; it says nothing about live detection.
"""

import copy
import json
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval"), str(ROOT / "agent-eval" / "live")]

import hold_control as hc  # noqa: E402
import lift_policy as lp  # noqa: E402
import mgs_dock_reference as ref  # noqa: E402
import run_record as rr  # noqa: E402

# ---------------------------------------------------------------- reference data


@pytest.fixture(scope="module")
def dock():
    return ref.load_reference()


def test_reference_loads_and_every_claim_is_labelled(dock):
    assert dock["policy"]["default"] == "reference_only"
    assert {c["id"] for c in dock["command_cards"]} >= {"move", "crouch", "crawl", "wall_press", "knock"}
    assert ref.card(dock, "move")["label"] == "VERIFIED_MSI"
    assert ref.card(dock, "knock")["label"] == "DOCUMENTED"


def test_lift_trigger_is_recorded_as_an_open_conflict(dock):
    conflict = next(c for c in dock["conflicts"] if c["id"] == "lift_trigger")
    labels = {c["label"] for c in conflict["claims"]}
    assert "VERIFIED_MSI" not in labels and conflict["resolve_by"]


def test_sneeze_vision_claim_is_not_treated_as_fact(dock):
    waterside = next(g for g in dock["room"]["guards"] if g["id"] == "waterside")
    assert waterside["label"] == "HEARD" and "not documented" in waterside["open"]


def test_capture_queue_starts_with_the_reset_blocker(dock):
    assert (
        dock["capture_queue"][0]["rank"] == 1
        and "reset" in dock["capture_queue"][0]["why"].lower()
        or "reset" in (dock["capture_queue"][0]["need"].lower())
    )


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: d["policy"].update(default="execute"), "unsafe policy"),
        (lambda d: d["command_cards"][0].update(label="SURE"), "evidence label"),
        (lambda d: d["command_cards"][1].update(id=d["command_cards"][0]["id"]), "duplicate"),
        (lambda d: d["room"]["guards"][0].update(actions=["DPAD_UP"]), "executable field"),
        (lambda d: d["conflicts"][0]["claims"].__delitem__(slice(1, None)), "two claims"),
        (lambda d: d["capture_queue"].reverse(), "ranks"),
        (lambda d: d["command_cards"][0].update(source="forum"), "unknown source"),
    ],
)
def test_bad_reference_is_refused(tmp_path, dock, mutate, message):
    bad = copy.deepcopy(dock)
    mutate(bad)
    path = tmp_path / "ref.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        ref.load_reference(path)


# ---------------------------------------------------------------- long holds


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, dt):
        self.t += dt


def drive(spec, aborts=None, release=None):
    clock, events = Clock(), []
    why, held, checks = hc.run_hold(
        spec,
        aborts or {},
        release,
        clock,
        clock.sleep,
        lambda a: events.append(("press", a)),
        lambda: events.append(("release",)),
    )
    return why, held, checks, events


def test_thirty_second_hold_keeps_checking_safety_every_tick():
    spec = hc.HoldSpec("DPAD_UP", max_s=30.0, check_s=0.05)
    why, held, checks, events = drive(spec)
    assert why == "cap" and held == pytest.approx(30.0, abs=0.05)
    assert checks == pytest.approx(600, abs=1)
    assert events == [("press", "DPAD_UP"), ("release",)]


def test_abort_mid_hold_releases_within_one_check():
    clock = Clock()
    stop_at = 12.34
    spec = hc.HoldSpec("DPAD_LEFT", max_s=30.0, check_s=0.05)
    hold = hc.HoldRun(spec, {"alert": lambda: clock() >= stop_at})
    hold.begin(clock())
    why = None
    while why is None:
        clock.sleep(spec.check_s)
        why = hold.step(clock())
    assert why == "abort:alert" and clock() - stop_at < spec.check_s + 1e-9


def test_release_cue_ends_the_hold_but_not_before_min_s():
    clock = Clock()
    spec = hc.HoldSpec("DPAD_UP", max_s=14.0, min_s=1.0, check_s=0.05)
    hold = hc.HoldRun(spec, {}, release=lambda: True)
    hold.begin(clock())
    why = None
    while why is None:
        clock.sleep(spec.check_s)
        why = hold.step(clock())
    assert why == "released" and clock() == pytest.approx(1.0, abs=0.05)


def test_aborts_win_over_release_on_the_same_tick():
    spec = hc.HoldSpec("DPAD_UP", max_s=5.0)
    why, *_ = drive(spec, aborts={"focus_lost": lambda: True}, release=lambda: True)
    assert why == "abort:focus_lost"


def test_output_is_released_even_if_a_cue_raises():
    events = []
    clock = Clock()

    def boom():
        raise RuntimeError("detector crashed")

    with pytest.raises(RuntimeError):
        hc.run_hold(
            hc.HoldSpec("DPAD_UP", 3.0),
            {"x": boom},
            None,
            clock,
            clock.sleep,
            lambda a: events.append(a),
            lambda: events.append("release"),
        )
    assert events == ["DPAD_UP", "release"]


@pytest.mark.parametrize(
    "kw",
    [
        dict(max_s=31.0),
        dict(max_s=0),
        dict(max_s=2.0, min_s=3.0),
        dict(max_s=2.0, check_s=0.5),
        dict(max_s=2.0, check_s=0),
    ],
)
def test_hold_bounds(kw):
    with pytest.raises(ValueError):
        hc.HoldSpec("DPAD_UP", **kw)


# ---------------------------------------------------------------- lift policy

PLAY_NO_LIFT = lp.Cues("play", lift="absent", at_lift=False)


def run(policy, cues):
    return [policy.step(c) for c in cues]


def heliport_sequence(policy_kw=None):
    p = lp.LiftPolicy(**(policy_kw or {}))
    seq = (
        [PLAY_NO_LIFT] * 20
        + [lp.Cues("play", lift="present", guard_in_lift=True, at_lift=False)]
        + [lp.Cues("play", lift="present", guard_in_lift=True, at_lift=True)]
        + [lp.Cues("play", lift="present", guard_in_lift=False, at_lift=True, on_lift=False)]
        + [lp.Cues("play", lift="present", guard_in_lift=False, at_lift=True, on_lift=True)] * 3
        + [lp.Cues("black")] * 50
        + [lp.Cues("play", new_radar=True)] * 6
    )
    return p, run(p, seq)


def test_full_sequence_counts_success_only_at_a_playable_heliport():
    p, out = heliport_sequence()
    assert p.state == lp.DONE and p.reason == "heliport playable"
    kinds = [o.kind for o in out]
    assert kinds[:20] == ["wait"] * 20
    assert "knock" in kinds and "move" in kinds
    assert all(o.action is None for o in out[27:])  # nothing pressed during the ride and confirmation
    assert [s for s, _ in p.history] == [lp.APPROACH, lp.LURE, lp.APPROACH, lp.BOARD, lp.RIDE, lp.CONFIRM, lp.DONE]


def test_boarding_and_ride_alone_are_not_success():
    p = lp.LiftPolicy()
    run(p, [lp.Cues("play", lift="present", guard_in_lift=False, on_lift=True)] + [lp.Cues("black")] * 50)
    assert p.state == lp.RIDE


def test_short_blackout_then_dock_is_not_a_clear():
    p = lp.LiftPolicy()
    run(p, [lp.Cues("play", lift="present", guard_in_lift=False, on_lift=True), lp.Cues("black")] * 1)
    out = p.step(lp.Cues("play", new_radar=False))
    assert p.state == lp.RIDE and out.kind == "hold_still"
    run(p, [lp.Cues("black")] * 45 + [lp.Cues("dock_spawn")])
    assert p.state == lp.STOPPED and "not a Heliport clear" in p.reason


def test_confirmation_needs_consecutive_frames():
    p = lp.LiftPolicy(confirm_frames=4)
    run(p, [lp.Cues("play", lift="present", guard_in_lift=False, on_lift=True)] + [lp.Cues("black")] * 45)
    run(p, [lp.Cues("play", new_radar=True)] * 3 + [lp.Cues("black")] + [lp.Cues("play", new_radar=True)] * 3)
    assert p.state == lp.CONFIRM
    p.step(lp.Cues("play", new_radar=True))
    assert p.state == lp.DONE


def test_unknown_lift_cue_stops_instead_of_guessing():
    p = lp.LiftPolicy()
    out = p.step(lp.Cues("play"))
    assert p.state == lp.STOPPED and out.action is None and "no detector" in p.reason


@pytest.mark.parametrize("scene, why", [("alert", "alert"), ("continue", "game over"), ("menu", "unverified scene")])
def test_unsafe_scenes_stop(scene, why):
    p = lp.LiftPolicy()
    p.step(PLAY_NO_LIFT)
    p.step(lp.Cues(scene, lift="present"))
    assert p.state == lp.STOPPED and why in p.reason


def test_black_screen_before_boarding_is_unexpected():
    p = lp.LiftPolicy()
    p.step(PLAY_NO_LIFT)
    p.step(lp.Cues("black"))
    assert p.state == lp.STOPPED and "before boarding" in p.reason


def test_lift_leaving_returns_to_waiting_once_then_stops():
    p = lp.LiftPolicy(max_departures=1)
    present = lp.Cues("play", lift="present", guard_in_lift=False, at_lift=False, on_lift=False)
    run(p, [present, PLAY_NO_LIFT])
    assert p.state == lp.WAIT and p.departures == 1
    run(p, [present, PLAY_NO_LIFT])
    assert p.state == lp.STOPPED and "left before boarding" in p.reason


def test_wait_has_a_cap():
    p = lp.LiftPolicy(wait_cap_s=1.0, frame_s=0.1)
    run(p, [PLAY_NO_LIFT] * 11)
    assert p.state == lp.STOPPED and "wait cap" in p.reason


def test_unknown_guard_state_never_walks_in():
    p = lp.LiftPolicy()
    out = p.step(lp.Cues("play", lift="present", guard_in_lift=None, at_lift=True))
    assert out.kind == "hold_still" and out.action is None


def test_panel_press_is_off_by_default_and_one_tap_when_on():
    at_panel = lp.Cues("play", lift="absent", at_lift=True)
    off = lp.LiftPolicy()
    assert all(o.kind == "wait" for o in run(off, [at_panel] * 5))
    on = lp.LiftPolicy(panel_press=True)
    kinds = [o.kind for o in run(on, [at_panel] * 5)]
    assert kinds == ["use", "wait", "wait", "wait", "wait"]


def test_every_moving_proposal_has_a_cap_and_abort_cues():
    p, out = heliport_sequence()
    for o in out:
        if o.action:
            assert o.cap_s is not None and o.cap_s <= 3.0
            assert {"alert", "continue", "focus_lost", "stop"} <= set(o.abort_cues)


# ---------------------------------------------------------------- run records


@pytest.fixture
def outside():
    """pytest's basetemp is inside the repo, which run records refuse; use the system temp folder."""
    return Path(tempfile.mkdtemp(prefix="aether-run-records-"))


def test_run_record_lists_models_and_compares_mixes(outside):
    ticks = iter(range(1_000_000_000, 1_000_000_100))
    none = [rr.ModelUse("reflex", "none", "none")]
    vlm = [rr.ModelUse("supervisor", "qwen2.5vl:7b", "ollama", {"num_ctx": 8192}, 10.6)]
    for models, outcome in ((none, "stall"), (none, "stall"), (vlm, "heliport playable")):
        path = rr.write_record("mgs1-gog-2000", "dock_runner", models, outcome, root=outside, clock=lambda: next(ticks))
        assert path.parent == (outside / "mgs1-gog-2000").resolve()  # Windows temp may be an 8.3 short path
    record = json.loads(sorted((outside / "mgs1-gog-2000").glob("*.json"))[-1].read_text())
    assert record["models"][0]["options"] == {"num_ctx": 8192}
    assert rr.compare(outside, "mgs1-gog-2000") == {
        "reflex=none": {"stall": 2},
        "supervisor=qwen2.5vl:7b": {"heliport playable": 1},
    }


def test_same_second_records_do_not_overwrite(outside):
    m = [rr.ModelUse("reflex", "none", "none")]
    a = rr.write_record("g", "r", m, "x", root=outside, clock=lambda: 0)
    b = rr.write_record("g", "r", m, "x", root=outside, clock=lambda: 0)
    assert a != b and a.exists() and b.exists()


def test_run_record_refuses_the_repository_and_an_empty_model_list(outside):
    m = [rr.ModelUse("reflex", "none", "none")]
    with pytest.raises(ValueError, match="outside the repository"):
        rr.write_record("g", "r", m, "x", root=ROOT / "evidence")
    with pytest.raises(ValueError, match="state the models"):
        rr.write_record("g", "r", [], "x", root=outside)


def test_default_record_root_is_outside_the_repo(tmp_path):
    assert rr.default_root({"AETHER_RUN_RECORDS": str(tmp_path)}) == tmp_path
    assert rr.default_root({"LOCALAPPDATA": str(tmp_path)}) == tmp_path / "AetherRunRecords"
    assert ROOT not in rr.default_root({}).parents
