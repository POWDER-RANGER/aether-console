"""VR practice: the catalogue, the stand-in room, the loop, the learner, the speed checks. All SYNTHETIC: no game, no
real speed tool and no Windows here."""

import json
import shutil
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from training.mgs_vr import baselines, catalogue, experiment, probe, rewards, safety, speed, standin  # noqa: E402
from training.mgs_vr.env import ACTIONS, SetupFailure  # noqa: E402
from training.mgs_vr.learner import Learner  # noqa: E402
from training.mgs_vr.practice import Attempt, Ladder, attempt, judge, practise  # noqa: E402
from training.mgs_vr.promote import promote  # noqa: E402
from training.mgs_vr.senses import NAMES, Senses, cone_margin  # noqa: E402

POINTS = rewards.load("sneaking")


@pytest.fixture
def tmp_path():
    """Outside the repository, where the model registry keeps its versions (see tests/agent_eval/conftest.py)."""
    path = Path(tempfile.mkdtemp(prefix="aether-test-")).resolve()
    yield path
    shutil.rmtree(path, ignore_errors=True)


# --- the stage list and the points
def test_catalogue_has_300_sourced_stages_in_order():
    rows = catalogue.stages()
    assert len(rows) == len({r.id for r in rows}) == 300
    assert [r.order for r in rows] == sorted(r.order for r in rows)
    assert rows[0].goal == "reach_goal" and rows[0].weapon is None and "spotted" in rows[0].ends_on
    assert all(r.sources for r in rows)
    assert all(
        r.time_limit_s or r.time_limit_note.split(":")[0] in ("none", "unknown") or "unknown" in r.time_limit_note
        for r in rows
    )


def test_catalogue_refuses_a_wrong_count_and_a_missing_source():
    doc = catalogue.load()
    doc["groups"][0]["stages"] += 1
    doc["groups"][1]["sources"] = []
    said = " ".join(catalogue.check(doc))
    assert "do not add up" in said and "needs a listed source" in said


def test_rewards_come_from_the_file_and_a_typo_is_an_error():
    assert rewards.score({"goal": 1, "decision": 10}, POINTS) == pytest.approx(0.9)
    assert rewards.load("advanced")["spotted"] > POINTS["spotted"]  # being seen does not end Advanced
    with pytest.raises(KeyError):
        rewards.score({"gaol": 1}, POINTS)


# --- the stand-in room
@pytest.mark.parametrize("level", standin.LEVELS)
def test_every_room_repeats_and_can_be_won(level):
    for n in range(8):
        a = standin.room(f"{level}:{n}")
        standin.room.cache_clear()
        b = standin.room(f"{level}:{n}")
        assert (a.walls == b.walls).all() and a.guards == b.guards and a.best == b.best <= standin.LIMIT


def test_view_agrees_with_the_live_tools_cone_and_walls_block_it():
    open_floor = np.zeros((standin.ROWS, standin.COLS), bool)
    guard = standin.centre((8, 6))
    seen = standin.view(open_floor, *guard, 90.0)  # facing +x
    for r in range(standin.ROWS):
        for c in range(standin.COLS):
            m = cone_margin(standin.centre((c, r)), guard, 90.0, standin.RANGE)
            assert seen[r, c] == (m <= 0), (c, r)
    wall = open_floor.copy()
    wall[6, 10] = True
    assert seen[6, 11] and not standin.view(wall, *guard, 90.0)[6, 11]


def test_room_ends_on_goal_sight_and_time():
    ground = standin.StandIn([])
    out = attempt(ground, "walk:1", lambda rows, obs: 0, POINTS)
    assert (out.outcome, out.decisions) == ("timeout", standin.LIMIT)
    with pytest.raises(RuntimeError):
        ground.step("up")
    ends = {attempt(ground, f"pair:{n}", baselines.straight, POINTS).outcome for n in range(12)}
    assert {"spotted", "clear"} <= ends


# --- the loop
def test_a_failed_start_and_late_frames_are_never_scored():
    class Broken(standin.StandIn):
        def reset(self, stage):
            raise SetupFailure("no start screen")

    class Late(standin.StandIn):
        def step(self, action):
            s = super().step(action)
            return type(s)(s.obs, s.events, s.outcome, s.frames + 1)

    assert attempt(Broken([]), "walk:1", baselines.straight, POINTS) == Attempt("walk:1", "setup_failure")
    got = judge(Late([]), ["walk:1", "walk:2"], baselines.straight, POINTS)
    assert got["attempts"] == 0 and got["setup_failures"] == 2 and got["clear_rate"] == 0


def test_ladder_climbs_only_on_its_own_rung_and_revisits():
    ladder = Ladder([["a"], ["b"]], np.random.default_rng(0), bar=0.8, window=10, revisit=0.5)
    for _ in range(9):
        ladder.next()
        ladder.report("clear")
    ladder.next()
    ladder.report("setup_failure")
    assert ladder.rung == 0
    ladder.next()
    ladder.report("clear")
    assert ladder.rung == 1
    assert {ladder.next() for _ in range(40)} == {"a", "b"}


# --- the learner
def test_senses_treat_directions_alike():
    """Turning the whole picture by 90 degrees moves the rows, not what is in them."""
    from world_state import Enemy, WorldState

    from training.mgs_vr.env import Observation

    def look(goal, guard, yaw, clearance):
        e = Enemy(id=1, x=guard[0], y=0, z=guard[1], yaw=yaw, vision_len=3000)
        return Senses().look(Observation(WorldState(player_xyz=(0, 0, 0), enemies=(e,)), goal, clearance))

    right = look((4000, 0), (2000, 0), 3072, {"right": 1000, "left": 0, "up": 500, "down": 3000})
    down = look((0, 4000), (0, 2000), 2048, {"down": 1000, "up": 0, "right": 500, "left": 3000})
    for a, b in (("wait", "wait"), ("right", "down"), ("left", "up"), ("up", "right"), ("down", "left")):
        assert right[ACTIONS.index(a)] == pytest.approx(down[ACTIONS.index(b)], abs=1e-3), a


def test_learner_learns_which_move_pays_and_survives_saving():
    learner = Learner(seed=3, sync=50)
    rows = np.zeros((5, len(NAMES)), np.float32)
    rows[:, 0] = 1
    rows[:, 2] = (0, 1, -1, 0, 0)
    for _ in range(300):
        for i in range(5):
            learner.remember(rows[i], float(rows[i, 2]), rows, True)
    for _ in range(300):
        learner.learn()
    assert learner.choose(rows) == 1
    again = Learner.from_json(json.loads(json.dumps(learner.to_json())))
    assert again.scores(rows) == pytest.approx(learner.scores(rows), abs=1e-3)
    with pytest.raises(ValueError):
        Learner.from_json({**learner.to_json(), "senses": ["other"]})


def test_practice_beats_its_own_start_on_rooms_it_never_saw():
    ground, learner = standin.StandIn([]), Learner(0)
    fresh = [f"walk:{n}" for n in range(500000, 500030)]
    play = lambda rows, obs: learner.choose(rows)
    before = judge(ground, fresh, play, POINTS)["clear_rate"]
    practise(ground, learner, Ladder([[f"walk:{n}" for n in range(60)]], np.random.default_rng(0)), POINTS, 150)
    after = judge(ground, fresh, play, POINTS)["clear_rate"]
    assert learner.attempts == 150 and after >= before + 0.3


def test_room_numbers_for_training_checking_and_the_final_test_never_meet():
    assert not set(experiment.TRAIN) & set(experiment.CHECK)
    assert not (set(experiment.TRAIN) | set(experiment.CHECK)) & set(experiment.TEST)


def test_promotion_is_judged_at_normal_speed_and_only_upwards(tmp_path):
    from learning import Registry

    speeds = []

    class Ground(standin.StandIn):
        def set_speed(self, factor):
            super().set_speed(factor)
            speeds.append(factor)

        def step(self, action):
            assert self.speed == 1
            return super().step(action)

    ground, held = Ground([]), [f"walk:{n}" for n in range(600000, 600010)]
    ground.set_speed(4)
    good = Learner(1)
    practise(
        standin.StandIn([]), good, Ladder([[f"walk:{n}" for n in range(60)]], np.random.default_rng(1)), POINTS, 120
    )
    registry = Registry(tmp_path)
    assert promote(registry, "vr", good, ground, held) == ("v0001", True)
    assert promote(registry, "vr", Learner(5), ground, held) == ("v0002", False)
    assert registry.current("vr") == "v0001" and speeds == [4, 1, 1]


# --- safety
@pytest.mark.parametrize(
    "name", ["RocketLeague.exe", "EasyAntiCheat_EOS.exe", "BEService.exe", "FortniteClient-Win64-Shipping_EAC.exe"]
)
def test_guarded_games_stop_practice(name):
    with pytest.raises(safety.Unsafe, match="Close it"):
        safety.check(["explorer.exe", name])
    with pytest.raises(safety.Unsafe):
        safety.check(None)  # cannot tell counts as unsafe
    safety.check(["explorer.exe", "mgsvr.exe"])


def test_practice_stops_in_the_middle_when_a_guarded_game_opens():
    now, seen = [0.0], ["mgsvr.exe"]
    watch = safety.Watch(lambda: seen, every=2, clock=lambda: now[0])

    class Ground(standin.StandIn):
        def step(self, action):
            now[0] += 0.5
            if now[0] > 5:
                seen.append("RocketLeague.exe")
            return super().step(action)

    with pytest.raises(safety.Unsafe):
        practise(Ground([]), Learner(0), Ladder([["walk:1"]], np.random.default_rng(0)), POINTS, 50, guard=watch)
    assert now[0] <= 8


# --- the speed tool, against a pretend bridge
class Bridge:
    def __init__(self, bad=None):
        self.said, self.bad = [], bad

    def __call__(self, command):
        self.said.append(command)
        return "ERROR no" if self.bad and command.startswith(self.bad) else "OK"


@pytest.fixture
def program(tmp_path):
    p = tmp_path / "mgsvr.exe"
    p.write_bytes(b"pretend")
    return p, safety.hashlib.sha256(b"pretend").hexdigest()


def tool(program, bridge, names=("mgsvr.exe",), ceiling=4):
    return speed.OpenSpeedy("bridge32.exe", 42, *program, ceiling=ceiling, send=bridge, names=lambda: list(names))


def test_speed_tool_always_puts_the_game_back(program):
    bridge = Bridge()
    with pytest.raises(KeyError), tool(program, bridge) as t:
        t.set(4)
        with pytest.raises(ValueError):
            t.set(5)  # above the measured ceiling
        raise KeyError("training broke")
    assert bridge.said == ["SETSPEED 1", "INJECT 42", "SETSPEED 4", "SETSPEED 1", "DISABLE 42", "EJECT 42", "SHUTDOWN"]


def test_speed_tool_cleans_up_when_attaching_fails(program):
    bridge = Bridge(bad="INJECT")
    with pytest.raises(RuntimeError, match="INJECT"), tool(program, bridge):
        pass
    assert bridge.said[-3:] == ["DISABLE 42", "EJECT 42", "SHUTDOWN"]


def test_speed_tool_touches_only_the_checked_program(program, tmp_path):
    path, digest = program
    other = tmp_path / "RocketLeague.exe"
    other.write_bytes(b"pretend")
    for args, names in (((other, digest), ()), ((path, "0" * 64), ()), ((path, ""), ()),
                        ((path, digest), ("RocketLeague.exe",)), ((path, digest), ("OpenSpeedy.exe",))):  # fmt: skip
        bridge = Bridge()
        with pytest.raises(safety.Unsafe):
            tool(args, bridge, names)
        assert bridge.said == []


# --- how fast is still the same game
class Hurried(standin.StandIn):
    """Pretends that above `breaks` times normal speed the guards' clock runs ahead."""

    def __init__(self, breaks, noise=0):
        super().__init__([])
        self.breaks, self.noise, self.clock, self.loads = breaks, noise, 0.0, 0

    def reset(self, stage):
        self.loads += 1
        self.clock += 2
        return super().reset(stage)

    def step(self, action):
        self.clock += 0.2 / self.speed
        if self.speed > self.breaks or (self.noise and self.loads % 2):
            self.t = min(self.t + 1, standin.LIMIT - 1)
        return super().step(action)


def recorded(stage):
    ground, moves = standin.StandIn([]), []

    def pick(rows, obs):
        moves.append(ACTIONS[baselines.careful(rows, obs)])
        return ACTIONS.index(moves[-1])

    assert attempt(ground, stage, pick, POINTS).outcome == "clear"
    return moves


def winnable():
    g = standin.StandIn([])
    return next(
        s for s in (f"patrol:{n}" for n in range(50)) if attempt(g, s, baselines.careful, POINTS).outcome == "clear"
    )


def test_ceiling_stops_before_the_speed_that_changes_the_run():
    stage = winnable()
    ground = Hurried(breaks=4)
    got = speed.find_ceiling(ground, stage, recorded(stage), clock=lambda: ground.clock)
    assert got["ceiling"] == 4 and got["training_speed"] == 3 and ground.speed == 1
    assert [r["speed"] for r in got["rows"]] == [1, 2, 4, 8, 3]
    rate = {r["speed"]: r["attempts_per_hour"] for r in got["rows"]}
    assert rate[1] < rate[2] < rate[4] < 3600 / 2  # the restart itself does not get faster here


def test_ceiling_is_one_when_the_game_does_not_repeat_itself():
    stage = winnable()
    ground = Hurried(breaks=99, noise=1)
    got = speed.find_ceiling(ground, stage, recorded(stage), clock=lambda: ground.clock)
    assert got["training_speed"] == 1 and "twice at normal speed" in got["why"]


def test_attempts_an_hour():
    assert speed.per_hour(15, 5) == 180
    assert speed.per_hour(15, 5, speed=3, copies=2) == 720
    with pytest.raises(ValueError):
        speed.per_hour(0, 5)


# --- reading the program's file
def tiny_program(imports):
    """The smallest 32-bit Windows program file with an import list."""
    base, body = 0x1000, bytearray(20 * (len(imports) + 1))
    for i, (dll, funcs) in enumerate(imports.items()):
        rvas = []
        for f in funcs:
            rvas.append(base + len(body))
            body += b"\0\0" + f.encode() + b"\0"
        name = base + len(body)
        body += dll.encode() + b"\0"
        table = base + len(body)
        body += struct.pack(f"<{len(rvas) + 1}I", *rvas, 0)
        struct.pack_into("<IIIII", body, 20 * i, table, 0, 0, name, table)
    head = bytearray(0x200)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x40)
    head[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HH", head, 0x44, 0x14C, 1)
    struct.pack_into("<H", head, 0x54, 0xE0)
    struct.pack_into("<H", head, 0x58, 0x10B)
    struct.pack_into("<I", head, 0x58 + 104, base)
    struct.pack_into("<IIII", head, 0x58 + 0xE0 + 8, len(body), base, len(body), 0x200)
    return bytes(head + body)


def test_probe_reads_clock_screen_and_controller_use(tmp_path):
    p = tmp_path / "mgsvr.exe"
    p.write_bytes(
        tiny_program({"WINMM.dll": ["timeGetTime", "timeSetEvent", "joyGetPosEx"], "DDRAW.dll": ["DirectDrawCreate"]})
    )
    got = probe.report(p)
    assert got["bits"] == 32 and got["timers"] == ["timeGetTime", "timeSetEvent"]
    assert got["timers_the_speed_tool_misses"] == ["timeSetEvent"]
    assert got["screen"] == ["ddraw.dll"] and got["controller"] == ["joyGetPosEx"]
    p.write_bytes(b"not a program")
    with pytest.raises(ValueError):
        probe.report(p)
