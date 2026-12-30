import dataclasses
import os
import signal
import threading

import numpy as np
import pytest
import torch
from rltrain import checkpoints
from rltrain.env import OBS_SIZE
from rltrain.learner import Learner
from rltrain.settings import Budget, Checkpoints, SettingsError, load_config, load_stage
from rltrain.train import train

STAGE = load_stage("touch")


def small(folder, **changes):
    config = load_config()
    quick = dataclasses.replace(
        config.train, workers=1, matches_per_worker=4, steps_per_update=200, network=(16, 16), device="cpu"
    )
    return dataclasses.replace(
        config, train=quick, checkpoints=Checkpoints(folder=str(folder), every_steps=400, keep=2), **changes
    )


def test_start_then_resume_carries_the_bot_on(tmp_path):
    config = small(tmp_path)
    first = train(config, STAGE, "bot", resume=False, max_steps=1000)
    assert first["total"] == 1000 and "1,000 steps" in first["reason"]
    run = tmp_path / "bot"
    assert sorted(p.name for p in run.iterdir()) == ["000000000800.pt", "000000001000.pt"]
    before = checkpoints.load(first["saved"])

    second = train(config, load_stage("play"), "bot", resume=True, max_steps=400)  # on into the next lesson
    after = checkpoints.load(second["saved"])
    assert second["total"] == 1400 and after["facts"]["steps"] == 1400 and after["facts"]["stage"] == "play"
    assert after["facts"]["hours"] > before["facts"]["hours"] > 0
    assert not torch.equal(before["actor"][0][0], after["actor"][0][0])


def test_the_saved_bot_drives_as_the_learner_did(tmp_path):
    config = small(tmp_path)
    path = train(config, STAGE, "bot", resume=False, max_steps=200)["saved"]
    learner = Learner(config.train, OBS_SIZE, 90, 4, "cpu")
    learner.restore(checkpoints.load(path))
    obs = np.random.default_rng(0).normal(size=(20, OBS_SIZE)).astype(np.float32)
    with torch.no_grad():
        want = learner.actor(torch.as_tensor(obs)).numpy()
    bot = checkpoints.policy(path)
    assert np.allclose(bot.scores(obs), want, atol=1e-5) and bot.meta["decision_ticks"] == 8


def test_start_never_overwrites_and_resume_never_mixes(tmp_path):
    config = small(tmp_path)
    with pytest.raises(SettingsError, match="no checkpoint to resume"):
        train(config, STAGE, "bot", resume=True, max_steps=200)
    train(config, STAGE, "bot", resume=False, max_steps=200)
    with pytest.raises(SettingsError, match="already has 200 steps"):
        train(config, STAGE, "bot", resume=False, max_steps=200)
    wider = dataclasses.replace(config, train=dataclasses.replace(config.train, network=(32, 32)))
    with pytest.raises(SettingsError, match="trained with network"):
        train(wider, STAGE, "bot", resume=True, max_steps=200)


def test_the_stop_file_and_the_money_limit_save_and_stop(tmp_path):
    asked = threading.Timer(4, (tmp_path / "bot" / checkpoints.STOP_FILE).touch)
    asked.start()
    result = train(small(tmp_path), STAGE, "bot", resume=False)
    assert "asked it to stop" in result["reason"] and result["saved"].exists()
    assert not (tmp_path / "bot" / checkpoints.STOP_FILE).exists()

    dear = small(tmp_path, budget=Budget(price_per_hour=3600.0, max_dollars=2.0))
    result = train(dear, STAGE, "dear", resume=False)
    assert "$2.00 limit" in result["reason"] and checkpoints.load(result["saved"])["facts"]["dollars"] >= 2
    result = train(dear, STAGE, "dear", resume=True)  # the money is already spent, so it plays nothing
    assert result["steps"] == 0


@pytest.mark.skipif(os.name == "nt", reason="sends a POSIX signal")
def test_ctrl_c_saves_and_hands_the_key_back(tmp_path):
    threading.Timer(4, os.kill, (os.getpid(), signal.SIGINT)).start()
    before = signal.getsignal(signal.SIGINT)
    result = train(small(tmp_path), STAGE, "bot", resume=False)
    assert result["steps"] > 0 and result["saved"].exists()
    assert signal.getsignal(signal.SIGINT) is before
