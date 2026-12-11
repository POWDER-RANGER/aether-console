"""SYNTHETIC tests for the combat skills (agent-eval/live/skills/combat.py): a tiny simulated guard (position, yaw,
vision cone, a counter that alerts it when the player stays in the cone) and a simulated player stand in for the
game. No game, no input, no clock. They show the logic is correct on synthetic input and say nothing about the live
game: every parameter stays UNVERIFIED until the live calibration session in engineering/COMBAT-SKILLS.md."""

import json
import math
import random
import re
import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live"), str(ROOT / "src")]

import skills.base as sb  # noqa: E402
import skills.combat as cb  # noqa: E402
from skills.base import Context  # noqa: E402
from world_state import WEAPON_NAMES, Enemy, Inventory, WorldState, bearing_deg, dist2d  # noqa: E402

PISTOL = WEAPON_NAMES[0]  # the in-game strings live only in world_state

CP = ROOT / "game-packs" / "mgs1" / "combat-params.json"
DOC = ROOT / "engineering" / "COMBAT-SKILLS.md"
UNIT = {
    "DPAD_UP": (0, -1),
    "DPAD_DOWN": (0, 1),
    "DPAD_LEFT": (-1, 0),
    "DPAD_RIGHT": (1, 0),
}


# -- a tiny simulated world ------------------------------------------------------------------------------------------
class Guard:
    """SYNTHETIC guard: position, yaw, vision cone; alerted after `notice_frames` frames with the player in the cone."""

    def __init__(self, gid, x, z, yaw=0, life=384, half=45.0, rng=4000.0, notice_frames=2):
        self.id, self.x, self.z, self.yaw, self.life = gid, x, z, yaw, life
        self.half, self.rng, self.notice_frames = half, rng, notice_frames
        self.alert = 0
        self.seen = 0
        self.gone = False

    def sees(self, px, pz):
        d = math.hypot(px - self.x, pz - self.z)
        if d > self.rng or d == 0:
            return d == 0
        b = math.degrees(math.atan2(px - self.x, pz - self.z)) % 360.0
        a = (b - (self.yaw % 4096) * 360.0 / 4096 + 180.0) % 360.0 - 180.0
        return abs(a) < self.half

    def enemy(self, px, pz):
        return Enemy(
            id=self.id, x=int(self.x), y=0, z=int(self.z), yaw=self.yaw, alert=self.alert, life=self.life,
            dist=dist2d((px, pz), (self.x, self.z)), bearing=bearing_deg((px, pz), (self.x, self.z)),
            vision_len=int(self.rng),
        )  # fmt: skip


class Sim:
    """SYNTHETIC player + guards. `apply(move)` moves the player along the held d-pad buttons and updates notice."""

    def __init__(self, player=(0.0, 0.0), yaw=0, guards=(), weapon=None, ammo=None, magazine=None, cap=None,
                 life=1024, speed=2000.0, status=None):  # fmt: skip
        self.px, self.pz = player
        self.yaw = yaw
        self.guards = list(guards)
        self.weapon, self.ammo, self.mag, self.cap = weapon, ammo, magazine, cap
        self.life, self.speed, self.status = life, speed, status
        self.alert = 0
        self.t = 0.0
        self.seq = 0
        self.in_cone_frames = 0
        self.log = []

    def world(self):
        inv = Inventory(
            weapon=self.weapon, ammo=self.ammo, magazine=self.mag, mag_capacity=self.cap, status=self.status
        )
        en = tuple(g.enemy(self.px, self.pz) for g in self.guards if not g.gone)
        return WorldState(
            t=self.t, stage="s00a", player_xyz=(int(self.px), 0, int(self.pz)), player_yaw=self.yaw,
            life=self.life, max_life=1024, alert=self.alert, o2=1024, inventory=inv, enemies=en,
        )  # fmt: skip

    def ctx(self, label=None):
        self.seq += 1
        return Context(gs=None, world=self.world(), label=label, now=self.t, seq=self.seq)

    def _notice(self):
        for g in self.guards:
            if g.gone or g.alert:
                continue
            g.seen = g.seen + 1 if g.sees(self.px, self.pz) else 0
            if g.seen >= g.notice_frames:
                g.alert = 255
        self.in_cone_frames += any(g.sees(self.px, self.pz) for g in self.guards if not g.gone)

    def apply(self, mv, on_combo=None, on_tap=None):
        """Advance the simulation by one Move (the part a live runner would execute)."""
        if mv.kind == "move":
            dx = sum(UNIT[b][0] for b in mv.buttons if b in UNIT)
            dz = sum(UNIT[b][1] for b in mv.buttons if b in UNIT)
            n = math.hypot(dx, dz)
            if n:
                self.px += dx / n * self.speed * mv.hold_s
                self.pz += dz / n * self.speed * mv.hold_s
                self.yaw = int(round((math.degrees(math.atan2(dx, dz)) % 360.0) * 4096 / 360.0)) % 4096
            self.t += mv.hold_s
        elif mv.kind == "combo":
            if on_combo:
                on_combo(self, mv)
            self.t += mv.hold_s
        elif mv.kind in ("tap", "wait"):
            if on_tap:
                on_tap(self, mv)
            self.t += mv.hold_s
        self._notice()
        self.log.append(mv)


def run(skill, sim, frames=80, **hooks):
    """Drive `skill` against `sim` until it answers done / stop or `frames` frames pass. Returns the Moves."""
    out = []
    for _ in range(frames):
        mv = skill.step(sim.ctx())
        out.append(mv)
        if mv.kind in ("done", "stop"):
            break
        sim.apply(mv, **hooks)
    return out


def mk(name, **params):
    return cb.COMBAT_SKILLS[name](params or None)


def good_move(mv):
    """A Move a runner can execute and that never leaves the player idle: real buttons, valid combo, short wait."""
    if mv.kind in ("done", "stop"):
        return True
    if sb.move_problems(mv):
        return False
    if mv.kind in ("move", "tap"):
        return bool(mv.buttons) and mv.hold_s > 0
    if mv.kind == "combo":
        return bool(mv.steps) and any(s.buttons for s in mv.steps)
    return mv.kind == "wait" and 0 < mv.hold_s <= sb.MAX_WAIT_S


# -- registry, annotations, params ----------------------------------------------------------------------------------
def test_all_combat_skills_registered_unverified():
    reg = sb.all()
    for n in ("approach_target", "punch_combo", "grab_hold", "throw", "hold_up", "pistol_shot", "knock_wall"):
        assert n in reg and reg[n] is cb.COMBAT_SKILLS[n]
        cls = reg[n]
        assert cls.evidence == "UNVERIFIED"
        assert not sb.annotation_problems(cls)
        assert set(sb.ANNOTATION_KEYS) <= set(cls.annotation)
        assert "live" in cls.annotation["verified_by"].lower() or "experiment" in cls.annotation["verified_by"].lower()
        assert cls.terminal is False


def test_params_json_matches_defaults_and_has_provenance():
    raw = cb.load_param_table(CP)
    for sec, params in raw.items():
        if sec.startswith("_"):
            continue
        for k, v in params.items():
            assert set(v) >= {"value", "unit", "source", "evidence", "experiment"}, (sec, k)
            assert v["evidence"] in sb.EVIDENCE_LABELS, (sec, k)
            assert v["unit"] and v["source"] and v["experiment"], (sec, k)
    table = cb.load_params(CP)
    assert set(table) == set(cb.COMBAT_SKILLS) | {"engage_selector"}
    for n, cls in cb.COMBAT_SKILLS.items():
        assert table[n] == cls.DEFAULTS, f"{n}: combat-params.json differs from the code defaults"
    assert {k: v for k, v in table["engage_selector"].items()} == {
        k: v for k, v in cb.SELECTOR_DEFAULTS.items() if k != "life_floor_frac"
    }
    # constructors accept the JSON and reject unknown names
    for n, cls in cb.COMBAT_SKILLS.items():
        cls(table[n])
        with pytest.raises(ValueError):
            cls({"no_such_param": 1})
    assert set(cb.build_skills(table)) == set(cb.COMBAT_SKILLS)


def test_no_commercial_names_in_owned_files():
    parts = [
        ("metal", " gear"),
        ("sol", "id sna", "ke"),
        ("oce", "lot"),
        ("fox", "hound"),
        ("kon", "ami"),
        ("hid", "eo"),
        ("so", "com"),
        ("fa", "mas"),
        ("ps", "x"),
    ]
    banned = [re.compile(r"\b" + "".join(p).replace(" ", r"\s*") + r"\b", re.I) for p in parts]
    banned.append(re.compile(r"\bsna" + "ke\\b", re.I))
    for f in (Path(cb.__file__), CP, Path(__file__), DOC):
        text = f.read_text(encoding="utf-8")
        for rx in banned:
            assert not rx.search(text), f"{f.name}: banned name {rx.pattern}"


def test_doc_lists_every_skill_and_param():
    text = DOC.read_text(encoding="utf-8")
    raw = cb.load_param_table(CP)
    for n in cb.COMBAT_SKILLS:
        assert f"`{n}`" in text
    assert "engage_selector" in text
    for sec, params in raw.items():
        if sec.startswith("_"):
            continue
        for k in params:
            assert f"`{k}`" in text, f"param {sec}.{k} missing from COMBAT-SKILLS.md"


# -- geometry --------------------------------------------------------------------------------------------------------
def test_geometry_conventions():
    e = Enemy(id=1, x=0, y=0, z=0, yaw=0)  # faces +z
    bx, bz = cb.behind_point(e, 400)
    assert (round(bx), round(bz)) == (0, -400)
    assert abs(cb.back_angle_deg(e, (0, -1000))) < 1e-6
    assert abs(abs(cb.back_angle_deg(e, (0, 1000))) - 180) < 1e-6
    e2 = replace(e, yaw=1024)  # faces +x
    assert round(cb.behind_point(e2, 400)[0]) == -400
    assert cb.cone_depth(e, (0, 1000), 45, 4000) > 0.9
    assert cb.cone_depth(e, (0, -1000), 45, 4000) == 0
    assert cb.cone_depth(e, (0, 5000), 45, 4000) == 0  # beyond range
    assert cb.dpad_toward(10, 0) == frozenset({"DPAD_RIGHT"})
    assert cb.dpad_toward(0, -5) == frozenset({"DPAD_UP"})
    assert cb.dpad_toward(10, 9) == frozenset({"DPAD_RIGHT", "DPAD_DOWN"})
    assert cb.dpad_toward(0, 0)  # never empty


# -- approach_target -------------------------------------------------------------------------------------------------
def test_approach_goes_around_the_cone_and_ends_behind():
    g = Guard(1, 0, 0, yaw=0)  # faces +z, cone range 4000
    sim = Sim(player=(3500.0, 3500.0), guards=[g])  # on the cone's edge line, outside the range
    sk = mk("approach_target", vision_range=4000.0)
    assert sk.ready(sim.ctx())
    moves = run(sk, sim, frames=120)
    assert moves[-1].kind == "done" and sk.success and sk.finish_reason == "arrived_behind"
    assert sim.in_cone_frames == 0, "the player was inside the guard's view cone"
    assert g.alert == 0
    ba = cb.back_angle_deg(g.enemy(sim.px, sim.pz), (sim.px, sim.pz))
    assert abs(ba) <= sk.params["arrive_back_deg"]
    assert math.hypot(sim.px - g.x, sim.pz - g.z) <= sk.params["arrive_dist"]
    assert all(good_move(m) for m in moves)
    assert len(moves) <= sk.params["max_steps"]


def test_approach_from_directly_in_front_circles_wide_of_the_cone():
    g = Guard(1, 0, 0, yaw=0)
    sim = Sim(player=(0.0, 6000.0), guards=[g])  # in front, outside the 4000 range
    sk = mk("approach_target", vision_range=4000.0)
    moves = run(sk, sim, frames=160)
    assert sk.success, sk.finish_reason
    assert sim.in_cone_frames == 0 and g.alert == 0
    assert all(good_move(m) for m in moves)


def test_approach_guard_turns_around_and_notices_then_skill_aborts():
    g = Guard(1, 0, 0, yaw=0, notice_frames=2)
    sim = Sim(player=(3500.0, -1500.0), guards=[g])
    sk = mk("approach_target", vision_range=4000.0)
    out = []
    turned = False
    for _ in range(60):
        if not turned and math.hypot(sim.px - g.x, sim.pz - g.z) < 2600:
            # the guard turns to look straight at the player
            g.yaw, turned = int(round(bearing_deg((g.x, g.z), (sim.px, sim.pz)) * 4096 / 360)) % 4096, True
        mv = sk.step(sim.ctx())
        out.append(mv)
        if mv.kind == "done":
            break
        sim.apply(mv)
    assert out[-1].kind == "done" and not sk.success
    assert sk.finish_reason == "target_alerted"
    assert sk.done(sim.ctx())
    assert all(good_move(m) for m in out)


def test_approach_guard_turns_away_keeps_going():
    g = Guard(1, 0, 0, yaw=0)
    sim = Sim(player=(3500.0, 3500.0), guards=[g])
    sk = mk("approach_target", vision_range=4000.0)
    out = []
    turned = False
    for _ in range(200):
        if not turned and math.hypot(sim.px - g.x, sim.pz - g.z) < 3000:
            g.yaw, turned = 2048, True  # turns to face -z; the planner must re-route
        mv = sk.step(sim.ctx())
        out.append(mv)
        if mv.kind == "done":
            break
        sim.apply(mv)
    assert sk.finish_reason in ("arrived_behind", "target_alerted")  # bounded either way
    assert out[-1].kind == "done"
    if sk.finish_reason == "arrived_behind":
        assert g.alert == 0


def test_approach_avoids_a_second_guards_cone():
    g1 = Guard(1, 0, 0, yaw=0)
    g2 = Guard(2, 2000, 3000, yaw=2048, rng=2500.0)  # faces -z, covers the straight line from the player
    sim = Sim(player=(3500.0, 4500.0), guards=[g1, g2])
    sk = mk("approach_target", vision_range=4000.0)
    sk.set_target(1)
    run(sk, sim, frames=200)
    assert sk.success, sk.finish_reason
    assert g2.alert == 0 and g1.alert == 0 and sim.in_cone_frames == 0


def test_approach_gives_up_when_the_goal_is_inside_another_guards_cone():
    g1 = Guard(1, 0, 0, yaw=0)
    g2 = Guard(2, 0, -2500, yaw=0, rng=3000.0)  # its cone covers the point behind guard 1
    sim = Sim(player=(3500.0, 4500.0), guards=[g1, g2])
    sk = mk("approach_target", vision_range=4000.0)
    sk.set_target(1)
    moves = run(sk, sim, frames=200)
    assert moves[-1].kind == "done" and sk.finish_reason == "no_safe_path" and not sk.success
    assert len(moves) < 10
    assert sim.in_cone_frames == 0


def test_approach_not_ready_when_guard_aware_or_no_yaw_or_arrived():
    g = Guard(1, 0, 0, yaw=0)
    sim = Sim(player=(3000.0, 0.0), guards=[g])
    sk = mk("approach_target")
    assert sk.ready(sim.ctx())
    g.alert = 255
    assert not sk.ready(sim.ctx())
    g.alert = 0
    arrived = Sim(player=(0.0, -500.0), guards=[g])
    assert not sk.ready(arrived.ctx())
    w = sim.world()
    nw = replace(w, enemies=(replace(w.enemies[0], yaw=None),))
    assert not sk.ready(Context(world=nw, now=0.0))
    assert not sk.ready(Context(world=None))
    assert not sk.ready(sim.ctx(label="codec"))


def test_approach_blocked_wall_aborts_instead_of_looping():
    g = Guard(1, 0, 0, yaw=0)
    sim = Sim(player=(3000.0, -3000.0), guards=[g], speed=0.0)  # the player cannot move
    sk = mk("approach_target")
    moves = run(sk, sim, frames=60)
    assert moves[-1].kind == "done" and sk.finish_reason == "blocked"
    assert len(moves) <= sk.params["stuck_limit"] + 3


def test_every_skill_times_out_on_the_runner_clock():
    g = Guard(1, 0, 0, yaw=0)
    sim = Sim(player=(6000.0, -6000.0), guards=[g], speed=100.0)
    sk = mk("approach_target", max_duration_s=1.0, stuck_min_move=0.0)
    out = run(sk, sim, frames=100)
    assert out[-1].kind == "done" and sk.finish_reason == "timeout"


# -- punch_combo -----------------------------------------------------------------------------------------------------
def press_ticks(mv, tick):
    """Start tick of every step of a combo."""
    t, out = 0.0, []
    for st in mv.steps:
        out.append(round(t / tick, 3))
        t += st.hold_s + st.gap_s
    return out


def test_punch_combo_is_three_timed_presses():
    g = Guard(1, 0, 600, yaw=2048)
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g])
    sk = mk("punch_combo")
    assert sk.ready(sim.ctx())
    mv = sk.step(sim.ctx())
    assert mv.kind == "combo" and not sb.move_problems(mv)
    assert len(mv.steps) == 3 and all(s.buttons == frozenset({"EAST"}) for s in mv.steps)
    tick = sk.params["tick_s"]
    t0, t1, t2 = press_ticks(mv, tick)
    assert t0 == 0 and 0 < t1 - t0 <= 5 and 6 <= t2 - t1 <= 12  # chain windows from the decompilation (UNVERIFIED)
    assert mv.hold_s <= sb.MAX_COMBO_S
    done = sk.step(sim.ctx())
    assert done.kind == "done" and sk.success and sk.finish_reason == "combo_complete"


def test_punch_closes_in_and_turns_first():
    g = Guard(1, 0, 1500, yaw=2048)
    sim = Sim(player=(0.0, 0.0), yaw=2048, guards=[g])  # facing away (180 degrees off)
    sk = mk("punch_combo")
    kinds = []
    for _ in range(12):
        mv = sk.step(sim.ctx())
        kinds.append(mv.kind)
        if mv.kind in ("combo", "done"):
            break
        sim.apply(mv)
    assert "combo" in kinds
    assert all(k in ("move", "combo") for k in kinds)


def test_punch_stops_when_player_is_hit():
    g = Guard(1, 0, 600, yaw=2048)
    sim = Sim(player=(0.0, 0.0), guards=[g])
    sk = mk("punch_combo", max_combos=3)
    assert sk.step(sim.ctx()).kind == "combo"
    sim.life -= 100  # the guard retaliated during the combo
    mv = sk.step(sim.ctx())
    assert mv.kind == "done" and sk.finish_reason == "player_hit" and not sk.success


def test_punch_stops_when_target_is_down_after_the_attack():
    g = Guard(1, 0, 600, yaw=2048)
    sim = Sim(player=(0.0, 0.0), guards=[g])
    sk = mk("punch_combo", max_combos=3)
    assert sk.step(sim.ctx()).kind == "combo"
    g.life = 0
    mv = sk.step(sim.ctx())
    assert mv.kind == "done" and sk.finish_reason == "target_down" and sk.success
    # the same event before any attack is an abort, not a success, and a down target is never ready
    g2 = Guard(2, 0, 600, yaw=2048)
    sim2 = Sim(player=(0.0, 0.0), guards=[g2])
    sk2 = mk("punch_combo")
    sk2.set_target(2)
    g2.life = 0
    assert not sk2.ready(sim2.ctx())
    mv = sk2.step(sim2.ctx())
    assert mv.kind == "done" and sk2.finish_reason == "target_down" and not sk2.success


def test_punch_aborts_on_low_life_and_target_gone():
    g = Guard(1, 0, 600, yaw=2048)
    sim = Sim(player=(0.0, 0.0), guards=[g], life=100)  # under the 25 percent floor
    sk = mk("punch_combo")
    assert not sk.ready(sim.ctx())
    assert sk.step(sim.ctx()).kind == "done" and sk.finish_reason == "own_life_low"
    sim2 = Sim(player=(0.0, 0.0), guards=[Guard(1, 0, 600)])
    sk2 = mk("punch_combo", max_combos=3)
    sk2.step(sim2.ctx())
    sim2.guards[0].gone = True
    assert sk2.step(sim2.ctx()).kind == "done" and sk2.finish_reason == "target_gone" and sk2.success


# -- grab_hold and throw ---------------------------------------------------------------------------------------------
def test_grab_hold_unarmed_behind_chokes_then_snaps():
    g = Guard(1, 0, 0, yaw=0)  # faces +z; the player stands behind it
    sim = Sim(player=(0.0, -600.0), yaw=0, guards=[g])
    sk = mk("grab_hold")
    assert sk.ready(sim.ctx())
    kinds = []
    for _ in range(10):
        mv = sk.step(sim.ctx())
        kinds.append(mv.kind)
        if mv.kind == "tap":
            assert mv.buttons == frozenset({"WEST"})  # weapon button, no direction held
        if mv.kind == "combo":
            assert len(mv.steps) == 10 and all(s.buttons == frozenset({"WEST"}) for s in mv.steps)
            assert all(s.gap_s < 0.3 for s in mv.steps)  # the grip breaks after 9 ticks with the button up
            assert not sb.move_problems(mv)
        if mv.kind == "done":
            break
        sim.apply(mv)
    assert kinds[:3] == ["tap", "wait", "combo"] and kinds[-1] == "done"
    assert sk.success and sk.finish_reason == "snap_issued"


def test_grab_hold_closes_in_from_behind_first():
    g = Guard(1, 0, 0, yaw=0)
    sim = Sim(player=(0.0, -1400.0), yaw=0, guards=[g])
    sk = mk("grab_hold")
    mv = sk.step(sim.ctx())
    assert mv.kind == "move" and "DPAD_DOWN" in mv.buttons  # +z is DOWN: toward the guard
    run(sk, sim, frames=20)
    assert sk.success


def test_grab_hold_not_ready_armed_in_front_or_aware():
    g = Guard(1, 0, 0, yaw=0)
    assert not mk("grab_hold").ready(Sim(player=(0.0, -600.0), guards=[g], weapon=PISTOL).ctx())
    assert not mk("grab_hold").ready(Sim(player=(0.0, 600.0), guards=[g]).ctx())  # in front of the guard
    g.alert = 255
    assert not mk("grab_hold").ready(Sim(player=(0.0, -600.0), guards=[g]).ctx())
    assert not mk("grab_hold").ready(Context(world=None))


def test_grab_hold_release_finish_and_weapon_abort():
    g = Guard(1, 0, 0, yaw=0)
    sim = Sim(player=(0.0, -600.0), guards=[g])
    sk = mk("grab_hold", finish="release")
    moves = run(sk, sim, frames=10)
    assert [m.kind for m in moves] == ["tap", "wait", "done"] and sk.success
    sk2 = mk("grab_hold")
    sim2 = Sim(player=(0.0, -600.0), guards=[Guard(1, 0, 0)])
    sk2.step(sim2.ctx())
    sim2.weapon = PISTOL  # a weapon got equipped mid-run: pressing the weapon button would fire it
    assert sk2.step(sim2.ctx()).kind == "done" and sk2.finish_reason == "weapon_equipped"


def test_throw_aligns_throws_with_direction_then_retreats():
    g = Guard(1, 600, 0, yaw=0)  # the guard stands to the +x side of the player
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g])  # facing +z: the guard is beside, outside the front boxes
    sk = mk("throw")
    assert sk.ready(sim.ctx())
    moves = run(sk, sim, frames=20)
    taps = [m for m in moves if m.kind == "tap"]
    assert len(taps) == 1 and "WEST" in taps[0].buttons and len(taps[0].buttons) == 2
    assert moves[-1].kind == "done" and sk.success and sk.finish_reason == "thrown"
    retreat = [m for m in moves[moves.index(taps[0]) + 1 : -1]]
    assert len(retreat) == sk.params["retreat_steps"] and all(m.kind == "move" for m in retreat)
    assert all(good_move(m) for m in moves)


def test_throw_direction_rule_options_and_armed():
    g = Guard(1, 0, 700, yaw=0)
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g])
    mv = mk("throw").step(sim.ctx())
    assert mv.kind == "tap" and mv.buttons == frozenset({"WEST", "DPAD_DOWN"})
    mv = mk("throw", direction="away_from_target").step(sim.ctx())
    assert mv.buttons == frozenset({"WEST", "DPAD_UP"})
    mv = mk("throw", direction="DPAD_LEFT").step(sim.ctx())
    assert mv.buttons == frozenset({"WEST", "DPAD_LEFT"})
    assert not mk("throw").ready(Sim(guards=[g], weapon=PISTOL).ctx())


# -- pistol_shot ------------------------------------------------------------------------------------------------------
class Gun:
    """SYNTHETIC pistol model: a shot per WEST combo, 64 damage, auto-reload when the magazine empties."""

    def __init__(self, sim, guard, reload_frames=2):
        self.sim, self.g, self.rf, self.reloading = sim, guard, reload_frames, 0
        self.shots = 0
        self.dry = 0

    def combo(self, sim, mv):
        if self.sim.mag and self.sim.mag > 0 and self.sim.ammo > 0:
            self.sim.mag -= 1
            self.sim.ammo -= 1
            self.g.life = max(0, self.g.life - 64)
            self.shots += 1
        else:
            self.dry += 1

    def tap(self, sim, mv):
        if mv.kind == "wait" and self.sim.mag == 0 and self.sim.ammo and self.sim.ammo > 0:
            self.reloading += 1
            if self.reloading >= self.rf:
                self.sim.mag = min(12, self.sim.ammo)
                self.reloading = 0


def test_pistol_ammo_exhaustion_stops_without_dry_fire():
    g = Guard(1, 0, 3000, yaw=2048, life=10_000)  # many hits needed
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=3, magazine=3, cap=12)
    gun = Gun(sim, g)
    sk = mk("pistol_shot")
    assert sk.ready(sim.ctx())
    moves = run(sk, sim, frames=40, on_combo=gun.combo, on_tap=gun.tap)
    assert gun.shots == 3 and gun.dry == 0
    assert moves[-1].kind == "done" and sk.finish_reason == "no_ammo" and not sk.success
    assert all(good_move(m) for m in moves)
    assert not mk("pistol_shot").ready(sim.ctx())  # no total ammo left


def test_pistol_reloads_with_bounded_waits_and_continues():
    g = Guard(1, 0, 3000, yaw=2048, life=10_000)
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=6, magazine=2, cap=12)
    gun = Gun(sim, g, reload_frames=2)
    sk = mk("pistol_shot")
    moves = run(sk, sim, frames=60, on_combo=gun.combo, on_tap=gun.tap)
    waits = [m for m in moves if m.kind == "wait"]
    assert gun.shots == 6  # 2 + the reloaded 4
    assert 1 <= len(waits) <= 2 * sk.params["reload_wait_steps"]
    assert all(m.hold_s <= sb.MAX_WAIT_S for m in waits)
    assert sk.finish_reason == "no_ammo"
    # never more than reload_wait_steps waits in a row
    run_len = best = 0
    for m in moves:
        run_len = run_len + 1 if m.kind == "wait" else 0
        best = max(best, run_len)
    assert best <= sk.params["reload_wait_steps"]


def test_pistol_reload_that_never_finishes_aborts():
    g = Guard(1, 0, 3000, yaw=2048, life=10_000)
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=6, magazine=0, cap=12)
    sk = mk("pistol_shot")
    moves = run(sk, sim, frames=40)  # nothing ever reloads
    assert sk.finish_reason == "reload_stuck" and moves[-1].kind == "done"
    assert sum(m.kind == "wait" for m in moves) == sk.params["reload_wait_steps"]


def test_pistol_unreadable_magazine_counts_shots_then_waits_for_reload():
    g = Guard(1, 0, 3000, yaw=2048, life=10_000)
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=40, magazine=None, cap=None)
    sk = mk("pistol_shot", mag_capacity_default=3, max_shots=7)
    moves = run(sk, sim, frames=60)
    kinds = [m.kind for m in moves]
    assert kinds[:3] == ["combo"] * 3 and kinds[3] == "wait"
    assert sk.finish_reason == "shot_limit" and kinds.count("combo") == 7


def test_pistol_faces_target_then_fires_and_target_dying_is_success():
    g = Guard(1, 3000, 0, yaw=0, life=64)  # one hit
    sim = Sim(
        player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=12, magazine=12, cap=12
    )  # facing +z, target at +x
    gun = Gun(sim, g)
    sk = mk("pistol_shot")
    moves = run(sk, sim, frames=20, on_combo=gun.combo, on_tap=gun.tap)
    assert moves[0].kind == "move" and moves[0].buttons == frozenset({"DPAD_RIGHT"})  # turn toward +x first
    assert gun.shots == 1
    assert moves[-1].kind == "done" and sk.finish_reason == "target_down" and sk.success
    shot = next(m for m in moves if m.kind == "combo")
    assert shot.steps[0].buttons == frozenset({"WEST"}) and shot.steps[0].hold_s == sk.params["aim_hold_s"]


def test_pistol_requires_weapon_and_range():
    g = Guard(1, 0, 3000, yaw=2048)
    assert not mk("pistol_shot").ready(Sim(guards=[g]).ctx())  # unarmed
    assert not mk("pistol_shot").ready(Sim(guards=[g], weapon="Grenade", ammo=3).ctx())
    far = Guard(2, 0, 9000, yaw=2048)
    assert not mk("pistol_shot").ready(Sim(guards=[far], weapon=PISTOL, ammo=12, magazine=12, cap=12).ctx())
    assert mk("pistol_shot").ready(
        Sim(guards=[g], weapon=PISTOL, ammo=None, magazine=None).ctx()
    )  # ammo unknown: allowed


# -- hold_up and knock_wall ------------------------------------------------------------------------------------------
def test_hold_up_is_disabled_by_default_and_bounded_when_enabled():
    g = Guard(1, 0, 3000, yaw=2048)
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=12, magazine=12, cap=12)
    assert not mk("hold_up").ready(sim.ctx())
    sk = mk("hold_up", enabled=True)
    assert sk.ready(sim.ctx())
    moves = run(sk, sim, frames=40)
    holds = [m for m in moves if m.kind == "move"]
    assert 0 < len(holds) <= sk.params["hold_steps_max"] and all("WEST" in m.buttons for m in holds)
    assert moves[-1].kind == "done" and sk.finish_reason == "hold_ended"


def test_knock_wall_needs_a_wall_and_a_distant_unseen_guard():
    g = Guard(1, 0, 4000, yaw=2048)  # faces -z; the player stands behind, out of its view... check anyway
    sim = Sim(player=(5000.0, 0.0), guards=[g], status=0)
    assert not mk("knock_wall").ready(sim.ctx())  # no wall known
    sk = mk("knock_wall", wall_dir="DPAD_LEFT")
    assert sk.ready(sim.ctx())
    mv = sk.step(sim.ctx())
    assert mv.kind == "move" and mv.buttons == frozenset({"DPAD_LEFT"})
    sim.status = 0x10000  # the wall bit appears
    mv = sk.step(sim.ctx())
    assert mv.kind == "combo" and len(mv.steps) == sk.params["knock_count"]
    assert all(s.buttons == frozenset({"EAST"}) for s in mv.steps) and not sb.move_problems(mv)
    rest = []
    for _ in range(10):
        m = sk.step(sim.ctx())
        rest.append(m)
        if m.kind == "done":
            break
    assert rest[-1].kind == "done" and sk.success and all(m.kind in ("move", "done") for m in rest)


def test_knock_wall_gives_up_without_a_wall_and_refuses_when_seen():
    g = Guard(1, 0, 4000, yaw=2048)
    sim = Sim(player=(5000.0, 0.0), guards=[g], status=0, speed=0.0)  # pressed against the wall: no displacement
    sk = mk("knock_wall", wall_dir="DPAD_LEFT")
    moves = run(sk, sim, frames=20)
    assert sk.finish_reason == "no_wall" and moves[-1].kind == "done"
    assert len(moves) <= sk.params["lean_steps_max"] + 2
    watcher = Guard(2, 4000, 0, yaw=3072, rng=6000.0)  # faces -x (yaw 3072), the player at x=5000 is behind it: unseen
    watcher.yaw = 1024  # faces +x toward the player: the player is in its view
    sim2 = Sim(player=(5000.0, 0.0), guards=[watcher], status=0)
    assert not mk("knock_wall", wall_dir="DPAD_LEFT", lure_dist_min=500.0).ready(sim2.ctx())
    alerted = Sim(player=(5000.0, 0.0), guards=[g], status=0)
    alerted.alert = 3
    assert not sk.ready(alerted.ctx())


# -- engage selector -------------------------------------------------------------------------------------------------
def test_selector_prefers_grab_behind_an_unaware_guard_and_approach_when_far():
    g = Guard(1, 0, 0, yaw=0)
    near = Sim(player=(0.0, -600.0), guards=[g])
    sel = cb.engage_selector(near.ctx())
    assert sel.skill == "grab_hold" and sel.target_id == 1 and "unaware" in sel.reason
    assert sel.ranking[0][0] == "grab_hold" and sel.ranking[0][1] >= sel.ranking[-1][1]
    far = Sim(player=(3500.0, 0.0), guards=[g])
    assert cb.engage_selector(far.ctx()).skill == "approach_target"
    pref = cb.engage_selector(near.ctx(), {"engage_selector": {"prefer_throw": True}})
    assert pref.skill in ("throw", "grab_hold")


def test_selector_aware_guard_ranged_vs_melee_and_low_ammo():
    g = Guard(1, 0, 3000, yaw=2048)
    g.alert = 255
    armed = Sim(player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=12, magazine=12, cap=12)
    assert cb.engage_selector(armed.ctx()).skill == "pistol_shot"
    close = Guard(2, 0, 700, yaw=2048)
    close.alert = 255
    melee = Sim(player=(0.0, 0.0), yaw=0, guards=[close], weapon=PISTOL, ammo=12, magazine=12, cap=12)
    assert cb.engage_selector(melee.ctx()).skill == "punch_combo"
    empty = Sim(player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=0, magazine=0, cap=12)
    sel = cb.engage_selector(empty.ctx())
    assert sel.skill != "pistol_shot"
    unarmed_far = Sim(player=(0.0, 0.0), yaw=0, guards=[g])
    sel = cb.engage_selector(unarmed_far.ctx())
    assert sel.skill is None and "no weapon equipped" in sel.reason


def test_selector_disengages_on_low_life_or_no_world_or_codec():
    g = Guard(1, 0, 700, yaw=2048)
    assert cb.engage_selector(Sim(guards=[g], life=100).ctx()).skill is None
    assert cb.engage_selector(Context(world=None)).skill is None
    assert cb.engage_selector(Sim(guards=[g]).ctx(label="codec")).skill is None
    assert cb.engage_selector(Sim(guards=[]).ctx()).reason == "no guard in view"


def test_engage_advisor_respects_candidates():
    g = Guard(1, 0, 0, yaw=0)
    sim = Sim(player=(0.0, -600.0), guards=[g])
    adv = cb.EngageAdvisor()
    assert adv.choose(sim.ctx(), ["walk_trail", "grab_hold", "punch_combo"]) == "grab_hold"
    assert adv.choose(sim.ctx(), ["walk_trail"]) is None
    assert adv.choose(sim.ctx(), ["punch_combo"]) == "punch_combo"
    assert adv.last_selection is not None


# -- no skill ever stands still --------------------------------------------------------------------------------------
def _random_sim(rng):
    guards = []
    for i in range(rng.randint(0, 3)):
        g = Guard(
            i + 1,
            rng.randint(-2500, 2500),
            rng.randint(-2500, 2500),
            yaw=rng.randrange(4096),
            life=rng.choice([0, 64, 384]),
        )
        g.alert = rng.choice([0, 0, 255])
        guards.append(g)
    sim = Sim(
        player=(rng.randint(-2500, 2500), rng.randint(-2500, 2500)), yaw=rng.randrange(4096), guards=guards,
        weapon=rng.choice([None, PISTOL, "Grenade"]), ammo=rng.choice([None, 0, 5, 40]),
        magazine=rng.choice([None, 0, 3, 12]), cap=rng.choice([None, 12]), life=rng.choice([60, 500, 1024]),
        speed=rng.choice([0.0, 2000.0]), status=rng.choice([None, 0, 0x10000]),
    )  # fmt: skip
    sim.alert = rng.choice([0, 0, 1, 2, 3])
    return sim


def test_no_skill_returns_a_standing_still_move_fuzz():
    rng = random.Random(7)
    for trial in range(400):
        sim = _random_sim(rng)
        label = rng.choice([None, None, None, "codec", "black", "alert"])
        for name, cls in cb.COMBAT_SKILLS.items():
            params = (
                {"enabled": True}
                if name == "hold_up"
                else {"wall_dir": rng.choice(["DPAD_UP", "DPAD_LEFT"])}
                if name == "knock_wall"
                else {}
            )
            sk = cls(params)
            sk.ready(sim.ctx(label))  # must not raise
            waits = 0
            for _ in range(200):
                mv = sk.step(sim.ctx(label))
                assert good_move(mv), (trial, name, mv)
                waits = waits + 1 if mv.kind == "wait" else 0
                assert waits <= sk.params.get("reload_wait_steps", 3) + 1, (trial, name, "too many waits in a row")
                if mv.kind in ("done", "stop"):
                    assert sk.done(sim.ctx(label))
                    break
                sim.apply(mv)
            else:
                pytest.fail(f"{name} did not finish within 200 steps (trial {trial})")
    # a step on a skill with nothing to do is a clean done, not an exception or an idle move
    assert cb.COMBAT_SKILLS["punch_combo"]().step(Context()).kind == "done"


def test_skills_are_pure_no_clock_no_io(monkeypatch):
    import builtins
    import time

    def boom(*a, **k):
        raise AssertionError("a skill touched the clock or a file")

    g = Guard(1, 0, 600, yaw=2048)
    sim = Sim(player=(0.0, 0.0), guards=[g], weapon=PISTOL, ammo=12, magazine=12, cap=12)
    skills = [
        cls({"enabled": True} if n == "hold_up" else {"wall_dir": "DPAD_UP"} if n == "knock_wall" else None)
        for n, cls in cb.COMBAT_SKILLS.items()
    ]
    monkeypatch.setattr(time, "time", boom)
    monkeypatch.setattr(time, "monotonic", boom)
    monkeypatch.setattr(time, "sleep", boom)
    monkeypatch.setattr(builtins, "open", boom)
    for sk in skills:
        sk.ready(sim.ctx())
        sk.step(sim.ctx())
    cb.engage_selector(sim.ctx(), None)


def test_restarting_a_finished_skill_starts_a_new_episode():
    g = Guard(1, 0, 600, yaw=2048)
    sim = Sim(player=(0.0, 0.0), guards=[g])
    sk = mk("punch_combo")
    assert sk.step(sim.ctx()).kind == "combo"
    assert sk.step(sim.ctx()).kind == "done" and sk.done(sim.ctx())
    sk.on_enter(sim.ctx())
    assert not sk.done(sim.ctx())
    assert sk.step(sim.ctx()).kind == "combo"


def test_combo_json_roundtrip_params_override():
    table = json.loads(CP.read_text(encoding="utf-8"))
    assert table["punch_combo"]["chain1_tick"]["value"] == cb.PunchCombo.DEFAULTS["chain1_tick"]
    sk = cb.PunchCombo({"chain1_tick": 2, "chain2_tick": 8})
    g = Guard(1, 0, 600, yaw=2048)
    mv = sk.step(Sim(guards=[g]).ctx())
    t = press_ticks(mv, sk.params["tick_s"])
    assert t[1] == pytest.approx(2) and t[2] - t[1] == pytest.approx(8)


# -- review regressions ----------------------------------------------------------------------------------------------
def test_finished_skill_is_ready_again_without_manual_on_enter():
    """SYNTHETIC regression: ready() must not stay False after a finished episode (the Brain only restarts skills it can
    list as ready)."""
    g = Guard(1, 0.0, 1200.0, yaw=0)
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=12, magazine=12, cap=12)
    sk = mk("pistol_shot", max_shots=1)
    run(sk, sim, frames=20)
    assert sk.done(sim.ctx()) and sk.finish_reason == "shot_limit"
    sim2 = Sim(player=(0.0, 0.0), yaw=0, guards=[Guard(2, 0.0, 1200.0)], weapon=PISTOL, ammo=12, magazine=12, cap=12)
    assert sk.ready(sim2.ctx())  # same instance, nobody called on_enter
    # a stale locked target (dead guard of the previous run) must not hide a fresh guard either
    sk2 = mk("punch_combo")
    dead = Guard(5, 0.0, 400.0, yaw=0)
    sim3 = Sim(player=(0.0, 0.0), guards=[dead])
    sk2.step(sim3.ctx())
    dead.life = 0
    assert sk2.step(sim3.ctx()).kind == "done" and sk2.finish_reason == "target_down"
    fresh = Guard(6, 0.0, 400.0, yaw=0)
    assert sk2.ready(Sim(player=(0.0, 0.0), guards=[fresh]).ctx())


def test_preempted_run_does_not_resume_stale():
    """SYNTHETIC regression: on_exit drops the run state of a cut-short run and on_enter always starts a fresh clock, so
    a re-entry after a long pre-emption neither times out at once nor resumes a stale phase."""
    g = Guard(1, 0.0, 1200.0, yaw=0)
    sim = Sim(player=(0.0, 0.0), yaw=0, guards=[g], weapon=PISTOL, ammo=12, magazine=12, cap=12)
    sk = mk("pistol_shot", max_duration_s=5.0)
    sk.on_enter(sim.ctx())
    sk.step(sim.ctx())
    sk.on_exit(sim.ctx())
    assert sk._t0 is None and sk._counters == {} and sk._tid is None and sk._phase == "start"
    sim.t += 500.0  # a long pre-emption
    sk.on_enter(sim.ctx())
    mv = sk.step(sim.ctx())
    assert mv.kind != "done", sk.finish_reason
    # a finished run keeps its result readable after on_exit
    sk.on_exit(sim.ctx())
    k = mk("punch_combo")
    sim2 = Sim(player=(0.0, 0.0), guards=[Guard(3, 0.0, 400.0)], life=100)
    sim2.life = 100
    k.on_enter(sim2.ctx())
    k._finish("timeout", False)
    k.on_exit(sim2.ctx())
    assert k.finish_reason == "timeout" and k.success is False
    # a grab resumed mid-run must start again from the first phase
    gh = mk("grab_hold")
    gh._phase = "finish"
    gh._counters = {"x": 3}
    gh.on_exit(sim2.ctx())
    assert gh._phase == "start" and gh._counters == {}


def test_knock_wall_ready_is_exact_wall_bit_alone_is_not_enough():
    """SYNTHETIC regression: ready() True must mean step() does not abort at once with no_wall_dir."""
    g = Guard(1, 3000.0, 0.0, yaw=2048)
    sim = Sim(player=(0.0, 0.0), guards=[g], status=cb.WALL_STATUS_BIT)
    sk = mk("knock_wall")
    assert not sk.ready(sim.ctx())
    sk.set_wall(cb.LEFT)
    assert sk.ready(sim.ctx())
    mv = sk.step(sim.ctx())
    assert mv.kind != "done" or sk.finish_reason != "no_wall_dir"


def test_nan_yaw_and_deltas_are_handled():
    """SYNTHETIC regression: NaN readings give None / the placeholder, never a NaN goal."""
    nan = float("nan")
    assert cb.forward_vec(nan) is None
    e = Enemy(id=1, x=0, y=0, z=0, yaw=nan)
    assert cb.behind_point(e, 500.0) is None
    assert cb.back_angle_deg(e, (0.0, 100.0)) is None
    assert cb.front_angle_deg(e, (0.0, 100.0)) is None
    assert cb.dpad_toward(nan, 5.0) == frozenset({cb.DOWN})
    assert cb.dpad_toward(1.0, float("inf")) == frozenset({cb.DOWN})
    assert cb.cardinal_toward(nan, 1.0) == cb.DOWN


def test_selector_reads_blocked_labels_from_table():
    """SYNTHETIC regression: a table override of blocked_labels is honoured by the selector."""
    g = Guard(1, 0.0, 500.0, yaw=0)
    sim = Sim(player=(0.0, 0.0), guards=[g])
    ctx = replace(sim.ctx(), label="custom_block")
    table = {"approach_target": {**cb.COMMON, "blocked_labels": ["custom_block"]}}
    assert cb.engage_selector(ctx, table).skill is None
    assert "not in play" in cb.engage_selector(ctx, table).reason


def test_weapon_slots_resolve_through_world_state():
    """SYNTHETIC: weapons are addressed by slot, the strings come from world_state.WEAPON_NAMES only."""
    assert cb._weapon_ids([0, 1, 99, -1, "x"]) == (WEAPON_NAMES[0], WEAPON_NAMES[1])
    assert cb.PistolShot.DEFAULTS["weapon_slots"] == [0]
