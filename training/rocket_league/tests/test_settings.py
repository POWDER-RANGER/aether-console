import pytest
from rltrain.settings import SettingsError, load_config, load_stage


def write(tmp_path, text):
    path = tmp_path / "file.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_shipped_files_load():
    assert load_config().train.arena == "generated"
    touch, play = load_stage("touch"), load_stage("play")
    assert touch.rewards["touch_ball"] == 10.0 and not touch.opponent
    assert play.opponent and play.rewards["goal"] > play.rewards["touch_ball"]


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("[train]\nlearning_rat = 1.0", "unknown setting"),
        ("[train]\nworkers = 2.5", "expected int"),
        ("[train]\nworkers = true", "expected int"),
        ("[train]\nnetwork = []", "list of whole numbers"),
        ('[train]\ndevice = "gpu"', "auto, cpu or cuda"),
        ("[train]\ngamma = 1.0", "between 0 and 1"),
        ("[checkpoints]\nkeep = 0", "1 or more"),
        ("[budget]\nmax_dollars = 5.0", "needs price_per_hour"),
        ("[budget]\nmax_hours = -1", "cannot be negative"),
        ("[trian]", "unknown section"),
        ("[train", "file.toml"),
    ],
)
def test_a_mistake_in_the_config_is_named(tmp_path, text, says):
    with pytest.raises(SettingsError, match=says):
        load_config(write(tmp_path, text))


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("[stages.touch.rewards]\ntuch_ball = 1", "unknown"),
        ("[stages.touch.rewards]\ntouch_ball = 0", "every weight is 0"),
        ('[stages.touch.rewards]\ntouch_ball = "lots"', "expected a number"),
        ("[stages.touch]\nkickoff_share = 2.0\n[stages.touch.rewards]\ntouch_ball = 1", "0 to 1"),
        ("[stages.other]", "no stage 'touch'"),
    ],
)
def test_a_mistake_in_the_rewards_is_named(tmp_path, text, says):
    with pytest.raises(SettingsError, match=says):
        load_stage("touch", write(tmp_path, text))
