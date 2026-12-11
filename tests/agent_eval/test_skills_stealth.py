"""SYNTHETIC tests for the stealth and world-interaction skills (agent-eval/live/skills/stealth.py): a simulated guard,
simulated oxygen, a simulated item menu and simple kinematics stand in for the game. No game, no input, no clock.
They show the logic is right on synthetic input and the 'never standing still' rule holds; they say nothing about the
live game (every skill is UNVERIFIED)."""

import builtins
import io
import json
import math
import re
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live"), str(ROOT / "src")]

import skills.base as sb  # noqa: E402
import skills.stealth as ss  # noqa: E402
import world_state as ws  # noqa: E402
from skills.base import Context  # noqa: E402

SPEED = 3000.0
NAMES = (
    "crawl_low",
    "avoid_vision_cone",
    "hug_wall_sneak",
    "hide_in_box",
    "heal_when_low",
    "evade_alert",
    "pass_door",
    "take_elevator",
    "skip_codec",
    "water_surface",
)
PARAMS_FILE = ROOT / "game-packs" / "mgs1" / "stealth-params.json"
OWN_FILES = [
    ROOT / "agent-eval" / "live" / "skills" / "stealth.py",
    PARAMS_FILE,
    ROOT / "tests" / "agent_eval" / "test_skills_stealth.py",
    ROOT / "engineering" / "STEALTH-SKILLS.md",
]


def guard(x, z, yaw=0, y=0, alert=0, gid=1):
    return ws.Enemy(id=gid, x=x, y=y, z=z, yaw=yaw, alert=alert)


class Sim:
    """SYNTHETIC world: kinematics, a stance cycle on SOUTH, an item menu (LEFT_SHOULDER opens, DPAD_RIGHT moves the
    cursor, EAST selects), oxygen, guards and doors. One frame = one skill step."""

    def __init__(self, pos=(0.0, 0.0), y=0, stance=0, alert=0, o2=1024, life=1024, items=None, equipped=None, **kw):
        self.pos = list(pos)
        self.y, self.stance, self.alert, self.o2, self.life = y, stance, alert, o2, life
        self.items = dict(items or {})
        self.equipped = equipped
        self.card = kw.get("card")
        self.stage = kw.get("stage", "s00a")
        self.guards = list(kw.get("guards", ()))
        self.doors = list(kw.get("doors", ()))
        self.label = kw.get("label", "play")
        self.wall_x = kw.get("wall_x")  # moving to x > wall_x is blocked
        self.now = 0.0
        self.seq = 0
        self.menu_open, self.cursor = False, 0
        self.stage_after = kw.get("stage_after")  # (time, new stage)
        self.log = []

    def world(self):
        p = (int(self.pos[0]), int(self.y), int(self.pos[1]))
        gs = tuple(
            ws.Enemy(g.id, g.x, g.y, g.z, g.yaw, g.alert, dist=ws.dist2d((p[0], p[2]), (g.x, g.z))) for g in self.guards
        )
        inv = ws.Inventory(item=self.equipped, items=dict(self.items), card_level=self.card, stance=self.stance)
        return ws.WorldState(
            self.now, self.stage, p, 0, self.life, 1024, self.alert, self.o2, inv, gs, tuple(self.doors), ()
        )

    def ctx(self, label=None):
        self.seq += 1
        if self.stage_after and self.now >= self.stage_after[0]:
            self.stage = self.stage_after[1]
        return Context(None, self.world(), label or self.label, self.now, self.seq)

    def apply(self, mv):
        self.log.append(mv)
        if mv.kind == "move":
            k = SPEED * mv.hold_s * (0.7 if len(mv.buttons) == 2 else 1)
            nx = self.pos[0] + sum(ss.AXIS[b][0] for b in mv.buttons) * k
            nz = self.pos[1] + sum(ss.AXIS[b][1] for b in mv.buttons) * k
            if self.wall_x is not None and nx > self.wall_x:
                nx = self.pos[0]
            self.pos = [nx, nz]
            self.now += mv.hold_s + 0.05
        elif mv.kind == "tap":
            self._tap(set(mv.buttons))
            self.now += mv.hold_s + 0.05
        elif mv.kind == "wait":
            self.now += mv.hold_s
        else:
            self.now += 0.05

    def _tap(self, b):
        if b == {"SOUTH"}:
            self.stance = (self.stance + 1) % 3
        elif b == {"LEFT_SHOULDER"}:
            self.menu_open, self.cursor = True, 0
        elif b == {"DPAD_RIGHT"} and self.menu_open:
            self.cursor += 1
        elif b == {"EAST"} and self.menu_open:
            slots = ss.item_slots(self.items)
            name = slots[self.cursor] if self.cursor < len(slots) else None
            self.menu_open, self.cursor = False, 0
            if name == "Ration":
                self.life = min(1024, self.life + 400)
                self.items["Ration"] -= 1
                if self.items["Ration"] <= 0:
                    del self.items["Ration"]
            elif name is not None:
                self.equipped = None if self.equipped == name else name


def drive(skill, sim, n=200, stop_on_done=True, each=None):
    """Run `skill` against `sim` for up to n frames. Returns the Moves."""
    out = []
    for _ in range(n):
        c = sim.ctx()
        skill.observe(c)
        mv = skill.step(c)
        assert sb.move_problems(mv) == [], (mv, sb.move_problems(mv))
        out.append(mv)
        if mv.kind in ("done", "stop") and stop_on_done:
            break
        sim.apply(mv)
        if each:
            each(sim)
    return out


def never_still(moves):
    """Every move acts (buttons or steps), or is done; waits are only the tagged, bounded exceptions."""
    for m in moves:
        if m.kind in ("move", "tap"):
            assert m.buttons, m
        elif m.kind == "combo":
            assert m.steps, m
        elif m.kind == "wait":
            assert m.why.startswith("exception:") and 0 < m.hold_s <= sb.MAX_WAIT_S, m
        else:
            assert m.kind in ("done", "stop"), m


def exposed(sim, params=None):
    cfg = {**ss.CONE_DEFAULTS, **(params or {})}
    p = tuple(sim.pos)
    ms = [ss.exposure_margin(g, p, sim.y, cfg) for g in sim.guards]
    return min(ms) if ms else None


# -- parameters and registry ------------------------------------------------------------------------------------------------
def test_all_skills_registered_with_complete_annotations():
    reg = sb.all()
    for n in NAMES:
        cls = reg[n]
        assert cls.evidence == "UNVERIFIED"
        assert sb.annotation_problems(cls) == []
        assert cls.__module__ == "skills.stealth"


def test_params_json_matches_defaults_exactly():
    d = json.loads(PARAMS_FILE.read_text(encoding="utf-8"))
    assert d["schema"] == ss.PARAMS_SCHEMA == "aether.stealth-params.v1"
    assert set(d["skills"]) == set(NAMES)
    for n in NAMES:
        cls = sb.get(n)
        entries = d["skills"][n]
        assert set(entries) == set(cls.DEFAULTS), n
        for k, e in entries.items():
            assert set(e) == {"value", "unit", "source", "evidence"}, (n, k)
            assert e["evidence"] in sb.EVIDENCE_LABELS and e["evidence"] == "UNVERIFIED"
            assert e["unit"] and e["source"]
            assert e["value"] == cls.DEFAULTS[k], (n, k)


def test_load_params_builds_every_skill_and_rejects_unknown_keys():
    loaded = ss.load_params()
    for n in NAMES:
        s = sb.create(n, loaded[n])
        assert s.params == {**sb.get(n).DEFAULTS, **loaded[n]}
    with pytest.raises(ValueError):
        sb.create("skip_codec", {"nope": 1})
    with pytest.raises(ValueError):
        sb.create("heal_when_low", {"menu": {"open_button": "L1"}})
    with pytest.raises(ValueError):
        sb.create("heal_when_low", {"menu": {"bogus": 1}})


def test_load_params_rejects_another_schema(tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"schema": "something.else", "skills": {}}), encoding="utf-8")
    with pytest.raises(ValueError):
        ss.load_params(f)
    f.write_text(json.dumps({"skills": {}}), encoding="utf-8")
    with pytest.raises(ValueError):
        ss.load_params(f)


def test_owned_files_only_use_the_profile_id_token():
    """Structural check only (no name list lives in the repo): the single allowed 'mgs' token is the profile id."""
    odd = re.compile(r"\bmgs(?!1\b)\w*", re.I)
    for f in OWN_FILES:
        if f.exists() and f != Path(__file__).resolve():
            assert not odd.search(f.read_text(encoding="utf-8")), f


# -- crawl_low -----------------------------------------------------------------------------------------------------------------
SECTION = {"stage": "s00a", "x0": 2000, "z0": -300, "x1": 6000, "z1": 300, "exit": [6000, 0]}


def test_crawl_low_ready_only_near_a_configured_section():
    s = sb.create("crawl_low", {"sections": [SECTION]})
    assert s.ready(Sim((1500, 0)).ctx())  # within lead_in
    assert not s.ready(Sim((-3000, 0)).ctx())
    assert not s.ready(Sim((1500, 0), stage="s01a").ctx())  # another stage
    assert not sb.create("crawl_low").ready(Sim((1500, 0)).ctx())  # nothing configured


def test_crawl_low_goes_prone_walks_through_and_stands_up():
    s = sb.create("crawl_low", {"sections": [SECTION]})
    sim = Sim((1500, 0))
    moves = drive(s, sim, 80)
    never_still(moves)
    assert moves[-1].kind == "done" and s.done(sim.ctx())
    taps = [m for m in moves if m.kind == "tap"]
    assert taps and all(m.buttons == frozenset({"SOUTH"}) for m in taps)
    assert sim.stance == 0 and sim.pos[0] > 6000  # stood up after the section
    assert any(m.kind == "tap" and "-> 2" in m.why for m in moves)  # went prone before the section
    assert len(taps) <= 2 * s.params["max_taps"]


def test_crawl_low_tap_budget_stops_endless_stance_toggling():
    s = sb.create("crawl_low", {"sections": [SECTION], "tap_cooldown_s": 0.0})
    sim = Sim((1500, 0))
    sim.apply = lambda mv: (
        setattr(sim, "now", sim.now + 0.2) or (sim.pos.__setitem__(0, sim.pos[0] + 400) if mv.kind == "move" else None)
    )  # stance never changes: a broken key
    moves = drive(s, sim, 60)
    assert sum(1 for m in moves if m.kind == "tap") <= 2 * s.params["max_taps"]
    never_still(moves)


def test_crawl_low_unreadable_stance_taps_once():
    s = sb.create("crawl_low", {"sections": [SECTION]})
    sim = Sim((1500, 0))
    c = sim.ctx()
    c = Context(None, sim.world().__class__(**{**sim.world().__dict__, "inventory": None}), "play", 0.0, 1)
    assert ss.stance_of(c) is None
    assert s.step(c).kind == "tap"
    c2 = Context(None, c.world, "play", 5.0, 2)
    assert s.step(c2).kind == "move"  # no second tap while the stance cannot be read


# -- avoid_vision_cone ----------------------------------------------------------------------------------------------------------
def test_cone_geometry_facing_toward_and_away():
    cfg = ss.CONE_DEFAULTS
    g = guard(0, 0, yaw=0)  # faces +z
    assert ss.exposure_margin(g, (0, 3000), 0, cfg) <= 0  # straight ahead, in range
    assert ss.exposure_margin(g, (0, -3000), 0, cfg) > 0  # behind
    assert ss.exposure_margin(g, (3000, 0), 0, cfg) > 0  # 90 degrees off (yaw 0 faces +z, +x is 90)
    g2 = guard(0, 0, yaw=1024)  # faces +x
    assert ss.exposure_margin(g2, (3000, 0), 0, cfg) <= 0
    assert ss.exposure_margin(g, (0, 7000), 0, cfg) > 0  # out of range
    assert ss.exposure_margin(g, (0, 300 * -1), 0, cfg) <= 0  # behind but inside min_dist: seen
    assert ss.exposure_margin(guard(0, 0, y=5000), (0, 3000), 0, cfg) > 0  # other floor


def test_avoid_cone_not_ready_when_guard_looks_away_or_alert_is_up():
    s = sb.create("avoid_vision_cone")
    assert not s.ready(Sim((0, 3000), guards=[guard(0, 0, yaw=2048)]).ctx())  # looking at -z
    assert s.ready(Sim((0, 3000), guards=[guard(0, 0, yaw=0)]).ctx())
    assert not s.ready(Sim((0, 3000), guards=[guard(0, 0, yaw=0)], alert=3).ctx())  # evade_alert's job
    assert not s.ready(Sim((0, 3000)).ctx())  # no guards


def test_avoid_cone_sidesteps_out_of_the_cone_and_never_stands_still():
    s = sb.create("avoid_vision_cone")
    sim = Sim((0, 3000), guards=[guard(0, 0, yaw=0)])
    moves = drive(s, sim, 60)
    never_still(moves)
    assert moves[-1].kind == "done"
    assert exposed(sim) >= s.params["clear_margin_deg"]
    assert len(moves) < 40


def test_avoid_cone_inside_min_dist_moves_away():
    s = sb.create("avoid_vision_cone")
    sim = Sim((0, -300), guards=[guard(0, 0, yaw=0)])  # right behind the guard, closer than min_dist
    assert s.ready(sim.ctx())
    moves = drive(s, sim, 60)
    never_still(moves)
    assert moves[-1].kind == "done"
    assert math.hypot(*sim.pos) > 500


def test_avoid_cone_learns_a_blocked_direction():
    s = sb.create("avoid_vision_cone")
    sim = Sim((0, 3000), guards=[guard(0, 0, yaw=0)], wall_x=0)  # cannot go right (+x)
    moves = drive(s, sim, 80)
    never_still(moves)
    assert moves[-1].kind == "done" and exposed(sim) >= s.params["clear_margin_deg"]


def test_avoid_cone_two_guards_picks_a_direction_clear_of_both():
    s = sb.create("avoid_vision_cone")
    sim = Sim((0, 3000), guards=[guard(0, 0, yaw=0, gid=1), guard(6000, 3000, yaw=3072, gid=2)])  # 2nd faces -x
    moves = drive(s, sim, 100)
    never_still(moves)
    assert moves[-1].kind == "done" and exposed(sim) >= s.params["clear_margin_deg"]


# -- hug_wall_sneak ------------------------------------------------------------------------------------------------------------
COVER = {"s00a": [{"x0": -4000, "z0": 1000, "x1": 4000, "z1": 1000}]}


def test_hug_wall_walks_up_to_the_wall_then_slides_away_from_the_guard():
    s = sb.create("hug_wall_sneak", {"cover": COVER})
    sim = Sim((0, 1700), guards=[guard(-6000, 1700, yaw=1024)])
    assert s.ready(sim.ctx())
    moves = drive(s, sim, 120)
    never_still(moves)
    assert moves[-1].kind == "done"
    assert abs(sim.pos[1] - 1000) < 400 and sim.pos[0] > 3000  # slid to the end farther from the guard


def test_hug_wall_not_ready_without_guard_cover_or_when_far():
    s = sb.create("hug_wall_sneak", {"cover": COVER})
    assert not s.ready(Sim((0, 1700)).ctx())  # no guard
    assert not s.ready(Sim((0, 1700), guards=[guard(30000, 0)]).ctx())  # guard far
    assert not s.ready(Sim((0, 9000), guards=[guard(2000, 9000)]).ctx())  # wall out of reach
    assert not sb.create("hug_wall_sneak").ready(Sim((0, 1700), guards=[guard(2000, 1700)]).ctx())  # no cover config


# -- hide_in_box -----------------------------------------------------------------------------------------------------------------
BOX = {"BoxA": 1, "Ration": 2}


def test_hide_in_box_equips_hides_only_while_the_guard_passes_and_takes_it_off():
    s = sb.create("hide_in_box")
    sim = Sim((0, 0), items=BOX, guards=[guard(0, 3000, yaw=2048)])  # guard walks toward the player
    assert s.ready(sim.ctx())

    def walk_guard(sm):
        """The guard approaches while the player is boxed, passes at 2000 units and walks on along +x."""
        g = sm.guards[0]
        if sm.equipped != "BoxA":
            return
        if g.z > 2000:
            sm.guards[0] = ws.Enemy(g.id, g.x, g.y, g.z - 250, g.yaw, 0)
        else:
            sm.guards[0] = ws.Enemy(g.id, g.x + 800, g.y, g.z, g.yaw, 0)

    moves = drive(s, sim, 200, each=walk_guard)
    never_still(moves)
    assert moves[-1].kind == "done"
    assert sim.equipped is None  # box taken off again
    waits = [m for m in moves if m.kind == "wait" and "hidden" in m.why]
    assert waits, "never hid"
    assert sum(w.hold_s for w in waits) <= s.params["hide_max_s"] + 1.0


def test_hide_in_box_is_time_bounded_when_the_guard_never_leaves():
    s = sb.create("hide_in_box", {"hide_max_s": 3.0})
    sim = Sim((0, 0), items=BOX, guards=[guard(0, 3200, yaw=2048)])  # stays near but outside kick distance
    moves = drive(s, sim, 400)
    never_still(moves)
    assert moves[-1].kind == "done"
    hidden = sum(m.hold_s for m in moves if m.kind == "wait" and "hidden" in m.why)
    assert 2.0 <= hidden <= 3.0 + 0.7
    assert sim.equipped is None


def test_hide_in_box_gives_up_on_alert_or_a_close_guard():
    s = sb.create("hide_in_box")
    sim = Sim((0, 0), items=BOX, guards=[guard(0, 3000, yaw=2048)])
    for _ in range(12):  # equip plan runs
        sim.apply(s.step(sim.ctx()))
    sim.alert = 3
    assert s.step(sim.ctx()).kind == "done"
    s2 = sb.create("hide_in_box")
    sim2 = Sim((0, 0), items=BOX, guards=[guard(0, 3000, yaw=2048)])
    for _ in range(12):
        sim2.apply(s2.step(sim2.ctx()))
    sim2.guards = [guard(0, 900)]  # within kick_dist
    assert s2.step(sim2.ctx()).kind == "done"


def test_hide_in_box_not_ready_without_a_box_or_when_the_guard_is_far_or_alert():
    s = sb.create("hide_in_box")
    g = [guard(0, 3000, yaw=2048)]
    assert not s.ready(Sim((0, 0), items={"Ration": 1}, guards=g).ctx())
    assert not s.ready(Sim((0, 0), items=BOX, guards=[guard(0, 20000)]).ctx())
    assert not s.ready(Sim((0, 0), items=BOX, guards=g, alert=3).ctx())
    assert not s.ready(Sim((0, 0), items=BOX, guards=[guard(0, 4000, yaw=0)]).ctx())  # facing away, not close


# -- the item-menu plan --------------------------------------------------------------------------------------------------------
def test_plan_item_menu_cursor_math_and_expectations():
    items = {"Scope": 1, "BoxA": 1, "Ration": 2, "Card": 1}
    plan = ss.plan_item_menu("Ration", items)
    assert [p.name for p in plan] == ["open_item_menu", "cursor_1", "cursor_2", "select_item"]
    assert plan[0].buttons == frozenset({"LEFT_SHOULDER"}) and plan[-1].buttons == frozenset({"EAST"})
    assert all(p.expect is None for p in plan)  # key map and labels UNVERIFIED -> nothing is checked by default
    assert ss.plan_item_menu("Medicine", items) == []
    m = {"menu_label": "item_menu", "play_label": "play", "close_button": "LEFT_SHOULDER", "cursor_start": "equipped"}
    plan2 = ss.plan_item_menu("Ration", items, equipped="BoxA", menu=m)
    assert [p.name for p in plan2] == ["open_item_menu", "cursor_1", "select_item", "close_item_menu"]
    assert plan2[0].expect == "item_menu" and plan2[-1].expect == "play" and plan2[-2].expect == "item_menu"
    assert ss.plan_item_menu("Card", items, menu={"max_steps": 2}) == []


def test_plan_runner_fails_instead_of_pressing_on_when_the_expected_state_never_shows():
    steps = [ss.PlanStep("open", frozenset({"LEFT_SHOULDER"}), expect="item_menu", timeout_s=1.0)]
    r = ss.PlanRunner(steps)
    out = []
    for i in range(30):
        c = Context(None, None, "play", i * 0.2, i)
        mv = r.step(c)
        if mv is None:
            break
        out.append(mv)
    assert r.failed and sum(1 for m in out if m.kind == "tap") == 1
    for m in out:
        assert m.kind in ("tap", "wait") and (m.kind == "tap" or m.why.startswith("exception:"))


def test_plan_runner_advances_when_the_expected_label_shows():
    steps = [ss.PlanStep("a", frozenset({"EAST"}), expect="item_menu"), ss.PlanStep("b", frozenset({"EAST"}))]
    r = ss.PlanRunner(steps)
    assert r.step(Context(None, None, "play", 0.0, 1)).kind == "tap"
    assert r.step(Context(None, None, "item_menu", 0.5, 2)).kind == "tap"  # advanced to b
    assert r.step(Context(None, None, "play", 1.0, 3)) is None and r.finished


# -- heal_when_low ---------------------------------------------------------------------------------------------------------------
def test_heal_ready_conditions():
    s = sb.create("heal_when_low")
    assert s.ready(Sim(life=300, items={"Ration": 2}).ctx())
    assert not s.ready(Sim(life=900, items={"Ration": 2}).ctx())  # healthy
    assert not s.ready(Sim(life=300, items={"BoxA": 1}).ctx())  # nothing to use
    assert not s.ready(Sim(life=300, items={"Ration": 2}, guards=[guard(0, 4000)]).ctx())  # guard near
    assert s.ready(Sim(life=300, items={"Ration": 2}, guards=[guard(0, 20000)]).ctx())
    assert not s.ready(Sim(life=300, items={"Ration": 2}, alert=3).ctx())


def test_heal_uses_the_ration_through_the_menu_plan_once():
    s = sb.create("heal_when_low")
    sim = Sim(life=300, items={"Scope": 1, "Ration": 2})
    moves = drive(s, sim, 40)
    never_still(moves)
    assert moves[-1].kind == "done" and s.done(sim.ctx())
    assert sim.life > 300 and sim.items["Ration"] == 1  # the simulated menu applied the plan
    for _ in range(5):  # outcome is judged later from life and the count
        sim.now += 1.0
        s.observe(sim.ctx())
    assert s.outcome == "ok"


def test_heal_attempts_are_bounded_and_cooldown_applies():
    s = sb.create("heal_when_low", {"max_attempts": 1, "cooldown_s": 20.0})
    sim = Sim(life=100, items={"Ration": 1})
    drive(s, sim, 40)
    sim.life, sim.items = 100, {"Ration": 3}
    sim.now += 1.0
    assert not s.ready(sim.ctx())  # attempts spent
    s2 = sb.create("heal_when_low", {"max_attempts": 3, "cooldown_s": 20.0})
    sim2 = Sim(life=100, items={"Ration": 3})
    drive(s2, sim2, 40)
    sim2.life = 100
    assert not s2.ready(sim2.ctx())  # cooldown
    sim2.now += 25.0
    assert s2.ready(sim2.ctx())


# -- evade_alert -----------------------------------------------------------------------------------------------------------------
def test_evade_alert_runs_away_until_the_alert_clears():
    s = sb.create("evade_alert")
    sim = Sim((0, 0), alert=3, guards=[guard(-2000, 0, alert=255)])
    assert s.ready(sim.ctx())

    def sim_alert(sm):
        d = math.hypot(sm.pos[0] + 2000, sm.pos[1])
        sm.alert = 3 if d < 7000 else 0  # the guard loses the player beyond 7000 units

    moves = drive(s, sim, 100, each=sim_alert)
    never_still(moves)
    assert moves[-1].kind == "done" and sim.alert == 0
    assert sim.pos[0] > 0  # away from a guard that stood to the left
    assert not s.ready(sim.ctx())


def test_evade_alert_ready_levels_and_label_fallback():
    s = sb.create("evade_alert")
    assert not s.ready(Sim(alert=0).ctx())
    assert s.ready(Sim(alert=2).ctx())
    assert s.ready(Sim(alert=0).ctx("alert"))  # the screen label alone


def test_evade_alert_prefers_cover_that_is_farther_from_the_guards():
    s = sb.create("evade_alert", {"cover_points": {"s00a": [[0, 3000], [-3000, 0]]}})
    sim = Sim((0, 0), alert=3, guards=[guard(-2000, 0)])
    mv = s.step(sim.ctx())
    assert mv.kind == "move" and "cover" in mv.why and "DPAD_DOWN" in mv.buttons  # (0, 3000), not toward the guard


def test_evade_alert_slides_around_a_wall_and_has_a_time_budget():
    s = sb.create("evade_alert", {"max_s": 5.0})
    sim = Sim((0, 0), alert=3, guards=[guard(-2000, 0)], wall_x=500)  # cannot go right past 500
    moves = drive(s, sim, 200, each=lambda sm: None)  # the alert never clears
    never_still(moves)
    assert moves[-1].kind == "done" and "time budget" in moves[-1].why
    assert math.hypot(sim.pos[0] + 2000, sim.pos[1]) > 2500  # got farther away by sliding


def test_evade_alert_without_guards_retraces_clear_crumbs_else_gives_up():
    s = sb.create("evade_alert")
    sim = Sim((0, 0))
    for i in range(6):  # walked right while clear
        sim.pos = [i * 400.0, 0.0]
        s.observe(sim.ctx())
    sim.alert = 2
    mv = s.step(sim.ctx())
    assert mv.kind == "move" and "DPAD_LEFT" in mv.buttons
    assert sb.create("evade_alert").step(Sim(alert=3).ctx()).kind == "done"


# -- pass_door ---------------------------------------------------------------------------------------------------------------------
DOOR = ws.Door(id=7, x=3000, y=0, z=0)


def test_pass_door_checks_the_card_level_against_the_injected_requirement():
    s = sb.create("pass_door", {"requirements": {"7": 2}})
    assert not s.ready(Sim((0, 0), doors=[DOOR], card=1, items={"Card": 1}, equipped="Card").ctx())
    assert "below" in s.blocked_reason
    assert s.ready(Sim((0, 0), doors=[DOOR], card=2, items={"Card": 1}, equipped="Card").ctx())
    assert s.ready(Sim((0, 0), doors=[DOOR], card=3, items={"Card": 1}, equipped="Card").ctx())  # higher card opens it
    assert not s.ready(Sim((0, 0), doors=[DOOR], card=None, items={"Card": 1}).ctx())  # level unknown
    assert not sb.create("pass_door").ready(Sim((0, 0), doors=[DOOR], card=2).ctx())  # requirement unknown
    s0 = sb.create("pass_door")
    assert not s0.ready(Sim((0, 0), doors=[DOOR], card=2).ctx()) and "unknown" in s0.blocked_reason
    assert sb.create("pass_door", {"requirements": {"7": 0}}).ready(Sim((0, 0), doors=[DOOR]).ctx())  # no card needed
    assert not s.ready(Sim((0, 0), doors=[ws.Door(id=7, x=30000, y=0, z=0)], card=2, equipped="Card").ctx())  # far
    s2 = sb.create("pass_door", {"requirements": {"s00a@3000,0": 1}})
    assert s2.ready(Sim((0, 0), doors=[DOOR], card=1, equipped="Card", items={"Card": 1}).ctx())  # stage@x,z key
    s3 = sb.create("pass_door")
    d3 = ws.Door(id=9, x=3000, y=0, z=0, card_level=1)  # the profile's own table
    assert s3.ready(Sim((0, 0), doors=[d3], card=1, equipped="Card", items={"Card": 1}).ctx())


def test_pass_door_walks_through_with_the_card_already_equipped():
    s = sb.create("pass_door", {"requirements": {"7": 2}})
    sim = Sim((0, 0), doors=[DOOR], card=2, items={"Card": 1}, equipped="Card")
    moves = drive(s, sim, 80)
    never_still(moves)
    assert moves[-1].kind == "done" and s.done(sim.ctx())
    assert not any(m.kind == "tap" for m in moves)
    assert sim.pos[0] > 3000 + s.params["through_dist"] - s.params["reach"] - 1000


def test_pass_door_equips_the_card_through_the_menu_first():
    s = sb.create("pass_door", {"requirements": {"7": 2}})
    sim = Sim((0, 0), doors=[DOOR], card=2, items={"Scope": 1, "Card": 1}, equipped="Scope")
    moves = drive(s, sim, 100)
    never_still(moves)
    taps = [i for i, m in enumerate(moves) if m.kind == "tap"]
    walks = [i for i, m in enumerate(moves) if m.kind == "move"]
    assert taps and walks and max(taps) < min(walks)  # menu plan before the walk
    assert sim.equipped == "Card" and moves[-1].kind == "done"


def test_pass_door_gives_up_after_its_time_budget():
    s = sb.create("pass_door", {"requirements": {"7": 0}, "timeout_s": 2.0})
    sim = Sim((0, 0), doors=[DOOR], wall_x=1000)  # a wall in the way
    moves = drive(s, sim, 200)
    never_still(moves)
    assert moves[-1].kind == "done" and s.failed == "timeout"


def test_pass_door_stops_on_a_stage_change():
    s = sb.create("pass_door", {"requirements": {"7": 0}})
    sim = Sim((0, 0), doors=[DOOR], stage_after=(1.0, "s00b"))
    moves = drive(s, sim, 80)
    assert moves[-1].kind == "done" and s.done(sim.ctx())


# -- take_elevator -----------------------------------------------------------------------------------------------------------------
LIFT = {"s00a": {"entry": [0, 0], "inside": [0, -1500], "choice": "DPAD_UP"}}


def test_take_elevator_walks_in_presses_the_panel_and_rides_until_the_stage_changes():
    s = sb.create("take_elevator", {"elevators": LIFT, "ride_s": 6.0})
    sim = Sim((0, 2500), stage_after=(9.0, "s00b"))
    assert s.ready(sim.ctx())
    moves = drive(s, sim, 200)
    never_still(moves)
    assert moves[-1].kind == "done" and s.done(sim.ctx())
    taps = [m.buttons for m in moves if m.kind == "tap"]
    assert taps == [frozenset({"EAST"}), frozenset({"DPAD_UP"}), frozenset({"EAST"})]
    first_tap = next(i for i, m in enumerate(moves) if m.kind == "tap")
    assert all(m.kind == "move" for m in moves[:first_tap])  # walked in first
    assert sim.pos[1] < -1000
    assert any(m.kind == "wait" and "ride" in m.why for m in moves)


def test_take_elevator_ride_is_bounded_and_not_ready_without_a_lift():
    s = sb.create("take_elevator", {"elevators": LIFT, "ride_s": 2.0})
    sim = Sim((0, 0))
    moves = drive(s, sim, 200)  # the stage never changes
    never_still(moves)
    assert moves[-1].kind == "done" and "ride time" in moves[-1].why
    assert not sb.create("take_elevator").ready(Sim((0, 0)).ctx())
    assert not sb.create("take_elevator", {"elevators": LIFT}).ready(Sim((0, 0), stage="s05a").ctx())


# -- skip_codec ------------------------------------------------------------------------------------------------------------------
def test_skip_codec_taps_east_only_when_the_label_is_up_and_the_player_is_still():
    s = sb.create("skip_codec")
    sim = Sim((100, 100), label="play")
    for _ in range(5):  # still, but in play: never tap the action key
        s.observe(sim.ctx())
        assert not s.ready(sim.ctx())
        sim.now += 0.3
    sim.label = "codec"
    s.observe(sim.ctx())
    assert s.ready(sim.ctx())  # the player has been still long enough
    mv = s.step(sim.ctx())
    assert mv.kind == "tap" and mv.buttons == frozenset({"EAST"}) and mv.hold_s > 0
    sim.label = "play"
    assert s.done(sim.ctx()) and s.step(sim.ctx()).kind == "done"


def test_skip_codec_refuses_while_the_player_is_moving_and_for_the_continue_screen():
    s = sb.create("skip_codec")
    sim = Sim((0, 0), label="black")
    for _i in range(6):
        sim.pos[0] += 300  # moving
        sim.now += 0.2
        s.observe(sim.ctx())
        assert not s.ready(sim.ctx())
        mv = s.step(sim.ctx())
        assert mv.kind != "tap"
    sim.label = "continue"
    assert not s.ready(sim.ctx())


def test_skip_codec_without_position_only_for_the_codec_label_and_bounded():
    s = sb.create("skip_codec", {"max_taps": 5})
    nopos = Context(None, None, "black", 1.0, 1)
    assert not s.ready(nopos)
    cod = Context(None, None, "codec", 1.0, 1)
    assert s.ready(cod)
    taps = 0
    for i in range(20):
        mv = s.step(Context(None, None, "codec", 1.0 + i, i))
        if mv.kind == "tap":
            taps += 1
    assert taps == 5 and not s.ready(cod)  # gave up after max_taps in a row


# -- water_surface ---------------------------------------------------------------------------------------------------------------
def test_water_surface_retraces_the_way_in_when_oxygen_drops_and_stops_when_refilled():
    s = sb.create("water_surface")
    sim = Sim((0, 0), y=0)
    for i in range(10):  # dive in along +x, oxygen still high
        sim.pos = [i * 400.0, 0.0]
        sim.y = -200 * i
        sim.o2 = 1024 - 10 * i
        s.observe(sim.ctx())
    sim.o2 = 600  # now low
    assert s.ready(sim.ctx())

    def swim(sm):
        sm.o2 = max(0, sm.o2 - 5)
        if sm.pos[0] < 400:  # reached the surface end: oxygen refills
            sm.o2 = 1024
            sm.y = 0

    moves = drive(s, sim, 200, each=swim)
    never_still(moves)
    assert moves[-1].kind == "done"
    assert sim.pos[0] < 500 and sim.o2 >= s.params["o2_refill"]
    assert not s.ready(sim.ctx())


def test_water_surface_not_ready_with_enough_oxygen_or_unknown_oxygen():
    s = sb.create("water_surface")
    assert not s.ready(Sim(o2=1024).ctx())
    assert not s.ready(Sim(o2=None).ctx())
    assert s.ready(Sim(o2=500).ctx())


def test_water_surface_uses_surface_points_without_crumbs_and_gives_up_with_nothing():
    s = sb.create("water_surface", {"surface_points": {"s00a": [[0, -3000]]}})
    sim = Sim((0, 0), o2=500, y=-3000)
    mv = s.step(sim.ctx())
    assert mv.kind == "move" and mv.buttons == frozenset({"DPAD_UP"})
    s2 = sb.create("water_surface")
    assert s2.step(Sim((0, 0), o2=500).ctx()).kind == "done"


def test_water_surface_reads_oxygen_from_telemetry_too():
    import telemetry as tl

    s = sb.create("water_surface")
    g = tl.GameState(0.0, stage="s00a", x=0, y=-100, z=0, life=1024, max_life=1024, alert=0, raw={"o2": 400})
    assert s.ready(Context(g, None, "play", 0.0, 1))


# -- the rules that hold for every skill -----------------------------------------------------------------------------------------------
def test_every_skill_survives_empty_and_hostile_contexts_without_standing_still():
    nan = float("nan")
    ctxs = [
        Context(),
        Context(None, None, "black", 0.0, 1),
        Context(None, ws.WorldState(), "play", 0.0, 2),
        Context(None, ws.WorldState(player_xyz=(nan, 0, nan), o2=nan, alert=nan, life=nan, max_life=0), "play", 0.0, 3),
        Sim((0, 0), alert=3, o2=100, life=10, guards=[ws.Enemy(id=1)]).ctx(),  # a guard with no position
    ]
    for n in NAMES:
        s = sb.create(n)
        for c in ctxs:
            for fn in (s.ready, s.done):
                assert isinstance(fn(c), bool)
            s.observe(c)
            mv = s.step(c)
            assert sb.move_problems(mv) == [], (n, mv)
            assert mv.kind in ("done", "stop") or mv.buttons or getattr(mv, "steps", ()), (n, mv)


def test_skills_are_pure_no_clock_no_file_no_process(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a skill touched the clock or a file")

    skills = {n: sb.create(n) for n in NAMES}
    sim = Sim((0, 0), alert=3, o2=500, life=200, items={"BoxA": 1, "Ration": 1}, guards=[guard(0, 3000, yaw=2048)])
    sim.label = "codec"
    for t in ("time", "monotonic", "perf_counter", "sleep"):
        monkeypatch.setattr(time, t, boom)
    monkeypatch.setattr(builtins, "open", boom)
    monkeypatch.setattr(io, "open", boom)
    monkeypatch.setattr(Path, "read_text", boom)
    monkeypatch.setattr(Path, "open", boom)
    for s in skills.values():
        for _ in range(3):
            c = sim.ctx()
            s.observe(c)
            s.ready(c)
            s.step(c)
            s.done(c)
        s.reset()


# -- play labels ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("label", ["dock_spawn", "alert", "evasion", "play", None])
def test_play_frames_do_not_block_the_skills(label):
    """SYNTHETIC: the labels the scene watcher emits during play must not make a skill refuse (alert is gated by alert_level)."""
    sim = Sim((0, 0), items=BOX, o2=500, guards=[guard(0, 1200, yaw=2048)], doors=[DOOR], card=0, label=label)
    c = sim.ctx(label)
    assert ss.is_play(c)
    assert sb.create("water_surface", {"surface_points": {"s00a": [[0, -3000]]}}).ready(c)
    assert sb.create("take_elevator", {"elevators": {"s00a": {"entry": [0, 0], "inside": [100, 0]}}}).ready(c)
    assert sb.create("pass_door", {"requirements": {"7": 0}}).ready(c)
    if label not in ("alert", "evasion"):  # these two raise alert_level, which gates hide_in_box and avoid_vision_cone
        assert sb.create("hide_in_box").ready(c)
        assert sb.create("avoid_vision_cone").ready(c)


@pytest.mark.parametrize("label", ["black", "continue", "codec", "no_radar"])
def test_non_play_frames_block_the_skills(label):
    sim = Sim((0, 0), items=BOX, o2=500, guards=[guard(0, 1200, yaw=2048)], doors=[DOOR], card=0, label=label)
    c = sim.ctx(label)
    assert not ss.is_play(c)
    for name, prm in (
        ("water_surface", {"surface_points": {"s00a": [[0, -3000]]}}),
        ("take_elevator", {"elevators": {"s00a": {"entry": [0, 0], "inside": [100, 0]}}}),
        ("pass_door", {"requirements": {"7": 0}}),
        ("hide_in_box", {}),
        ("avoid_vision_cone", {}),
        ("crawl_low", {"sections": [SECTION]}),
    ):
        assert not sb.create(name, prm).ready(c), name


# -- exposure_margin details --------------------------------------------------------------------------------------------------
def test_guard_on_another_floor_is_not_a_threat_even_when_close_horizontally():
    cfg = ss.CONE_DEFAULTS
    g = guard(0, 0, yaw=0, y=5000)
    assert ss.exposure_margin(g, (0, 300), 0, cfg) > 0  # 300 units away horizontally but 5000 above
    assert not sb.create("avoid_vision_cone").ready(Sim((0, 300), y=0, guards=[g]).ctx())
    assert not sb.create("hide_in_box").ready(Sim((0, 300), y=0, items=BOX, guards=[g]).ctx())


def test_exposure_margin_uses_the_guards_own_vision_len_and_survives_a_zero_distance():
    cfg = ss.CONE_DEFAULTS
    near = ws.Enemy(1, 0, 0, 0, 0, 0, vision_len=1000)  # sees 1000 + 2000 margin
    assert ss.exposure_margin(near, (0, 2500), 0, cfg) <= 0
    assert ss.exposure_margin(near, (0, 3500), 0, cfg) > 0
    far = ws.Enemy(1, 0, 0, 0, 0, 0, vision_len=5000)  # 7000 with the margin: 6500 is still inside
    assert ss.exposure_margin(far, (0, 6500), 0, cfg) <= 0
    on_top = {**cfg, "min_dist": 0}
    assert isinstance(ss.exposure_margin(guard(0, 0, yaw=0), (0, 0), 0, on_top), float)  # bearing is None: no TypeError


# -- a skill can run again in the same stage (two episodes) ----------------------------------------------------------------------
def test_evade_alert_second_alert_episode_gets_a_fresh_time_budget():
    s = sb.create("evade_alert")
    sim = Sim((0, 0), alert=3, guards=[guard(0, 2000)])
    sim.now = 10.0
    first = drive(s, sim, 400, each=lambda sm: None)
    assert first[-1].kind == "done"  # time budget used (alert never clears)
    assert sim.now - 10.0 >= s.params["max_s"]
    sim.alert, sim.now = 0, sim.now + 5.0
    c = sim.ctx()
    s.observe(c)  # the alert cleared
    sim.alert, sim.now = 3, sim.now + 100.0
    sim.guards = [guard(sim.pos[0], sim.pos[1] + 2000)]
    assert s.ready(sim.ctx())
    second = drive(s, sim, 3)
    assert second[0].kind == "move", second[0]  # not an instant 'done'


def test_evade_alert_budget_also_resets_when_the_alert_clears_without_observe():
    s = sb.create("evade_alert")
    sim = Sim((0, 0), alert=3, guards=[guard(0, 2000)])
    drive(s, sim, 5)
    sim.alert = 0
    assert s.step(sim.ctx()).kind == "done"
    sim.alert, sim.now = 3, sim.now + 500.0
    assert s.step(sim.ctx()).kind == "move"


def test_hug_wall_second_wall_in_the_same_stage_uses_the_nearest_wall():
    cover = {
        "s00a": [
            {"x0": -4000, "z0": 1000, "x1": 4000, "z1": 1000},
            {"x0": 46000, "z0": 1000, "x1": 54000, "z1": 1000},
        ]
    }
    s = sb.create("hug_wall_sneak", {"cover": cover})
    sim = Sim((0, 1700), guards=[guard(-6000, 1700, yaw=1024)])
    first = drive(s, sim, 150)
    assert first[-1].kind == "done" and sim.pos[0] > 3000
    sim.pos, sim.guards = [50000.0, 1700.0], [guard(44000, 1700, yaw=1024)]
    assert s.ready(sim.ctx())
    second = drive(s, sim, 150)
    never_still(second)
    assert second[-1].kind == "done"
    assert sim.pos[0] > 53000 and abs(sim.pos[1] - 1000) < 400  # walked the SECOND wall, not back to the first


def test_hug_wall_does_not_restart_on_the_wall_it_just_finished():
    s = sb.create("hug_wall_sneak", {"cover": COVER})
    sim = Sim((0, 1700), guards=[guard(-6000, 1700, yaw=1024)])
    drive(s, sim, 150)
    sim.guards = [guard(sim.pos[0] - 3000, sim.pos[1], yaw=1024)]  # guard still near
    assert not s.ready(sim.ctx())  # the wall is spent while the guard stays near
    far = Sim((sim.pos[0], sim.pos[1]), guards=[guard(30000, 0)])
    s.observe(far.ctx())  # guard clear: forgotten
    assert s.ready(Sim((0, 1700), guards=[guard(-3000, 1700, yaw=1024)]).ctx())


def _hide_pass(sim, s, n=200):
    def walk_guard(sm):
        g = sm.guards[0]
        if sm.equipped != "BoxA":
            return
        if g.z > 2000:
            sm.guards[0] = ws.Enemy(g.id, g.x, g.y, g.z - 250, g.yaw, 0)
        else:
            sm.guards[0] = ws.Enemy(g.id, g.x + 800, g.y, g.z, g.yaw, 0)

    return drive(s, sim, n, each=walk_guard)


def test_hide_in_box_handles_a_second_guard_pass_after_the_cooldown_only():
    s = sb.create("hide_in_box", {"cooldown_s": 20.0})
    sim = Sim((0, 0), items=BOX, guards=[guard(0, 3000, yaw=2048)])
    first = _hide_pass(sim, s)
    assert first[-1].kind == "done" and s.done(sim.ctx()) and sim.equipped is None
    sim.guards = [guard(0, 3000, yaw=2048)]
    assert not s.ready(sim.ctx())  # cooldown
    sim.now += 25.0
    assert s.ready(sim.ctx())  # cooldown passed: a new episode is allowed
    second = _hide_pass(sim, s)
    never_still(second)
    assert any(m.kind == "tap" for m in second) and any(m.kind == "wait" and "hidden" in m.why for m in second)
    assert second[-1].kind == "done" and sim.equipped is None


def test_hide_in_box_stays_done_when_nothing_new_triggers_it():
    s = sb.create("hide_in_box")
    sim = Sim((0, 0), items=BOX, guards=[guard(0, 3000, yaw=2048)])
    _hide_pass(sim, s)
    sim.guards = []
    sim.now += 100.0
    assert s.step(sim.ctx()).kind == "done"
    assert sim.equipped is None


DOOR2 = ws.Door(id=8, x=40000, y=0, z=0)


def test_pass_door_handles_a_second_door_in_the_same_stage():
    s = sb.create("pass_door", {"requirements": {"7": 0, "8": 0}})
    sim = Sim((0, 0), doors=[DOOR, DOOR2])
    first = drive(s, sim, 120)
    assert first[-1].kind == "done" and sim.pos[0] > 3000
    assert not s.ready(sim.ctx())  # the first door is spent, the second is far
    sim.pos = [38000.0, 0.0]
    s.observe(sim.ctx())
    assert s.ready(sim.ctx())
    second = drive(s, sim, 120)
    never_still(second)
    assert second[-1].kind == "done" and sim.pos[0] > 40000


def test_pass_door_does_not_pick_the_same_door_again_right_after_passing_it():
    s = sb.create("pass_door", {"requirements": {"7": 0}})
    sim = Sim((0, 0), doors=[DOOR])
    drive(s, sim, 120)
    assert not s.ready(sim.ctx())
    assert s.step(sim.ctx()).kind == "done"


def test_crawl_low_handles_a_second_section_in_the_same_stage():
    sec2 = {"stage": "s00a", "x0": 30000, "z0": -300, "x1": 34000, "z1": 300, "exit": [34000, 0]}
    s = sb.create("crawl_low", {"sections": [SECTION, sec2]})
    sim = Sim((1500, 0))
    first = drive(s, sim, 100)
    assert first[-1].kind == "done" and sim.pos[0] > 6000 and sim.stance == 0
    assert not s.ready(sim.ctx())  # the first section is spent
    sim.pos = [29500.0, 0.0]
    s.observe(sim.ctx())
    assert s.ready(sim.ctx())
    second = drive(s, sim, 100)
    never_still(second)
    assert second[-1].kind == "done" and sim.pos[0] > 34000 and sim.stance == 0
    assert any(m.kind == "tap" for m in second)


# -- water_surface and skip_codec details -------------------------------------------------------------------------------------------
def test_water_surface_has_no_height_parameter_and_ignores_height():
    assert "surface_y" not in sb.get("water_surface").DEFAULTS
    with pytest.raises(ValueError):
        sb.create("water_surface", {"surface_y": -1000})
    s = sb.create("water_surface", {"surface_points": {"s00a": [[0, -3000]]}})
    sim = Sim((0, 0), y=500, o2=500)  # high above any surface but short of oxygen: the skill still acts
    assert s.ready(sim.ctx())
    assert s.step(sim.ctx()).kind == "move"


def test_skip_codec_settle_waits_are_bounded():
    s = sb.create("skip_codec", {"max_settle_waits": 3})
    sim = Sim((0, 0), label="codec")
    out = []
    for _ in range(20):  # the label stays up while the position keeps changing
        sim.pos[0] += 500
        sim.now += 0.2
        c = sim.ctx()
        s.observe(c)
        out.append(s.step(c))
    kinds = [m.kind for m in out]
    assert kinds.count("wait") == 3 and kinds[-1] == "done"
    never_still(out)
    s.observe(Sim((0, 0), label="play").ctx())  # label gone: budget renewed
    sim2 = Sim((0, 0), label="codec")
    sim2.pos[0] += 500
    sim2.now += 0.2
    assert s.step(sim2.ctx()).kind == "wait"


def test_skills_reset_returns_them_to_a_fresh_state():
    s = sb.create("hide_in_box")
    sim = Sim((0, 0), items=BOX, guards=[guard(0, 3000, yaw=2048)])
    for _ in range(4):
        sim.apply(s.step(sim.ctx()))
    assert s._phase != "idle"
    s.reset()
    assert s._phase == "idle" and s._plan is None


def test_brain_can_run_the_stealth_skills_without_error():
    from brain import Brain  # noqa: PLC0415

    reg = {n: sb.get(n) for n in NAMES}
    b = Brain(reg, None, None, skill_params={"avoid_vision_cone": {}})
    sim = Sim((0, 3000), guards=[guard(0, 0, yaw=0)])
    for _ in range(6):
        mv = b.step(sim.ctx())
        assert sb.move_problems(mv) == []
        sim.apply(mv)
