"""Bounded contextual bandit for choosing pulse length, not unapproved routes."""

import json
import math
import os
from pathlib import Path


class PulseLearner:
    def __init__(self, path):
        self.path = Path(path)
        self.arms = {}
        self.dirty = False
        try:
            raw = json.loads(self.path.read_text(encoding="utf8"))
            if raw.get("schema") == 1:
                self.arms = {
                    k: [float(v[0]), int(v[1])]
                    for k, v in raw["arms"].items()
                    if math.isfinite(float(v[0])) and int(v[1]) > 0
                }
        except (OSError, ValueError, TypeError, KeyError):
            pass

    def choose(self, context, ceiling, remaining):
        factors = {"short": 0.62, "medium": 0.82, "full": 1.0}
        arms = {k: min(remaining, max(0.08, v * ceiling)) for k, v in factors.items()}
        if max(arms.values()) - min(arms.values()) < 0.03:
            return min(remaining, ceiling), None
        n = sum(self.arms.get(context + "|" + k, [0, 0])[1] for k in arms)

        def value(k):
            total, count = self.arms.get(context + "|" + k, [0, 0])
            if count == 0:
                return 0.6 + (0.012 if k == "medium" else 0)
            return total / count + min(0.35, 0.32 * math.sqrt(math.log(n + 1) / count))

        pick = max(arms, key=value)
        return arms[pick], context + "|" + pick

    def learn(self, arm, reward):
        if not arm:
            return
        old, n = self.arms.get(arm, [0, 0])
        self.arms[arm] = [round(old + max(-2, min(1, reward)), 5), n + 1]
        self.dirty = True

    def save(self):
        if not self.dirty:
            return
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"schema": 1, "arms": self.arms}, indent=2), encoding="utf8")
        os.replace(temp, self.path)
        self.dirty = False
