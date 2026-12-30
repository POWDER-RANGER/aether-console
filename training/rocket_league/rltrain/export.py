"""Turns a checkpoint into a bot folder that RLBot v5 can run offline."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from .env import make_obs
from .policy import Policy

BOT = """[settings]
name = {name}
agent_id = "powder-ranger/aether-trained-bot"
run_command = {command}
run_command_linux = {command}

[details]
description = "Trained in simulation on your own rewards. Offline matches only."
"""

MATCH = """# An offline 1v1: you against your bot, started by RLBot v5.
[rlbot]
launcher = "epic"
auto_start_agents = true

[match]
game_mode = "Soccar"
game_map_upk = "Stadium_P"

[[cars]]
type = "human"
team = 0

[[cars]]
config_file = "bot.toml"
team = 1
"""


def obs_settings() -> dict:
    obs = make_obs()
    return {
        "zero_padding": obs.zero_padding,
        "pos_coef": [float(v) for v in obs.POS_COEF],
        "ang_coef": obs.ANG_COEF,
        "lin_vel_coef": obs.LIN_VEL_COEF,
        "ang_vel_coef": obs.ANG_VEL_COEF,
        "pad_timer_coef": obs.PAD_TIMER_COEF,
        "boost_coef": obs.BOOST_COEF,
    }


def export(policy: Policy, folder: Path, python: str = sys.executable) -> Path:
    if folder.exists() and any(folder.iterdir()):
        raise FileExistsError(f"{folder} already has files in it. Name another folder.")
    folder.mkdir(parents=True, exist_ok=True)
    here = Path(__file__).resolve().parent
    policy.meta = {**policy.meta, "obs": obs_settings()}
    policy.save(folder / "policy.npz")
    shutil.copy(here / "bot" / "bot.py", folder / "bot.py")
    for shared in ("policy.py", "obs.py"):
        shutil.copy(here / shared, folder / shared)
    # JSON strings are valid TOML strings, which keeps Windows backslashes intact.
    command = json.dumps(f'"{python}" bot.py')
    name = json.dumps(policy.meta.get("name", "Trained bot"))
    (folder / "bot.toml").write_text(BOT.format(name=name, command=command), encoding="utf-8")
    (folder / "match.toml").write_text(MATCH, encoding="utf-8")
    return folder
