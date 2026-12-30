"""Which trained version is the current one. A version is only better if it is better at NORMAL speed."""

from . import rewards
from .learner import Learner
from .practice import judge


def promote(registry, name, learner, ground, held_out, meta=None, mode="sneaking"):
    """Save `learner`, play the held-out stages at speed 1, and make it current only if it clears more of them than the
    version now in use. `registry` is learning.Registry, the live tools' own. Returns (version, promoted)."""
    points = rewards.load(mode)
    ground.set_speed(1.0)

    def clears(doc):
        if doc is None:
            return 0.0
        player = Learner.from_json(doc)
        return judge(ground, held_out, lambda rows, obs: player.choose(rows), points)["clear_rate"]

    version = registry.save(name, learner.to_json(), {"judged_at_speed": 1.0, "ground": ground.name, **(meta or {})})
    return version, registry.promote(name, version, clears)
