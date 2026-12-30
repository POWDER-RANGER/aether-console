"""The generated arena behaves like a field: closed walls, open goals, drivable wall feet."""

import numpy as np
import pytest
import RocketSim as rs
from rltrain.arena import build_triangles, start_simulator


@pytest.fixture(scope="module")
def field():
    start_simulator()
    return rs.Arena(rs.GameMode.SOCCAR)


def roll(field, position, velocity, ticks=360):
    ball = rs.BallState()
    ball.pos, ball.vel = rs.Vec(*position), rs.Vec(*velocity)
    field.ball.set_state(ball)
    path = []
    for _ in range(ticks):
        field.step(1)
        path.append(field.ball.get_state().pos.as_numpy())
    return np.array(path)


def test_it_is_symmetric():
    points = {tuple(p) for p in build_triangles().reshape(-1, 3).round(1).tolist()}
    assert {(-x, y, z) for x, y, z in points} == points
    assert {(x, -y, z) for x, y, z in points} == points


@pytest.mark.parametrize("end", [1, -1])
def test_the_back_wall_and_the_crossbar_stop_the_ball(field, end):
    assert abs(roll(field, (2000, 0, 800), (0, 3000 * end, 300))[:, 1]).max() < 5120
    assert abs(roll(field, (0, 3000 * end, 1000), (0, 3000 * end, 300))[:, 1]).max() < 5120


@pytest.mark.parametrize("end", [1, -1])
def test_a_shot_goes_in_and_stays_in_the_net(field, end):
    deepest = abs(roll(field, (0, 3000 * end, 100), (0, 2500 * end, 0))[:, 1]).max()
    assert 5215.5 < deepest < 6000


def test_corners_stop_the_ball(field):
    path = abs(roll(field, (3000, 3000, 800), (2000, 2000, 300)))
    assert (path[:, 0] + path[:, 1]).max() < 4096 + 5120 - 1152


@pytest.mark.parametrize("sideways", [1, -1])
def test_a_car_can_drive_up_the_wall(field, sideways):
    car = field.add_car(rs.Team.BLUE)
    state = rs.CarState()
    state.pos = rs.Vec(3000 * sideways, 0, 17)
    state.rot_mat = rs.Angle(yaw=0 if sideways > 0 else np.pi).as_rot_mat()
    car.set_state(state)
    car.set_controls(rs.CarControls(throttle=1))
    field.step(280)
    after = car.get_state()
    field.remove_car(car)
    assert after.pos.z > 600 and after.is_on_ground


def test_the_generated_arena_stays_in_charge_after_rlgym_starts(field):
    """rlgym ships its own arena files and tries to load them; ours must already be in place."""
    from rlgym.rocket_league.sim import RocketSimEngine

    before = roll(field, (2000, 0, 800), (0, 3000, 300))
    engine = RocketSimEngine()
    assert np.allclose(roll(engine._arena, (2000, 0, 800), (0, 3000, 300)), before)


def test_a_second_arena_in_one_process_is_refused():
    start_simulator()
    with pytest.raises(RuntimeError, match="already runs"):
        start_simulator("somewhere/else")
