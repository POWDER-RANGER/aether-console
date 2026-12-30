"""Checkpoints, limits, scoring, the field view and the exported bot, with an untrained network."""

import tomllib

import numpy as np
import pytest
import torch
from rltrain import checkpoints
from rltrain.__main__ import main
from rltrain.env import ACTION_COUNT, OBS_SIZE, make_env
from rltrain.export import export
from rltrain.fieldview import HEIGHT, WIDTH, draw, point
from rltrain.limits import Limits
from rltrain.play import score
from rltrain.policy import Policy
from rltrain.settings import Budget, load_stage


@pytest.fixture
def bot():
    policy = Policy.untrained((32, 16), OBS_SIZE, ACTION_COUNT, seed=3)
    policy.meta = {"name": "test", "decision_ticks": 8}
    return policy


def state_of(policy):
    return {"facts": policy.meta, "actor": [[torch.tensor(w), torch.tensor(b)] for w, b in policy.layers]}


def test_the_numpy_bot_agrees_with_pytorch(bot):
    x = torch.randn(20, OBS_SIZE)
    y = x
    for i, (w, b) in enumerate(bot.layers):
        y = y @ torch.tensor(w).T + torch.tensor(b)
        y = y.relu() if i < len(bot.layers) - 1 else y
    assert np.allclose(bot.scores(x.numpy()), y.numpy(), atol=1e-5)


def test_choosing_follows_the_odds(bot):
    obs = np.zeros(OBS_SIZE)
    odds = np.exp(bot.scores(obs) - bot.scores(obs).max())
    odds /= odds.sum()
    random = np.random.default_rng(0)
    counts = np.bincount([bot.choose(obs, random) for _ in range(20_000)], minlength=ACTION_COUNT) / 20_000
    assert np.abs(counts - odds).max() < 0.01
    assert bot.choose(obs) == odds.argmax()


def test_a_checkpoint_round_trip_and_pruning(tmp_path, bot):
    for steps in (100, 2_000, 30_000, 400_000):
        checkpoints.save(tmp_path, steps, state_of(bot), keep=3, max_total_mb=500)
    assert [int(p.stem) for p in checkpoints.saved(tmp_path)] == [2_000, 30_000, 400_000]
    (tmp_path / "000000500000.saving").write_bytes(b"cut short")
    newest = checkpoints.newest(tmp_path)
    assert newest.stem == "000000400000"
    back = checkpoints.policy(newest)
    obs = np.ones(OBS_SIZE)
    assert np.allclose(back.scores(obs), bot.scores(obs)) and back.meta == bot.meta
    checkpoints.prune(tmp_path, keep=3, max_total_mb=1e-6)
    assert checkpoints.saved(tmp_path) == [newest]


def test_a_checkpoint_cannot_carry_code(tmp_path):
    class Trap:
        def __reduce__(self):
            return print, ("ran",)

    torch.save({"facts": Trap()}, tmp_path / "1.pt")
    with pytest.raises(Exception, match="[Ww]eights"):
        checkpoints.load(tmp_path / "1.pt")


def test_limits_count_every_launch(tmp_path):
    now = [0.0]
    budget = Budget(max_hours=2.0, price_per_hour=0.5, max_dollars=5.0)
    before = {"hours": 9.0, "dollars": 4.5}
    limits = Limits(budget, tmp_path / "STOP", before, max_steps=1000, clock=lambda: now[0])
    assert limits.reason(999) is None
    assert "1,000 steps" in limits.reason(1000)
    now[0] = 3601.0
    assert "$5.00 limit" in limits.reason()
    limits.budget = Budget(max_hours=1.0)
    assert "1 hour limit" in limits.reason()
    (tmp_path / "STOP").touch()
    assert "you asked" in limits.reason()


def test_scoring_is_repeatable(bot):
    options = {"arena": "generated", "ticks": 8, "matches": 3, "seed": 4, "best": False}
    stage = load_stage("touch")
    first, second = score(bot, stage, **options), score(bot, stage, **options)
    assert first == second and first["matches"] == 3 and 0.3 < first["minutes"] <= 0.51


def test_the_field_view_puts_things_where_they_are():
    env = make_env(load_stage("play"), seed=2)
    env.reset()
    state = env.state
    state.ball.position = np.array([0.0, 4000.0, 93.0])
    picture = draw(state, score=(2, 1), title="t", note="n")
    assert picture.size == (WIDTH, HEIGHT)
    assert picture.getpixel(tuple(map(int, point(0, 4000)))) == (0xF4, 0xF6, 0xF8)
    assert point(0, 4000)[0] > WIDTH / 2  # orange's end is on the right


def test_steering_right_turns_right_on_the_picture():
    env = make_env(load_stage("touch"), seed=2)
    env.reset()
    table = env.action_parser.parser.make_lookup_table()
    right = next(i for i, row in enumerate(table) if row.tolist() == [1, 1, 0, 1, 0, 0, 0, 0])
    headings = []
    for _ in range(12):
        env.step({"blue-0": np.array([right])})
        x, y, _ = env.state.cars["blue-0"].physics.forward
        (ax, ay), (bx, by) = point(0, 0), point(1000 * x, 1000 * y)
        headings.append((bx - ax, by - ay))
    (ax, ay), (bx, by) = headings[4], headings[-1]
    assert ax * by - ay * bx > 0  # clockwise, with the picture's y axis pointing down


def test_the_exported_bot_loads_in_rlbot_and_decides_like_the_trained_one(tmp_path, bot, monkeypatch):
    from rlbot import flat
    from rlbot.config import load_match_config, load_player_config

    folder = export(bot, tmp_path / "my bot", python=r"C:\Some Where\python.exe")
    settings = tomllib.loads((folder / "bot.toml").read_text(encoding="utf-8"))["settings"]
    assert settings["run_command"] == r'"C:\Some Where\python.exe" bot.py'
    assert load_player_config(folder / "bot.toml", 1) is not None
    assert len(load_match_config(folder / "match.toml").player_configurations) == 2
    with pytest.raises(FileExistsError):
        export(bot, folder)

    monkeypatch.syspath_prepend(str(folder))
    monkeypatch.setenv("RLBOT_AGENT_ID", "test")
    import bot as exported

    env = make_env(load_stage("play"), seed=6)
    start = env.reset()
    packet = packet_from(env.state)
    for index, seat in enumerate(("blue-0", "orange-0")):
        me = object.__new__(exported.TrainedBot)
        me.index, me.field_info, me.match_config = index, field_info(), flat.MatchConfiguration()
        me.initialize()
        controls = me.get_output(packet)
        # What the bot computes from the game's packet is what it was shown in training.
        rebuilt = me.obs.build_obs([index + 1], me.state, {})[index + 1]
        assert np.allclose(rebuilt, start[seat], atol=2e-3)
        row = me.table[bot.choose(start[seat])]
        assert (controls.throttle, controls.steer, controls.boost) == (row[0], row[1], bool(row[6]))
    assert me.get_output(flat.GamePacket()).throttle == 0


def field_info():
    from rlbot import flat
    from rlgym.rocket_league.common_values import BOOST_LOCATIONS

    pads = [flat.BoostPad(flat.Vector3(*p), p[2] > 72) for p in BOOST_LOCATIONS]
    return flat.FieldInfo(boost_pads=pads)


def packet_from(state):
    from rlbot import flat

    def physics(body):
        pitch, yaw, roll = body.euler_angles
        return flat.Physics(
            flat.Vector3(*map(float, body.position)),
            flat.Rotator(float(pitch), float(yaw), float(roll)),
            flat.Vector3(*map(float, body.linear_velocity)),
            flat.Vector3(*map(float, body.angular_velocity)),
        )

    players = [
        flat.PlayerInfo(
            physics=physics(car.physics),
            team=car.team_num,
            boost=float(car.boost_amount),
            player_id=i + 1,
            air_state=flat.AirState.OnGround,
        )
        for i, car in enumerate(state.cars.values())
    ]
    ball = flat.BallInfo(physics=physics(state.ball), shape=flat.SphereShape(182.5))
    pads = [flat.BoostPadState(True, 0.0) for _ in state.boost_pad_timers]
    info = flat.MatchInfo(frame_num=100, match_phase=flat.MatchPhase.Active)
    return flat.GamePacket(players=players, boost_pads=pads, balls=[ball], match_info=info)


def test_commands_explain_what_is_missing(tmp_path, capsys):
    config = tmp_path / "config.toml"
    config.write_text(f"[checkpoints]\nfolder = '{(tmp_path / 'runs').as_posix()}'", encoding="utf-8")
    assert main(["export", "--config", str(config), "--to", str(tmp_path / "x")]) == 2
    assert "no checkpoint yet" in capsys.readouterr().err
    assert main(["stop", "--config", str(config), "--name", "nobody"]) == 2
    (tmp_path / "runs" / "idle").mkdir(parents=True)
    assert main(["stop", "--config", str(config), "--name", "idle", "--wait", "1"]) == 1
    assert not (tmp_path / "runs" / "idle" / "STOP").exists()
