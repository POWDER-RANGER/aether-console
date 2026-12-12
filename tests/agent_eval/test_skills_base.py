"""SYNTHETIC tests for the skill framework (Context, Move helpers, Skill, Registry), the navigation skills and the
catalog generator. A simulated world with simple kinematics stands in for the game: no game, no input, no clock.
They show the logic is correct on synthetic input and say nothing about the live game."""

import builtins
import inspect
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live"), str(ROOT / "src")]

import skills.base as sb  # noqa: E402
import skills.navigate as nav_skills  # noqa: E402
import telemetry as tl  # noqa: E402
import trail as tr  # noqa: E402
from skills import docgen  # noqa: E402
from skills.base import Context, Skill, Step  # noqa: E402

SPEED = 3000.0


def gs(x=0, z=0, stage="s00a", alert=0, o2=1024, life=1024, max_life=1024, stance=None, y=None):
    raw = {"o2": o2} if stance is None else {"o2": o2, "stance": stance}
    return tl.GameState(0.0, stage=stage, x=x, y=y, z=z, life=life, max_life=max_life, alert=alert, raw=raw)


def ctx(g=None, world=None, label="play", now=0.0, seq=0):
    return Context(g, world, label, now, seq)


class Sim:
    """SYNTHETIC kinematics: a move shifts the position along the held axes."""

    def __init__(self, start):
        self.pos = list(start)

    def apply(self, mv):
        if mv.kind != "move":
            return
        k = SPEED * mv.hold_s * (0.7 if len(mv.buttons) == 2 else 1)
        self.pos[0] += sum(tr.AXIS[b][0] for b in sorted(mv.buttons)) * k
        self.pos[1] += sum(tr.AXIS[b][1] for b in sorted(mv.buttons)) * k

    def gs(self, **kw):
        return gs(int(self.pos[0]), int(self.pos[1]), **kw)


def pts(*xz, crawl=()):
    return [{"x": x, "z": z, "crawl": i in crawl} for i, (x, z) in enumerate(xz)]


# -- buttons / moves ------------------------------------------------------------------------------------------------------
def test_button_set_matches_the_control_layer():
    from aether.control.intent import BUTTONS

    assert sb.BUTTONS == frozenset(BUTTONS)


def test_context_is_frozen_and_defaults_are_empty():
    c = Context()
    assert (c.gs, c.world, c.label, c.now, c.seq) == (None, None, None, 0.0, 0)
    with pytest.raises(AttributeError):
        c.now = 1.0


def test_combo_builds_and_is_bounded():
    m = sb.combo([Step(frozenset({"EAST"}), 0.1, 0.05)] * 3, "three taps")
    assert m.kind == "combo" and len(m.steps) == 3 and m.hold_s == pytest.approx(0.45)
    assert isinstance(m, tr.Move) and sb.move_problems(m) == []
    with pytest.raises(ValueError):
        sb.combo([], "empty")
    with pytest.raises(ValueError):
        sb.combo([Step(frozenset({"EAST"}))] * (sb.MAX_COMBO_STEPS + 1))
    with pytest.raises(ValueError):
        sb.combo([Step(frozenset({"EAST"}), 1.9, 1.9)] * 4)  # 15.2 s in all
    with pytest.raises(ValueError):
        sb.combo([Step(frozenset({"JUMP"}))])


def test_wait_is_clamped_and_over_long_waits_are_rejected():
    assert sb.wait(5.0).hold_s == sb.MAX_WAIT_S
    assert sb.wait(-1).hold_s == 0.0
    assert sb.move_problems(tr.Move("wait", frozenset(), 0.9))


@pytest.mark.parametrize(
    "mv",
    [
        tr.Move("move", frozenset(), 0.2),  # standing still disguised as a move
        tr.Move("tap", frozenset(), 0.1),
        tr.Move("move", frozenset({"DPAD_UP"}), float("nan")),
        tr.Move("move", frozenset({"DPAD_UP"}), -0.1),
        tr.Move("move", frozenset({"DPAD_UP"}), 9.0),
        tr.Move("dance", frozenset({"DPAD_UP"}), 0.1),
        tr.Move("move", frozenset({"A_BUTTON"}), 0.1),
        "not a move",
        None,
    ],
)
def test_bad_moves_are_flagged(mv):
    assert sb.move_problems(mv)


def test_good_moves_pass():
    for mv in (
        tr.Move("move", frozenset({"DPAD_UP"}), 0.25),
        tr.Move("tap", frozenset({"SOUTH"}), 0.16),
        tr.Move("done"),
        tr.Move("stop", why="x"),
    ):
        assert sb.move_problems(mv) == [], mv


# -- context readers ----------------------------------------------------------------------------------------------------
def test_readers_use_telemetry_then_world_and_tolerate_missing():
    world = SimpleNamespace(player_xyz=(10, 5, 20), alert=3, life=100, max_life=400, o2=500, stage="s01a")
    assert sb.pos2d(ctx(gs(1, 2), world)) == (1, 2)
    assert sb.pos2d(ctx(None, world)) == (10, 20)
    assert sb.pos2d(ctx()) is None
    assert sb.alert_level(ctx(gs(alert=2), world)) == 3  # the highest reading wins
    assert sb.alert_level(ctx()) == 0
    assert sb.alert_level(ctx(label="evasion")) == 2  # the screen alone can show an alert
    assert sb.life_frac(ctx(None, world)) == 0.25
    assert sb.life_frac(ctx()) is None
    assert sb.oxygen(ctx(None, world)) == 500
    assert sb.oxygen(ctx(gs(o2=333))) == 333
    assert sb.stage_of(ctx(None, world)) == "s01a"
    assert sb.is_play_label(None) and sb.is_play_label("alert") and not sb.is_play_label("codec")


# -- Skill and Registry ---------------------------------------------------------------------------------------------------
ANN = {k: f"text for {k}" for k in sb.ANNOTATION_KEYS}


def make_skill(name="t_skill", evidence="UNVERIFIED", annotation=ANN, defaults=None):
    return type(
        "T" + name,
        (Skill,),
        {"name": name, "evidence": evidence, "annotation": annotation, "DEFAULTS": defaults or {"speed": 1}},
    )


@pytest.fixture
def clean_registry():
    before = sb.all()
    yield
    for n in set(sb.all()) - set(before):
        sb.unregister(n)


def test_register_get_all_create(clean_registry):
    cls = sb.register(make_skill("t_a"))
    assert sb.get("t_a") is cls and "t_a" in sb.all()
    assert isinstance(sb.create("t_a", {"speed": 5}), Skill)
    assert sb.create("t_a", {"speed": 5}).param("speed") == 5
    with pytest.raises(KeyError):
        sb.get("t_missing")
    assert sb.all() is not sb.all()  # a copy: callers cannot corrupt the registry


def test_register_rejects_bad_classes(clean_registry):
    with pytest.raises(ValueError):
        sb.register(make_skill("t_b", evidence="PROBABLY FINE"))
    with pytest.raises(ValueError):
        sb.register(make_skill("t_c", annotation={"summary": "only this"}))
    with pytest.raises(ValueError):
        sb.register(make_skill(""))
    with pytest.raises(TypeError):
        sb.register(int)
    sb.register(make_skill("t_d"))
    with pytest.raises(ValueError):  # a different class under a taken name
        sb.register(type("Other", (Skill,), {"name": "t_d", "evidence": "UNVERIFIED", "annotation": ANN}))


def test_reregistering_the_same_class_is_allowed(clean_registry):
    cls = make_skill("t_e")
    sb.register(cls)
    sb.register(cls)
    assert sb.get("t_e") is cls


def test_params_override_defaults_and_typos_are_refused():
    cls = make_skill("t_p", defaults={"a": 1, "b": 2})
    s = cls({"b": 9})
    assert s.params == {"a": 1, "b": 9}
    with pytest.raises(ValueError):
        cls({"c": 1})


def test_default_skill_contract():
    s = make_skill("t_f")()
    assert s.ready(ctx()) is True and s.done(ctx()) is False
    with pytest.raises(NotImplementedError):
        s.step(ctx())
    s.reset(), s.observe(ctx()), s.on_enter(ctx()), s.on_exit(ctx())
    assert s.preempt_exempt(ctx(), "oxygen") is False


def test_builtin_navigation_skills_are_registered_with_valid_annotations():
    sb.load_builtin()
    for n in ("walk_trail", "goto_point", "flee_along_crumbs"):
        cls = sb.get(n)
        assert sb.annotation_problems(cls) == [], n
        assert cls.evidence in sb.EVIDENCE_LABELS
    # nothing that walks the game from a trail was ever run live by this wrapper
    assert sb.get("goto_point").evidence == "UNVERIFIED" and sb.get("flee_along_crumbs").evidence == "UNVERIFIED"


def test_load_builtin_ignores_modules_not_written_yet_but_not_real_errors(monkeypatch):
    sb.load_builtin()  # must not raise whichever of combat / stealth exist
    import importlib

    real = importlib.import_module

    def boom(name, *a):
        if name == "skills.combat":
            raise ModuleNotFoundError("no module named 'numpy_missing'", name="numpy_missing")
        return real(name, *a)

    monkeypatch.setattr(importlib, "import_module", boom)
    with pytest.raises(ModuleNotFoundError):
        sb.load_builtin()


# -- walk_trail -----------------------------------------------------------------------------------------------------------
TRAIL = pts((0, 0), (2000, 0), (2000, -3000), (-1000, -3000))


def test_walk_trail_follows_the_trail_and_reports_the_stage_change():
    s = nav_skills.WalkTrail({"points": TRAIL, "stage": "s00a"})
    w = Sim((0, 0))
    for _ in range(80):
        c = ctx(w.gs())
        assert s.ready(c) and not s.done(c)
        mv = s.step(c)
        assert mv.kind in ("move", "tap"), mv
        assert mv.kind == "tap" or mv.buttons
        w.apply(mv)
    assert tr._dist(w.pos, (-1000, -3000)) < 700
    c = ctx(gs(0, 0, stage="s01a"))
    assert s.done(c) and s.step(c).kind == "done" and sb.get("walk_trail").terminal


def test_walk_trail_readiness():
    s = nav_skills.WalkTrail({"points": TRAIL, "stage": "s00a"})
    assert not s.ready(ctx(gs(0, 0), label="codec"))
    assert s.ready(ctx(gs(0, 0, stage="s09z")))  # other stage stays ready so step() can return the terminal done
    assert s.step(ctx(gs(0, 0, stage="s09z"))).kind == "done"
    assert not s.ready(ctx(None))
    assert not nav_skills.WalkTrail().ready(ctx(gs(0, 0)))  # no points
    assert nav_skills.WalkTrail().step(ctx(gs(0, 0))).kind == "stop"
    assert s.ready(ctx(gs(5, 5, stage=None)))


def test_walk_trail_works_from_the_world_state_alone():
    s = nav_skills.WalkTrail({"points": TRAIL, "stage": "s00a"})
    world = SimpleNamespace(
        t=1.0,
        stage="s00a",
        player_xyz=(0, 0, 0),
        life=1024,
        max_life=1024,
        alert=0,
        o2=1024,
        inventory=SimpleNamespace(stance=0),
    )
    c = ctx(None, world)
    assert s.ready(c)
    mv = s.step(c)
    assert mv.kind == "move" and mv.buttons


def test_walk_trail_oxygen_exemption_only_inside_the_planned_crawl():
    s = nav_skills.WalkTrail({"points": pts((0, 0), (1000, 0), (2000, 0), (3000, 0), crawl=(1, 2)), "stage": "s00a"})
    s.step(ctx(gs(0, 0)))  # localise
    assert s.preempt_exempt(ctx(gs(0, 0)), "oxygen") is True  # target is inside / next to a crawl run
    assert s.preempt_exempt(ctx(gs(0, 0)), "alert") is False
    flat = nav_skills.WalkTrail({"points": pts((0, 0), (9000, 0), (18000, 0), (27000, 0), (36000, 0)), "stage": "s00a"})
    flat.step(ctx(gs(0, 0)))
    assert flat.preempt_exempt(ctx(gs(0, 0)), "oxygen") is False


def test_walk_trail_reset_restarts_the_navigator():
    s = nav_skills.WalkTrail({"points": TRAIL, "stage": "s00a"})
    w = Sim((0, 0))
    for _ in range(30):
        mv = s.step(ctx(w.gs()))
        w.apply(mv)
    assert s.nav.i > 0
    s.reset()
    assert s.nav.i == 0 and s.nav.last_pos is None


def test_walk_trail_forwards_a_refused_tap():
    s = nav_skills.WalkTrail({"points": pts((0, 0), (300, 0), (600, 0), (900, 0), crawl=(1, 2)), "stage": "s00a"})
    mv = s.step(ctx(gs(0, 0)))
    assert mv.kind == "tap" and s.nav.crouched
    s.undo_tap()
    assert not s.nav.crouched


# -- goto_point -----------------------------------------------------------------------------------------------------------
def test_goto_point_reaches_the_target_then_is_done():
    s = nav_skills.GotoPoint({"x": 3000, "z": -2000})
    w = Sim((0, 0))
    for _ in range(60):
        c = ctx(w.gs())
        if s.done(c):
            break
        assert s.ready(c)
        mv = s.step(c)
        assert mv.kind == "move" and mv.buttons, "never a standing-still move"
        w.apply(mv)
    assert tr._dist(w.pos, (3000, -2000)) < tr.REACH
    assert s.done(ctx(w.gs())) and not s.ready(ctx(w.gs()))


def test_goto_point_without_a_target_is_not_ready_and_set_target_resets():
    s = nav_skills.GotoPoint()
    assert not s.ready(ctx(gs(0, 0))) and s.done(ctx(gs(0, 0)))
    s.set_target(5000, 0)
    assert s.ready(ctx(gs(0, 0))) and not s.done(ctx(gs(0, 0)))
    s.step(ctx(gs(0, 0)))
    assert s.nav is not None
    s.set_target(0, 5000)
    assert s.nav is None and s.target == (0, 5000)


def test_goto_point_stage_change_finishes_it_without_ending_the_run():
    s = nav_skills.GotoPoint({"x": 9000, "z": 0})
    s.step(ctx(gs(0, 0, stage="s00a")))
    c = ctx(gs(0, 0, stage="s01a"))
    assert s.done(c)
    # "done" (the Brain reads it as "skill finished"), never a fake DPAD_UP move that would be physically pressed
    mv = s.step(c)
    assert mv.kind == "done" and not mv.buttons
    assert not sb.get("goto_point").terminal


def test_goto_point_slides_around_a_wall_like_the_navigator():
    s = nav_skills.GotoPoint({"x": 8000, "z": 0})
    w = Sim((0, 0))
    wall = (1800, 2400, -600, 600)
    for _ in range(300):
        mv = s.step(ctx(w.gs()))
        if mv.kind != "move":
            break
        k = SPEED * mv.hold_s * (0.7 if len(mv.buttons) == 2 else 1)
        dx = sum(tr.AXIS[b][0] for b in sorted(mv.buttons)) * k
        dz = sum(tr.AXIS[b][1] for b in sorted(mv.buttons)) * k
        for nx, nz in ((w.pos[0] + dx, w.pos[1] + dz), (w.pos[0] + dx, w.pos[1]), (w.pos[0], w.pos[1] + dz)):
            if not (wall[0] <= nx <= wall[1] and wall[2] <= nz <= wall[3]):
                w.pos = [nx, nz]
                break
        if s.done(ctx(w.gs())):
            break
    assert w.pos[0] > 7000, w.pos


# -- flee_along_crumbs ----------------------------------------------------------------------------------------------------
def walk_east(skill, n=12):
    """Feed safe frames walking +x so crumbs accumulate."""
    for i in range(n):
        skill.observe(ctx(gs(i * 250, 0)))


def test_flee_records_crumbs_only_while_safe_and_spaced():
    s = nav_skills.FleeAlongCrumbs()
    walk_east(s)
    n = len(s.crumbs)
    assert 8 <= n <= 12
    s.observe(ctx(gs(3000, 0, alert=3)))  # hunted: this spot is not known clear
    s.observe(ctx(gs(3100, 0, o2=100)))
    s.observe(ctx(gs(3200, 0, life=10)))
    assert len(s.crumbs) == n
    s.observe(ctx(gs(2800, 0)))  # 50 units from the last crumb (2750): not another one
    assert len(s.crumbs) == n
    s.observe(ctx(gs(3000, 0)))  # 250 units on: a new one
    assert len(s.crumbs) == n + 1


def test_flee_is_ready_only_in_danger_and_with_somewhere_to_go():
    s = nav_skills.FleeAlongCrumbs()
    assert not s.ready(ctx(gs(0, 0, alert=3)))  # no crumbs, no enemies, no heading
    walk_east(s)
    assert not s.ready(ctx(gs(2750, 0)))  # safe
    for kw in ({"alert": 2}, {"alert": 3}, {"o2": 300}, {"life": 100}):
        assert s.ready(ctx(gs(2750, 0, **kw))), kw
    assert s.done(ctx(gs(2750, 0))) and not s.done(ctx(gs(2750, 0, alert=3)))
    assert s.ready(ctx(label="alert")) is False  # no position


def test_flee_backs_out_along_the_walked_path():
    s = nav_skills.FleeAlongCrumbs()
    walk_east(s)
    w = Sim((2750, 0))
    start = w.pos[0]
    for _ in range(40):
        c = ctx(w.gs(alert=3))
        if not s.ready(c):
            break
        mv = s.step(c)
        assert mv.kind == "move" and mv.buttons
        w.apply(mv)
    assert w.pos[0] < start - 1500, w.pos  # went back west along the crumbs


def test_flee_away_from_an_enemy_when_there_are_no_crumbs():
    s = nav_skills.FleeAlongCrumbs()
    world = SimpleNamespace(
        player_xyz=(0, 0, 0), alert=3, life=1024, max_life=1024, o2=1024, enemies=[SimpleNamespace(x=800, z=0)]
    )
    c = ctx(None, world)
    assert s.ready(c)
    mv = s.step(c)
    assert mv.buttons == frozenset({"DPAD_LEFT"}) and "enemy" in mv.why


def test_flee_reverses_the_heading_walked_before_the_danger_when_nothing_else_is_known():
    s = nav_skills.FleeAlongCrumbs()
    s.heading = "DPAD_UP"
    mv = s.step(ctx(gs(0, 0, alert=3)))
    assert mv.buttons == frozenset({"DPAD_DOWN"})
    s2 = nav_skills.FleeAlongCrumbs()
    for z in (0, -100, -200, -300):  # walking up (-z), crumbs too sparse to matter
        s2.observe(ctx(gs(0, z)))
    assert s2.heading == "DPAD_UP"


def test_flee_keeps_its_heading_once_the_crumbs_are_used_up():
    s = nav_skills.FleeAlongCrumbs()
    s.last_buttons = frozenset({"DPAD_LEFT"})
    mv = s.step(ctx(gs(0, 0, alert=3)))
    assert mv.buttons == frozenset({"DPAD_LEFT"})


def test_flee_slides_sideways_when_stuck():
    s = nav_skills.FleeAlongCrumbs()
    walk_east(s)
    seen = set()
    for _ in range(12):  # position never changes: a wall
        mv = s.step(ctx(gs(2750, 0, alert=3)))
        assert mv.buttons
        seen |= mv.buttons
    assert seen & {"DPAD_UP", "DPAD_DOWN"}, seen


def test_flee_reset_forgets_crumbs_and_heading_and_a_teleport_clears_them():
    s = nav_skills.FleeAlongCrumbs()
    walk_east(s)
    s.step(ctx(gs(2750, 0, alert=3)))
    assert s.crumbs and s.last_buttons is not None
    s.reset()
    assert not s.crumbs and s.last_buttons is None and s.stuck == 0
    walk_east(s)
    s.observe(ctx(gs(50000, 0)))  # respawn far away
    assert len(s.crumbs) == 1


def test_flee_with_no_position_stops_rather_than_guessing():
    assert nav_skills.FleeAlongCrumbs().step(ctx()).kind == "stop"


# -- catalog --------------------------------------------------------------------------------------------------------------
def test_catalog_lists_every_registered_skill_and_regenerates_identically(tmp_path):
    out = tmp_path / "CAT.md"
    a = docgen.generate(out, docgen.COMBOS)
    assert out.read_text(encoding="utf-8") == a
    assert docgen.generate(tmp_path / "CAT2.md", docgen.COMBOS) == a
    for n in sb.all():
        assert f"### `{n}`" in a
    for title in ("Summary", "Ready when", "Inputs", "Outputs", "Risks", "Source", "Verified by"):
        assert f"- {title}:" in a
    for combo in ("rule_only", "rule_plus_vision", "table_learner", "llm_planner", "nitrogen_policy", "ensemble_vote"):
        assert f"### `{combo}`" in a
    assert "non-commercial" in a
    assert a.endswith("\n") and "\r" not in a


def test_catalog_renders_an_empty_registry():
    assert "No skills are registered." in docgen.render_catalog({}, None)


def test_catalog_is_deterministic_in_registry_order():
    sb.load_builtin()
    skills = sb.all()
    rev = dict(reversed(list(skills.items())))
    assert docgen.render_catalog(skills, None) == docgen.render_catalog(rev, None)


# -- purity ---------------------------------------------------------------------------------------------------------------
LIVE = ROOT / "agent-eval" / "live"
FORBIDDEN = re.compile(
    r"time\.(time|monotonic|perf_counter|sleep|process_time)|import time\b|from time\b|datetime|subprocess|\bsocket\b|"
    r"\bos\.(system|popen|environ|listdir|remove)|ctypes|winfocus|\.sendinput|keybd_event|"
    r"(?m:^\s*(from|import)\s+(aether|output_guard|kbm|nav_runner|agent_runner))"
)
IO = re.compile(r"\bopen\(|read_text|write_text|read_bytes|write_bytes|\.mkdir|\.unlink")


@pytest.mark.parametrize("rel", ["skills/base.py", "skills/navigate.py"])
def test_skill_modules_have_no_clock_input_or_file_io(rel):
    src = (LIVE / rel).read_text(encoding="utf-8")
    assert not FORBIDDEN.search(src), FORBIDDEN.search(src)
    assert not IO.search(src), IO.search(src)


def test_brain_module_has_no_clock_or_input_and_io_only_in_load_combos():
    import skills.brain as sbrain

    src = (LIVE / "skills" / "brain.py").read_text(encoding="utf-8")
    assert not FORBIDDEN.search(src), FORBIDDEN.search(src)
    stripped = src.replace(inspect.getsource(sbrain.load_combos), "")
    assert not IO.search(stripped), IO.search(stripped)


def test_skills_run_with_clock_and_file_access_disabled(monkeypatch):
    sb.load_builtin()

    def no(*a, **k):
        raise AssertionError("a skill touched the clock or a file")

    for fn in ("time", "monotonic", "perf_counter", "sleep", "process_time"):
        monkeypatch.setattr(time, fn, no)
    monkeypatch.setattr(builtins, "open", no)
    w = Sim((0, 0))
    skills = [
        nav_skills.WalkTrail({"points": TRAIL}),
        nav_skills.GotoPoint({"x": 4000, "z": 0}),
        nav_skills.FleeAlongCrumbs(),
    ]
    for i in range(40):
        c = ctx(w.gs(alert=3 if i > 30 else 0), now=i * 0.25, seq=i)
        for s in skills:
            s.observe(c)
            if s.ready(c):
                w.apply(s.step(c))
            s.done(c)


def test_my_files_name_no_commercial_titles_or_characters():
    names = [
        LIVE / "skills" / "base.py",
        LIVE / "skills" / "navigate.py",
        LIVE / "skills" / "brain.py",
        LIVE / "skills" / "docgen.py",
        LIVE / "brain.py",
        ROOT / "game-packs" / "mgs1" / "brain-combos.json",
        ROOT / "engineering" / "SKILLS-CATALOG.md",
        Path(__file__),
        Path(__file__).with_name("test_brain.py"),
    ]
    parts = [
        "met" + "al gear",
        "sol" + "id sn" + "ake",
        r"\bsn" + "ake\b",
        "kon" + "ami",
        "ota" + "con",
        "oce" + "lot",
        r"\bmg" + "s[23]\b",
    ]
    banned = re.compile("|".join(parts), re.I)
    for p in names:
        if p.exists():
            assert not banned.search(p.read_text(encoding="utf-8")), p


def test_combo_and_move_problems_report_malformed_steps_instead_of_raising_other_errors():
    """SYNTHETIC: malformed steps give ValueError from combo() and a problem list from move_problems()."""
    with pytest.raises(ValueError):
        sb.combo([object()])
    with pytest.raises(ValueError):
        sb.combo([Step(frozenset({"EAST"}), "slow", 0.05)])
    bad = sb.ComboMove("combo", frozenset(), 0.2, "x", (Step(frozenset({"EAST"}), "slow", 0.05),))
    assert sb.move_problems(bad)


def test_nan_readings_are_treated_as_unknown():
    """SYNTHETIC: NaN life / alert / oxygen read as unknown, not as full life or an exception."""
    nan = float("nan")
    g = tl.GameState(0.0, stage="s00a", x=0, y=None, z=0, life=nan, max_life=1024, alert=nan, raw={"o2": nan})
    c = ctx(g)
    assert sb.alert_level(c) == 0 and sb.life_frac(c) is None and sb.oxygen(c) is None
