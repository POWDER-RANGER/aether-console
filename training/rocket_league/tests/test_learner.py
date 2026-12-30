import dataclasses

import numpy as np
import torch
from rltrain import checkpoints
from rltrain.learner import Learner, advantages
from rltrain.settings import Train

SMALL = Train(network=(32, 32), minibatches=2, epochs=4, learning_rate=3e-3, entropy=0.0, seed=1)


def test_advantages_match_the_sum_written_out():
    gamma, lam = 0.9, 0.5
    reward = np.array([[1.0], [2.0], [4.0]])
    value, after = np.array([[0.5], [0.25], [1.0]]), np.array([[0.25], [1.0], [3.0]])
    d = [1 + 0.9 * 0.25 - 0.5, 2 + 0.9 * 1 - 0.25, 4 + 0.9 * 3 - 1]
    k = gamma * lam
    none = np.zeros((3, 1), bool)
    whole = advantages(reward, value, after, none, gamma, lam)[:, 0]
    assert np.allclose(whole, [d[0] + k * d[1] + k * k * d[2], d[1] + k * d[2], d[2]])
    split = none.copy()
    split[1] = True  # a new match starts here, so nothing later may count toward the first two decisions
    assert np.allclose(advantages(reward, value, after, split, gamma, lam)[:, 0], [d[0] + k * d[1], d[1], d[2]])


def play(learner, rounds, cut=False):
    """A tiny game: the right choice is whichever of four lights is on. Every decision is its own match."""
    random, share = np.random.default_rng(0), 0.0
    for _ in range(rounds):
        light = random.integers(0, 4, (33, 16))
        obs = np.eye(4, dtype=np.float32)[light]
        choice, odds = learner.choose(obs[:-1].reshape(-1, 4))
        choice, odds = choice.reshape(32, 16), odds.reshape(32, 16)
        reward = (choice == light[:-1]).astype(np.float32)
        over = np.ones((32, 16), bool)
        cuts = over if cut else ~over
        learner.learn(obs, choice, odds, reward, over, cuts, obs[:-1][cuts])
        share = reward.mean()
    return share


def test_it_learns_a_game_with_a_known_answer():
    learner = Learner(SMALL, 4, 4, 16, "cpu")
    assert play(learner, 1) < 0.5
    assert play(learner, 40) > 0.95


def test_a_match_that_ran_out_of_time_still_has_a_future():
    # Only the guess for the last thing seen separates the two, so the critic must end up expecting more.
    sure = dataclasses.replace(SMALL, gamma=0.9)
    guesses = []
    for cut in (False, True):
        learner = Learner(sure, 4, 4, 16, "cpu")
        play(learner, 60, cut)
        guesses.append(learner.values(np.eye(4, dtype=np.float32)).mean())
    assert guesses[1] > 2 * guesses[0] > 0


def test_a_restored_learner_goes_on_exactly_as_the_first(tmp_path):
    first = Learner(SMALL, 4, 4, 16, "cpu")
    play(first, 3)
    second = Learner(dataclasses.replace(SMALL, seed=9), 4, 4, 16, "cpu")
    second.restore(checkpoints.load(checkpoints.save(tmp_path, 3, first.state(), keep=1, max_total_mb=1)))
    for learner in (first, second):
        learner.scale.total[:] = 0  # matches start fresh on a resume
        torch.manual_seed(5)
        play(learner, 2)
    a, b = first.state(), second.state()
    assert all(
        torch.equal(x, y) for p, q in zip(a["actor"] + a["critic"], b["actor"] + b["critic"]) for x, y in zip(p, q)
    )
    assert a["scale"] == b["scale"]
