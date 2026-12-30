"""Players that learn nothing. A trained learner has to beat these, not only its own untrained self."""

from .senses import NAMES

NEARER, BLOCKED, NOW, NEXT, BEEN = (
    NAMES.index(n) for n in ("nearer", "blocked", "inside_now", "inside_next", "been_here")
)


def luck(rng):
    """Any move, at random."""
    return lambda rows, obs: int(rng.integers(len(rows)))


def straight(rows, obs):
    """Walk at the goal, round walls, and never look at a guard."""
    return _best(rows, range(1, len(rows)))


def careful(rows, obs):
    """The same, but never step where a cone is or is about to be; wait when every way is watched."""
    safe = [i for i in range(1, len(rows)) if not rows[i][NOW] and not rows[i][NEXT]]
    return _best(rows, safe) if safe else 0


def _best(rows, among):
    return max(among, key=lambda i: (not rows[i][BLOCKED], rows[i][NEARER] - 3 * rows[i][BEEN]))
