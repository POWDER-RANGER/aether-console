"""SYNTHETIC tests for the brain: advisors (rule, table, callable with timeouts and exceptions, ensemble), the
arbiter's hysteresis, safety pre-emption order, fallbacks when a skill misbehaves, reset behaviour, the declarative
combos and the "pure" guarantee (no clock, no file access while stepping). Skills here are scripted fakes; nothing
touches the game, so these tests say nothing about live play."""

import builtins
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live"), str(ROOT / "src")]

import skills.base as sb  # noqa: E402
import skills.brain as sbrain  # noqa: E402
import telemetry as tl  # noqa: E402
import trail as tr  # noqa: E402
from skills.base import Context, Skill  # noqa: E402
from skills.brain import (  # noqa: E402
    Arbiter,
    ArbiterConfig,
    Brain,
    CallableAdvisor,
    EnsembleAdvisor,
    RuleAdvisor,
    TableAdvisor,
)

UP = tr.Move("move", frozenset({"DPAD_UP"}), 0.25, "up")


def gs(x=0, z=0, stage="s00a", alert=0, o2=1024, life=1024, max_life=1024):
    return tl.GameState(0.0, stage=stage, x=x, y=None, z=z, life=life, max_life=max_life, alert=alert, raw={"o2": o2})


def ctx(g=None, now=0.0, label="play", world=None, seq=0):
    return Context(gs() if g is None else g, world, label, now, seq)


class Fake(Skill):
    """Scripted skill: ready/done/step behaviour set by attributes, calls recorded."""

    annotation = {k: "x" for k in sb.ANNOTATION_KEYS}

    def __init__(self, name, ready=True, move=UP, done=False, terminal=False, exempt=False):
        self.name = name
        self.is_ready, self.move, self.is_done, self.terminal, self.exempt = ready, move, done, terminal, exempt
        self.calls = []
        super().__init__({})

    def reset(self):
        self.calls = getattr(self, "calls", [])
        self.calls.append("reset")

    def ready(self, c):
        r = self.is_ready
        if isinstance(r, Exception):
            raise r
        return r(c) if callable(r) else r

    def step(self, c):
        self.calls.append("step")
        m = self.move
        if isinstance(m, Exception):
            raise m
        return m(c) if callable(m) else m

    def done(self, c):
        d = self.is_done
        if isinstance(d, Exception):
            raise d
        return d

    def observe(self, c):
        self.calls.append("observe")

    def on_enter(self, c):
        self.calls.append("enter")

    def on_exit(self, c):
        self.calls.append("exit")

    def preempt_exempt(self, c, reason):
        return self.exempt


def brain(skills, advisor=None, cfg=None, **kw):
    return Brain({s.name: s for s in skills}, advisor, cfg, **kw)


def mv(name):
    return tr.Move("move", frozenset({"DPAD_UP"}), 0.25, name)


class Fixed:
    """An advisor that answers from a script, one per call (the last repeats)."""

    def __init__(self, *answers):
        self.answers, self.i, self.updates = list(answers), 0, []

    def choose(self, c, cands):
        a = self.answers[min(self.i, len(self.answers) - 1)]
        self.i += 1
        return a(c, cands) if callable(a) else a

    def update(self, c, skill, reward):
        self.updates.append((skill, reward))


# -- rule advisor ---------------------------------------------------------------------------------------------------------
def test_rule_advisor_uses_the_priority_table_then_alphabetical():
    a = RuleAdvisor(priority=["b", "a"])
    assert a.choose(ctx(), ["a", "b", "z"]) == "b"
    assert a.choose(ctx(), ["z", "y"]) == "y"  # unlisted: alphabetical
    assert a.choose(ctx(), []) is None
    assert RuleAdvisor().choose(ctx(), ["goto_point", "walk_trail"]) == "walk_trail"


def test_rule_advisor_rules_beat_the_table_and_read_telemetry_and_label():
    a = RuleAdvisor(
        priority=["walk"],
        rules=[
            {"skill": "hide", "if": {"alert_min": 2}},
            {"skill": "fight", "if": {"label_in": ["alert"], "life_frac_min": 0.5}},
            {"skill": "rest", "if": {"life_frac_max": 0.3}},
        ],
    )
    c = ["walk", "hide", "fight", "rest"]
    assert a.choose(ctx(gs(alert=3)), c) == "hide"
    assert a.choose(ctx(gs(), label="alert"), c) == "hide"  # an alert label counts as an alert reading
    assert a.choose(ctx(gs(life=100)), c) == "rest"
    assert a.choose(ctx(gs()), c) == "walk"
    assert a.choose(ctx(gs(alert=3)), ["walk", "rest"]) == "walk"  # a rule whose skill is not a candidate is skipped


def test_rule_conditions_cover_enemies_oxygen_stage_and_world():
    near = SimpleNamespace(dist=300)
    far = SimpleNamespace(dist=9000)
    w = SimpleNamespace(enemies=[near, far])
    cond = sbrain.make_cond(
        {"enemy_within": 500, "has_enemies": True, "o2_max": 800, "stage_in": ["s00a"], "has_world": True}
    )
    assert cond(ctx(gs(o2=500), world=w))
    assert not cond(ctx(gs(o2=900), world=w))
    assert not cond(ctx(gs(o2=500), world=SimpleNamespace(enemies=[far])))
    assert not cond(ctx(gs(o2=500, stage="s01a"), world=w))
    assert not cond(ctx(gs(o2=500)))  # no world
    assert sbrain.make_cond({"label_not_in": ["codec"]})(ctx(label="play"))
    assert sbrain.make_cond({})(ctx())


def test_unknown_rule_condition_is_refused_at_build_time():
    with pytest.raises(ValueError):
        RuleAdvisor(rules=[{"skill": "a", "if": {"alert_mim": 2}}])


# -- table advisor --------------------------------------------------------------------------------------------------------
def test_table_advisor_learns_from_outcomes():
    t = TableAdvisor(alpha=0.5)
    c = ctx(gs())
    assert t.choose(c, ["a", "b"]) == "a"  # untrained: the rule table's order
    t.update(c, "a", -1.0)
    t.update(c, "b", 1.0)
    assert t.choose(c, ["a", "b"]) == "b"
    for _ in range(6):
        t.update(c, "b", -2.0)
    assert t.choose(c, ["a", "b"]) == "a"  # b went bad
    assert t.choose(ctx(gs(alert=3)), ["a", "b"]) == "a"  # other state: separate row, untrained


def test_table_advisor_exploration_is_seeded_and_state_survives_a_round_trip():
    picks = [TableAdvisor(epsilon=1.0, seed=7).choose(ctx(), ["a", "b", "c"]) for _ in range(3)]
    assert len(set(picks)) == 1  # same seed, same first draw
    t = TableAdvisor(alpha=0.5)
    t.update(ctx(), "b", 2.0)
    d = json.loads(json.dumps(t.to_dict()))
    t2 = TableAdvisor().load_dict(d)
    assert t2.values == t.values and t2.choose(ctx(), ["a", "b"]) == "b"
    with pytest.raises(ValueError):
        TableAdvisor().load_dict({"schema": "other", "values": {}})


def test_brain_feeds_outcomes_back_to_the_advisor_when_a_skill_stops():
    t = TableAdvisor(alpha=1.0)
    a, b = Fake("a"), Fake("b")
    br = brain([a, b], t, {"min_hold_s": 0.0, "confirm_n": 1})
    # skill a runs while life drops, then it finishes: the table must learn that a was bad here
    for i, life in enumerate((1024, 900, 700)):
        br.step(ctx(gs(life=life), now=i))
    a.is_done = True
    br.step(ctx(gs(life=700), now=3))
    row = t.values[sbrain.default_state_key(ctx(gs()))]
    assert row["a"][1] == 1 and row["a"][0] < 0, row


# -- callable advisor -----------------------------------------------------------------------------------------------------
def test_callable_advisor_returns_the_model_choice_and_passes_a_summary():
    seen = []

    def fn(state, cands):
        seen.append((state, cands))
        return "b"

    a = CallableAdvisor(fn)
    assert a.choose(ctx(gs(alert=2)), ["a", "b"]) == "b"
    state, cands = seen[0]
    assert cands == ["a", "b"] and state["alert"] == 2 and state["candidates"] == ["a", "b"]
    json.dumps(state)  # the summary must be JSON-able
    assert a.stats["model_choice"] == 1


def test_callable_advisor_falls_back_on_exception():
    def fn(state, cands):
        raise RuntimeError("model crashed")

    a = CallableAdvisor(fn, RuleAdvisor(priority=["a"]))
    assert a.choose(ctx(), ["b", "a"]) == "a"
    assert a.stats["exception"] == 1 and a.stats["fallback"] == 1


@pytest.mark.parametrize("bad", ["not_a_candidate", 5, ["a"], None, ""])
def test_callable_advisor_falls_back_on_nonsense_answers(bad):
    a = CallableAdvisor(lambda s, c: bad, RuleAdvisor(priority=["a"]), every_s=0)
    assert a.choose(ctx(), ["b", "a"]) == "a"
    assert a.stats["fallback"] == 1


def test_callable_advisor_times_out_and_does_not_pile_up_threads():
    gate = threading.Event()
    calls = []

    def slow(state, cands):
        calls.append(1)
        gate.wait(5.0)
        return "b"

    a = CallableAdvisor(slow, RuleAdvisor(priority=["a"]), timeout_s=0.05, every_s=0.0)
    t0 = time.perf_counter()
    assert a.choose(ctx(now=0.0), ["a", "b"]) == "a"
    assert time.perf_counter() - t0 < 1.0  # waited for the timeout, not for the model
    assert a.stats["timeout"] == 1
    assert a.choose(ctx(now=1.0), ["a", "b"]) == "a"  # call still running: skipped, not stacked
    assert a.choose(ctx(now=2.0), ["a", "b"]) == "a"
    assert len(calls) == 1 and a.stats["busy"] == 2
    gate.set()  # the late answer arrives and is used on a later frame
    deadline = time.perf_counter() + 2.0
    while a._inflight is not None and not a._inflight[0].is_set() and time.perf_counter() < deadline:
        time.sleep(0.01)
    assert a.choose(ctx(now=3.0), ["a", "b"]) == "b"
    assert a.stats["late_answer"] == 1


def test_callable_advisor_spaces_calls_by_ctx_time_and_reuses_the_answer():
    n = []

    def fn(state, cands):
        n.append(1)
        return "b"

    a = CallableAdvisor(fn, every_s=1.0)
    for now in (0.0, 0.2, 0.9):
        assert a.choose(ctx(now=now), ["a", "b"]) == "b"
    assert len(n) == 1
    assert a.choose(ctx(now=1.5), ["a", "b"]) == "b"
    assert len(n) == 2
    # a reused answer that is no longer a candidate is not reused
    assert a.choose(ctx(now=1.6), ["a"]) == "a"
    assert CallableAdvisor(fn).choose(ctx(), []) is None


def test_callable_advisor_without_a_model_is_the_rule_fallback():
    a = CallableAdvisor(None, RuleAdvisor(priority=["z"]))
    assert a.choose(ctx(), ["a", "z"]) == "z" and a.stats["no_model"] == 1


def test_deterministic_stub_planner_has_the_documented_signature_and_is_deterministic():
    f = sbrain.deterministic_stub_planner
    assert f({"alert": 3}, ["walk_trail", "flee_along_crumbs"]) == "flee_along_crumbs"
    assert f({"alert": 0}, ["goto_point", "walk_trail"]) == "walk_trail"
    assert f({"alert": 0, "nearest_enemy_dist": 400}, ["walk_trail", "sneak_past"]) == "sneak_past"
    assert f({}, ["q", "p"]) == "p" and f({}, []) is None
    a = CallableAdvisor(f)
    assert a.choose(ctx(gs(alert=3)), ["walk_trail", "flee_along_crumbs"]) == "flee_along_crumbs"


# -- ensemble -------------------------------------------------------------------------------------------------------------
def test_ensemble_takes_a_strict_majority():
    e = EnsembleAdvisor([Fixed("a"), Fixed("a"), Fixed("b")], RuleAdvisor(priority=["z"]))
    assert e.choose(ctx(), ["a", "b", "z"]) == "a"


def test_ensemble_without_a_majority_uses_the_rule_fallback():
    e = EnsembleAdvisor([Fixed("a"), Fixed("b"), Fixed("c")], RuleAdvisor(priority=["c"]))
    assert e.choose(ctx(), ["a", "b", "c"]) == "c" and e.stats["no_majority"] == 1
    e2 = EnsembleAdvisor([Fixed("a"), Fixed("b")], RuleAdvisor(priority=["b"]))  # 1 of 2 is not a majority
    assert e2.choose(ctx(), ["a", "b"]) == "b"


def test_ensemble_survives_failing_and_nonsense_members():
    def boom(c, cands):
        raise RuntimeError("x")

    e = EnsembleAdvisor([Fixed(boom), Fixed("a"), Fixed("a"), Fixed("a"), Fixed("ghost")], RuleAdvisor(priority=["b"]))
    assert e.choose(ctx(), ["a", "b"]) == "a" and e.stats["member_error"] == 1
    e2 = EnsembleAdvisor([Fixed(boom), Fixed(boom), Fixed("a")], RuleAdvisor(priority=["b"]))
    assert e2.choose(ctx(), ["a", "b"]) == "b"  # 1 of 3


def test_ensemble_forwards_updates_to_learning_members():
    t = TableAdvisor()
    e = EnsembleAdvisor([RuleAdvisor(), t])
    e.update(ctx(), "a", 1.0)
    assert t.values


# -- arbiter hysteresis ---------------------------------------------------------------------------------------------------
def test_arbiter_does_not_flip_on_an_alternating_advisor():
    arb = Arbiter(ArbiterConfig(min_hold_s=0.0, confirm_n=3))
    ready = ["a", "b"]
    arb.decide(0.0, ready, "a")
    seq = ["b", "a"] * 20
    for i, p in enumerate(seq):
        assert arb.decide(1.0 + i, ready, p) == "a", i


def test_arbiter_switches_only_after_confirm_n_in_a_row_and_min_hold():
    arb = Arbiter(ArbiterConfig(min_hold_s=2.0, confirm_n=3))
    ready = ["a", "b"]
    assert arb.decide(0.0, ready, "a") == "a"
    for now in (0.5, 1.0, 1.5):  # b proposed three times, but inside the minimum hold
        assert arb.decide(now, ready, "b") == "a"
    assert arb.decide(2.0, ready, "b") == "b"  # hold served and three in a row already counted
    assert arb.since == 2.0
    # a single stray proposal never counts
    assert arb.decide(5.0, ready, "a") == "b" and arb.decide(6.0, ready, "b") == "b"


def test_arbiter_confirm_streak_resets_when_the_proposal_changes():
    arb = Arbiter(ArbiterConfig(min_hold_s=0.0, confirm_n=3))
    ready = ["a", "b", "c"]
    arb.decide(0.0, ready, "a")
    for p in ("b", "b", "c", "b", "b"):
        assert arb.decide(1.0, ready, p) == "a"
    assert arb.decide(1.0, ready, "b") == "b"


def test_arbiter_releases_a_finished_or_unready_skill_at_once():
    arb = Arbiter(ArbiterConfig(min_hold_s=100.0, confirm_n=50))
    arb.decide(0.0, ["a", "b"], "a")
    assert arb.decide(0.1, ["a", "b"], "a", active_done=True) == "a"  # nothing else proposed: picks a again fresh
    assert arb.decide(0.2, ["a", "b"], "b", active_done=True) == "b"
    assert arb.decide(0.3, ["a"], "a") == "a"  # b is not ready any more
    assert arb.decide(0.4, [], None) is None


def test_arbiter_with_a_backwards_clock_never_switches_early():
    arb = Arbiter(ArbiterConfig(min_hold_s=1.0, confirm_n=1))
    arb.decide(10.0, ["a", "b"], "a")
    assert arb.decide(5.0, ["a", "b"], "b") == "a"


def test_arbiter_config_validation():
    with pytest.raises(ValueError):
        ArbiterConfig.from_dict({"min_hold": 1})
    with pytest.raises(ValueError):
        ArbiterConfig.from_dict({"confirm_n": 0})
    cfg = ArbiterConfig.from_dict({"safety_map": {"alert": "x"}, "fallback": ["a"]})
    assert cfg.safety_map["alert"] == "x" and cfg.safety_map["life"] == "flee_along_crumbs" and cfg.fallback == ("a",)


def test_brain_keeps_the_running_skill_against_a_flapping_advisor():
    a, b = Fake("a"), Fake("b")
    flap = Fixed(*(["a", "b"] * 30))
    br = brain([a, b], flap, {"min_hold_s": 0.0, "confirm_n": 3})
    names = []
    for i in range(40):
        br.step(ctx(now=float(i)))
        names.append(br.last.skill)
    assert set(names) == {names[0]}


# -- safety pre-emption ---------------------------------------------------------------------------------------------------
def safety_brain(advisor_pick="work", **kw):
    skills = [
        Fake("work", move=mv("work")),
        Fake("life_s", move=mv("life")),
        Fake("o2_s", move=mv("o2")),
        Fake("alert_s", move=mv("alert")),
    ]
    cfg = {
        "safety_map": {"life": "life_s", "oxygen": "o2_s", "alert": "alert_s"},
        "min_hold_s": 99.0,
        "confirm_n": 99,
        **kw,
    }
    return brain(skills, Fixed(advisor_pick), cfg)


@pytest.mark.parametrize(
    "state,expect",
    [
        ({}, "work"),
        ({"alert": 3}, "alert_s"),
        ({"alert": 2}, "alert_s"),
        ({"alert": 1}, "work"),  # jamming is not an alert
        ({"o2": 300}, "o2_s"),
        ({"o2": 300, "alert": 3}, "o2_s"),  # oxygen beats alert
        ({"life": 100}, "life_s"),
        ({"life": 100, "o2": 300, "alert": 3}, "life_s"),  # life beats everything
        ({"life": 100, "alert": 3}, "life_s"),
    ],
)
def test_safety_preemption_order(state, expect):
    br = safety_brain()
    br.step(ctx(gs(), now=0.0))  # work is running and holding (huge hysteresis)
    assert br.last.skill == "work"
    m = br.step(ctx(gs(**state), now=0.1))
    assert br.last.skill == expect and m.why == expect.split("_")[0] if expect != "work" else m.why == "work"
    assert br.last.preempted == (expect != "work")


def test_preemption_ignores_hysteresis_and_the_advisor_but_is_not_sticky():
    br = safety_brain()
    br.step(ctx(gs(), now=0.0))
    br.step(ctx(gs(alert=3), now=0.1))
    assert br.last.skill == "alert_s" and br.stats["preemptions"] == 1
    br.step(ctx(gs(alert=3), now=0.2))
    assert br.last.skill == "alert_s"
    br.step(ctx(gs(), now=0.3))  # danger over: back to the advisor straight away, despite min_hold_s
    assert br.last.skill == "work" and not br.last.preempted


def test_preemption_survives_an_advisor_that_wants_something_else():
    br = safety_brain(advisor_pick="o2_s")
    br.step(ctx(gs(life=10), now=0.0))
    assert br.last.skill == "life_s"


def test_preempting_skill_must_be_ready_otherwise_the_next_reason_or_the_advisor_decides():
    skills = [Fake("work", move=mv("work")), Fake("life_s", ready=False), Fake("alert_s", move=mv("alert"))]
    br = brain(skills, Fixed("work"), {"safety_map": {"life": "life_s", "oxygen": "alert_s", "alert": "alert_s"}})
    br.step(ctx(gs(life=10, alert=3), now=0.0))
    assert br.last.skill == "alert_s"  # life's skill is not ready; the alert reason's skill is
    br2 = brain(
        [Fake("work", move=mv("work")), Fake("life_s", ready=False)], Fixed("work"), {"safety_map": {"life": "life_s"}}
    )
    br2.step(ctx(gs(life=10), now=0.0))
    assert br2.last.skill == "work" and br2.stats["safety_unhandled"] == 1


def test_oxygen_preemption_can_be_exempted_by_the_running_skill_but_alert_cannot():
    work = Fake("work", move=mv("work"), exempt=True)
    br = brain(
        [work, Fake("o2_s", move=mv("o2")), Fake("alert_s", move=mv("alert"))],
        Fixed("work"),
        {"safety_map": {"oxygen": "o2_s", "alert": "alert_s"}},
    )
    br.step(ctx(gs(), now=0.0))
    br.step(ctx(gs(o2=100), now=0.1))
    assert br.last.skill == "work" and br.stats["oxygen_exempt"] == 1
    br.step(ctx(gs(o2=100, alert=3), now=0.2))
    assert br.last.skill == "alert_s"


def test_frame_label_alert_alone_pre_empts_when_telemetry_is_missing():
    br = safety_brain()
    br.step(Context(None, None, "play", 0.0, 0))
    assert br.last.skill == "work"
    br.step(Context(None, None, "evasion", 0.1, 1))
    assert br.last.skill == "alert_s"


def test_world_state_readings_pre_empt_too():
    br = safety_brain()
    w = SimpleNamespace(player_xyz=(0, 0, 0), alert=0, life=50, max_life=400, o2=1024, stage="s00a", enemies=())
    br.step(Context(None, w, "play", 0.0, 0))
    assert br.last.skill == "life_s"


# -- brain never raises ---------------------------------------------------------------------------------------------------
def test_a_skill_that_raises_is_quarantined_and_another_acts():
    bad, good = Fake("bad", move=RuntimeError("boom")), Fake("good", move=mv("good"))
    br = brain(
        [bad, good], Fixed("bad"), {"min_hold_s": 0.0, "confirm_n": 1, "quarantine_s": 5.0, "fallback": ("good",)}
    )
    m = br.step(ctx(now=0.0))
    assert m.why == "good" and br.stats["skill_errors"] == 1
    n = bad.calls.count("step")
    for t in (1.0, 2.0, 4.9):  # quarantined: never tried again yet
        assert br.step(ctx(now=t)).why == "good"
    assert bad.calls.count("step") == n
    bad.move = mv("bad")  # fixed; quarantine over at 5.0
    br.step(ctx(now=5.1))
    assert br.last.skill == "bad"


@pytest.mark.parametrize(
    "bad_move",
    [
        None,
        "move",
        3,
        tr.Move("move", frozenset(), 0.2),
        tr.Move("move", frozenset({"DPAD_UP"}), float("nan")),
        tr.Move("fly", frozenset({"DPAD_UP"}), 0.1),
        tr.Move("move", frozenset({"NOPE"}), 0.1),
    ],
)
def test_invalid_moves_are_never_returned(bad_move):
    br = brain([Fake("bad", move=bad_move), Fake("good", move=mv("good"))], Fixed("bad"), {"fallback": ("good",)})
    m = br.step(ctx())
    assert m.why == "good" and br.stats["invalid_moves"] == 1


def test_ready_done_observe_hook_and_advisor_exceptions_are_contained():
    flaky = Fake("flaky", ready=RuntimeError("r"), move=mv("flaky"))
    ok = Fake("ok", move=mv("ok"), done=RuntimeError("d"))
    ok.observe = lambda c: (_ for _ in ()).throw(RuntimeError("o"))
    ok.on_enter = lambda c: (_ for _ in ()).throw(RuntimeError("e"))

    class Boom:
        def choose(self, c, cands):
            raise RuntimeError("advisor down")

    br = brain([flaky, ok], Boom(), {"min_hold_s": 0.0, "confirm_n": 1})
    for i in range(5):
        assert br.step(ctx(now=float(i))).kind == "move"
    assert br.stats["ready_errors"] and br.stats["advisor_errors"] and br.stats["hook_errors"]


def test_advisor_returning_a_non_candidate_is_replaced_by_the_rule_choice():
    br = brain([Fake("a", move=mv("a")), Fake("b", move=mv("b"))], Fixed("ghost"))
    assert br.step(ctx()).why == "a" and br.stats["advisor_invalid"] == 1


def test_a_broken_brain_internals_still_return_a_move(monkeypatch):
    br = brain([Fake("a", move=mv("a"))], Fixed("a"), {"fallback": ("a",)})
    monkeypatch.setattr(br, "_ready", lambda c: (_ for _ in ()).throw(RuntimeError("bug")))
    m = br.step(ctx())
    assert m.kind == "move" and br.stats["brain_errors"] == 1
    br2 = brain([], Fixed(None))
    monkeypatch.setattr(br2, "_ready", lambda c: (_ for _ in ()).throw(RuntimeError("bug")))
    assert br2.step(ctx()).kind == "stop"


def test_no_ready_skill_stops_in_play_but_waits_out_a_cutscene_screen():
    br = brain([Fake("a", ready=False)], Fixed(None))
    assert br.step(ctx(label="play")).kind == "stop"
    m = br.step(ctx(label="codec"))
    assert m.kind == "wait" and 0 < m.hold_s <= sb.MAX_WAIT_S
    assert br.step(ctx(label="black")).kind == "wait"


def test_non_terminal_done_move_finishes_that_skill_only_but_terminal_done_passes_through():
    finisher = Fake("fin", move=tr.Move("done", why="reached"))
    other = Fake("other", move=mv("other"))
    br = brain([finisher, other], Fixed("fin"), {"fallback": ("other",)})
    assert br.step(ctx()).why == "other"
    assert br.stats["skill_errors"] == 0 and br.stats["invalid_moves"] == 0
    assert "fin" in [n for n in br.skills] and br._quarantine.get("fin") is None  # finished is not a fault
    term = Fake("term", move=tr.Move("done", why="stage changed"), terminal=True)
    br2 = brain([term, other], Fixed("term"))
    assert br2.step(ctx()).kind == "done"


def test_stop_move_passes_through():
    br = brain([Fake("a", move=tr.Move("stop", why="blocked"))], Fixed("a"))
    assert br.step(ctx()).kind == "stop"


def test_endless_waits_are_cut_off():
    waiter = Fake("w", move=sb.wait(0.3, "settle"))
    mover = Fake("m", move=mv("m"))
    br = brain([waiter, mover], Fixed("w"), {"max_waits": 3, "fallback": ("m",), "quarantine_s": 100.0})
    kinds = [br.step(ctx(now=float(i))).kind for i in range(6)]
    assert kinds[:3] == ["wait"] * 3 and kinds[3] == "move" and kinds[-1] == "move"


def test_combo_moves_pass_through_when_valid_and_are_rejected_when_not():
    ok = sb.combo([sb.Step(frozenset({"EAST"}), 0.1, 0.05)] * 2, "punch punch")
    br = brain([Fake("c", move=ok)], Fixed("c"))
    assert br.step(ctx()) is ok
    bad = sb.ComboMove("combo", frozenset(), 0.0, "empty", ())
    br2 = brain([Fake("c", move=bad), Fake("m", move=mv("m"))], Fixed("c"), {"fallback": ("m",)})
    assert br2.step(ctx()).why == "m"


# -- hooks, episodes, reset -----------------------------------------------------------------------------------------------
def test_enter_and_exit_hooks_bracket_a_skill_and_observe_runs_on_all():
    a, b = Fake("a"), Fake("b")
    br = brain([a, b], Fixed("a", "a", "b"), {"min_hold_s": 0.0, "confirm_n": 1})
    br.step(ctx(now=0.0))
    br.step(ctx(now=1.0))
    br.step(ctx(now=2.0))
    assert a.calls.count("enter") == 1 and a.calls.count("exit") == 1 and b.calls.count("enter") == 1
    assert a.calls.count("observe") == 3 and b.calls.count("observe") == 3
    assert b.calls.index("enter") < b.calls.index("step")


def test_reset_clears_skills_arbiter_quarantine_and_keeps_advisor_learning():
    t = TableAdvisor(alpha=1.0)
    a, bad = Fake("a", move=mv("a")), Fake("bad", move=RuntimeError("x"))
    br = brain([a, bad], t, {"fallback": ("a",)})
    t.update(ctx(), "a", 3.0)
    br.step(ctx(now=0.0))
    br._quarantine["bad"] = 99.0
    a.calls.clear()
    br.reset()
    assert a.calls == ["reset"] and br.arb.active is None and br._quarantine == {} and br._entered is None
    assert t.values  # learned scores survive a run reset
    br.step(ctx(now=0.0))
    assert br.last.skill == "a"


def test_stage_change_resets_skills_and_hysteresis():
    a, b = Fake("a"), Fake("b")
    br = brain([a, b], Fixed("a", "a", "b"), {"min_hold_s": 99.0, "confirm_n": 99})
    br.step(ctx(gs(stage="s00a"), now=0.0))
    a.calls.clear()
    br.step(ctx(gs(stage="s01a"), now=1.0))
    assert "reset" in a.calls and br.stats["stage_changes"] == 1
    assert br.arb.since == 1.0  # a fresh arbitration, not the old hold


def test_undo_tap_reaches_the_active_skill():
    a = Fake("a")
    seen = []
    a.undo_tap = lambda: seen.append(1)
    br = brain([a], Fixed("a"))
    br.undo_tap()  # nothing active yet: no error
    br.step(ctx())
    br.undo_tap()
    assert seen == [1]


# -- registry / builtin integration --------------------------------------------------------------------------------------
def test_brain_defaults_use_the_registered_navigation_skills():
    br = Brain()
    assert {"walk_trail", "goto_point", "flee_along_crumbs"} <= set(br.skills)
    m = br.step(ctx())  # no trail configured: walk_trail not ready, goto has no target, flee not in danger
    assert m.kind == "stop"


def test_brain_with_a_trail_walks_and_flees_on_alert():
    pts = [{"x": i * 1000, "z": 0, "crawl": False} for i in range(10)]
    br = Brain(None, RuleAdvisor(), {"min_hold_s": 0.0}, skill_params={"walk_trail": {"points": pts, "stage": "s00a"}})
    for i in range(6):
        m = br.step(ctx(gs(i * 700, 0), now=i * 0.25))
        assert m.kind in ("move", "tap")
    assert br.last.skill == "walk_trail"
    m = br.step(ctx(gs(4200, 0, alert=3), now=2.0))
    assert br.last.skill == "flee_along_crumbs" and br.last.preempted
    assert m.kind == "move" and "DPAD_LEFT" in m.buttons  # back west along the crumbs
    br.step(ctx(gs(3000, 0), now=3.0))
    assert br.last.skill == "walk_trail"


# -- combos ---------------------------------------------------------------------------------------------------------------
REQUIRED = ("rule_only", "rule_plus_vision", "table_learner", "llm_planner", "nitrogen_policy", "ensemble_vote")


def test_combos_file_is_valid_and_has_the_required_named_combos():
    combos = sbrain.load_combos()
    assert sbrain.validate_combos(combos) == []
    for n in REQUIRED:
        assert n in combos, n
        c = combos[n]
        assert set(sbrain.COMBO_KEYS) <= set(c)
    n = combos["nitrogen_policy"]["models"][0]
    assert "non-commercial" in n["license_note"] and "outside the repo" in n["license_note"]
    assert combos["rule_only"]["models"] == [] and combos["table_learner"]["models"] == []
    assert combos["llm_planner"]["advisor"] == "callable" and combos["ensemble_vote"]["advisor"] == "ensemble"


def test_validate_combos_reports_problems():
    assert sbrain.validate_combos({"x": {"advisor": "rule"}})
    ok = {"advisor": "magic", "skills": ["*"], "perception": "p", "models": [{"role": "r"}], "notes": "n"}
    problems = sbrain.validate_combos({"x": ok, "y": {**ok, "advisor": "ensemble", "models": []}})
    assert (
        any("magic" in p for p in problems)
        and any("model entry" in p for p in problems)
        and any("members" in p for p in problems)
    )
    assert sbrain.validate_combos({"_doc": "ignored"}) == []


@pytest.mark.parametrize("name", REQUIRED)
def test_every_combo_builds_a_brain_that_steps(name):
    br = sbrain.build_brain(name)
    assert br.combo == name and "walk_trail" in br.skills
    m = br.step(ctx(gs(alert=3), now=0.0))
    assert m.kind in ("move", "stop", "tap", "wait", "done")  # a real Move comes back, no exception
    br.reset()


def test_combo_advisor_types():
    assert isinstance(sbrain.build_brain("rule_only").advisor, RuleAdvisor)
    assert isinstance(sbrain.build_brain("rule_plus_vision").advisor, RuleAdvisor)
    assert isinstance(sbrain.build_brain("table_learner").advisor, TableAdvisor)
    llm = sbrain.build_brain("llm_planner").advisor
    assert isinstance(llm, CallableAdvisor) and llm.fn is sbrain.deterministic_stub_planner
    nit = sbrain.build_brain("nitrogen_policy").advisor
    assert isinstance(nit, CallableAdvisor) and nit.fn is None  # no model bundled: nothing pretends to be one
    ens = sbrain.build_brain("ensemble_vote").advisor
    assert isinstance(ens, EnsembleAdvisor) and len(ens.advisors) == 3


def test_combos_accept_external_model_functions():
    def planner(state, cands):
        return "goto_point" if "goto_point" in cands else None

    seen = []

    def policy(state, cands):
        seen.append(1)
        return "walk_trail"

    p = sbrain.build_brain("llm_planner", planner_fn=planner).advisor
    assert p.fn is planner
    n = sbrain.build_brain("nitrogen_policy", policy_fn=policy).advisor
    assert n.fn is policy
    assert n.choose(ctx(), ["walk_trail", "goto_point"]) == "walk_trail" and seen


def test_nitrogen_combo_without_a_model_records_that_it_had_none():
    br = sbrain.build_brain("nitrogen_policy", skill_params={"goto_point": {"x": 5000, "z": 0}})
    for i in range(3):
        br.step(ctx(gs(0, 0), now=float(i)))
    assert br.advisor.stats["no_model"] >= 1


def test_vision_combo_reads_the_frame_label_when_telemetry_is_gone():
    br = sbrain.build_brain("rule_plus_vision")
    br.step(Context(None, None, "play", 0.0, 0))
    assert br.stats["safety_unhandled"] == 0
    m = br.step(Context(None, None, "alert", 0.1, 1))
    # the label raised the alert, but flee has no position, crumb or heading to retreat by and walk_trail has no
    # trail: the brain reports the unhandled safety reason and stops instead of inventing a move
    assert br.stats["safety_unhandled"] == 1 and m.kind == "stop"


def test_ensemble_combo_decides_by_majority_through_the_brain():
    br = sbrain.build_brain("ensemble_vote", registry={"a": Fake("a", move=mv("a")), "b": Fake("b", move=mv("b"))})
    assert br.step(ctx()).kind == "move"
    assert br.last.skill in ("a", "b")


def test_brain_shim_exports_the_public_names():
    import brain as shim

    for n in (
        "Brain",
        "RuleAdvisor",
        "TableAdvisor",
        "CallableAdvisor",
        "Arbiter",
        "EnsembleAdvisor",
        "build_brain",
        "load_combos",
    ):
        assert getattr(shim, n) is getattr(sbrain, n), n


# -- purity while stepping ------------------------------------------------------------------------------------------------
def test_brain_steps_with_clock_and_file_access_disabled(monkeypatch):
    pts = [{"x": i * 1000, "z": 0, "crawl": False} for i in range(10)]
    brains = [
        sbrain.build_brain(n, skill_params={"walk_trail": {"points": pts}, "goto_point": {"x": 9000, "z": 0}})
        for n in REQUIRED
    ]

    def no(*a, **k):
        raise AssertionError("the brain touched the clock or a file")

    for fn in ("time", "monotonic", "perf_counter", "sleep", "process_time"):
        monkeypatch.setattr(time, fn, no)
    monkeypatch.setattr(builtins, "open", no)
    for br in brains:
        for i in range(40):
            c = ctx(gs(i * 150, 0, alert=3 if 20 <= i < 25 else 0), now=i * 0.25, seq=i)
            m = br.step(c)
            assert not sb.move_problems(m), (br.combo, m)
            if i == 10:
                br.advisor.update(c, "walk_trail", 1.0) if hasattr(br.advisor, "update") else None


def test_the_brain_is_deterministic_for_the_same_inputs():
    pts = [{"x": i * 1000, "z": 0, "crawl": False} for i in range(10)]

    def run():
        br = sbrain.build_brain("table_learner", skill_params={"walk_trail": {"points": pts}}, seed=3)
        out = []
        for i in range(40):
            out.append(br.step(ctx(gs(i * 150, 0, alert=3 if 20 <= i < 25 else 0, life=1024 - i * 5), now=i * 0.25)))
        return out

    assert run() == run()


# -- review fixes (all SYNTHETIC) -----------------------------------------------------------------------------------------
def test_callable_advisor_reset_clears_throttle_and_cached_pick_after_a_clock_restart():
    """SYNTHETIC: Brain.reset() with a smaller ctx.now must not reuse a stale pick until the new clock catches up."""
    calls = []

    def fn(state, cands):
        calls.append(state["candidates"])
        return "b"

    adv = CallableAdvisor(fn, every_s=0.5, timeout_s=1.0)
    a, b = Fake("a"), Fake("b")
    br = brain([a, b], adv, {"min_hold_s": 0.0, "confirm_n": 1})
    br.step(ctx(now=100.0))
    n = len(calls)
    br.reset()
    br.step(ctx(now=0.0))
    assert len(calls) == n + 1  # asked again at once, not served from the stale cache


def test_callable_advisor_does_not_reuse_a_pick_when_the_clock_goes_backwards():
    """SYNTHETIC: even without reset(), now < last call time is not 'recent'."""
    calls = []
    adv = CallableAdvisor(lambda s, c: calls.append(1) or c[0], every_s=0.5, timeout_s=1.0)
    adv.choose(ctx(now=100.0), ["a", "b"])
    adv.choose(ctx(now=0.2), ["a", "b"])
    assert len(calls) == 2


def test_brain_reset_closes_the_open_episode_and_learns_the_mean_reward():
    """SYNTHETIC: the reward of the skill running at reset reaches the advisor, as a per-frame mean."""
    t = TableAdvisor(alpha=1.0)
    a = Fake("a")
    br = brain([a], t, {"min_hold_s": 0.0, "confirm_n": 1})
    for i, life in enumerate((1024, 900, 700, 500)):
        br.step(ctx(gs(life=life), now=i))
    br.reset()
    row = t.values[sbrain.default_state_key(ctx(gs()))]
    assert row["a"][1] == 1 and row["a"][0] < 0
    assert row["a"][0] > -5.0 * (1024 - 500) / 1024  # the mean per frame, not the whole sum


def test_build_brain_filters_an_explicit_registry_and_rejects_unknown_skill_names():
    """SYNTHETIC: the combo's skills list applies to an explicit registry; a typo is an error, not a silent drop."""
    combos = {
        "c": {
            "advisor": "rule",
            "skills": ["a"],
            "perception": [],
            "models": [],
            "notes": "",
        }
    }
    a, b = Fake("a"), Fake("b")
    br = sbrain.build_brain("c", combos, registry=[a, b])
    assert sorted(br.skills) == ["a"]
    combos["c"]["skills"] = ["a", "typo"]
    with pytest.raises(ValueError, match="typo"):
        sbrain.build_brain("c", combos, registry=[a, b])
    with pytest.raises(ValueError, match="typo"):
        sbrain.build_brain("c", combos)


def test_validate_combos_checks_ensemble_members():
    """SYNTHETIC: members must be advisor types other than ensemble."""
    c = {
        "advisor": "ensemble",
        "skills": ["*"],
        "perception": [],
        "models": [],
        "notes": "",
        "members": ["rule", "ensemble", "x"],
    }
    bad = sbrain.validate_combos({"e": c})
    assert len(bad) == 2


def test_flee_thresholds_follow_the_arbiter_and_conflicts_are_refused():
    """SYNTHETIC: the brain's safety thresholds and the flee skill's own cannot drift apart."""
    import skills.navigate as nav_skills

    br = Brain(None, None, {"o2_low": 900.0})
    assert br.skills["flee_along_crumbs"].params["o2_low"] == 900.0
    with pytest.raises(ValueError):
        Brain(None, None, {"o2_low": 900.0}, skill_params={"flee_along_crumbs": {"o2_low": 700.0}})
    assert nav_skills.FleeAlongCrumbs  # imported for registration


def test_real_walk_trail_done_reaches_the_runner_through_the_brain_on_a_stage_change():
    """SYNTHETIC: a real WalkTrail driven through Brain.step across a stage change yields kind == done."""
    from skills.navigate import WalkTrail

    wt = WalkTrail({"points": [{"x": 0, "z": -5000}], "stage": "s00a"})
    br = brain([wt], RuleAdvisor())
    assert br.step(ctx(gs(x=0, z=0, stage="s00a"))).kind == "move"
    assert br.step(ctx(gs(x=0, z=0, stage="s01a"), now=1.0)).kind == "done"


def test_enemy_within_is_strictly_below_the_threshold():
    """SYNTHETIC: a distance equal to the threshold does not match."""
    from skills.brain import make_cond

    c = make_cond({"enemy_within": 500})
    w = lambda d: SimpleNamespace(enemies=[SimpleNamespace(dist=d)])  # noqa: E731
    assert c(ctx(world=w(499))) and not c(ctx(world=w(500))) and not c(ctx(world=w(501)))


def test_validate_combos_reports_malformed_entries_instead_of_raising():
    """SYNTHETIC."""
    from skills.brain import validate_combos

    bad = {"a": 5, "b": {"advisor": ["x"], "skills": ["*"], "perception": 1, "models": [3], "notes": ""}}
    problems = validate_combos(bad)
    assert len(problems) >= 2 and all(isinstance(p, str) for p in problems)
