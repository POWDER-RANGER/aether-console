"""A small learner: one little network scores a move from its row of senses; the best score is played.

Double Q-learning with a replay memory, in plain numpy, so it trains on a processor in minutes and is saved as readable
JSON. The same weights score every move, which is why it needs few attempts and why it can move to another stage.
"""

from __future__ import annotations

import numpy as np

from .senses import NAMES

KIND = "vr_move_scorer_v1"
FLOAT = np.float32


class Learner:
    def __init__(self, seed=0, hidden=32, gamma=0.97, rate=1e-3, memory=60000, batch=64, sync=500):
        self.rng = np.random.default_rng(seed)
        sizes = (len(NAMES), hidden, hidden, 1)
        self.w = [self.rng.normal(0, np.sqrt(2 / a), (a, b)).astype(FLOAT) for a, b in zip(sizes, sizes[1:])]
        self.w[-1] *= 0.1
        self.b = [np.zeros(b, FLOAT) for b in sizes[1:]]
        self.gamma, self.rate, self.batch, self.sync = gamma, rate, batch, sync
        self.memory, self.at = [], 0
        self.capacity = memory
        self.updates = 0
        self.attempts = 0
        self.moments = [np.zeros_like(p) for p in self.w + self.b], [np.zeros_like(p) for p in self.w + self.b]
        self._freeze()

    def _freeze(self):
        self.fw, self.fb = [w.copy() for w in self.w], [b.copy() for b in self.b]

    @staticmethod
    def _run(x, ws, bs):
        for w, b in zip(ws[:-1], bs[:-1]):
            x = np.maximum(x @ w + b, 0)
        return (x @ ws[-1] + bs[-1])[..., 0]

    def scores(self, rows):
        return self._run(rows, self.w, self.b)

    def choose(self, rows, explore=0.0):
        if explore and self.rng.random() < explore:
            return int(self.rng.integers(len(rows)))
        return int(np.argmax(self.scores(rows)))

    def remember(self, row, reward, next_rows, over):
        item = (row, reward, next_rows, over)
        if len(self.memory) < self.capacity:
            self.memory.append(item)
        else:
            self.memory[self.at] = item
            self.at = (self.at + 1) % self.capacity

    def learn(self):
        """One gradient step on a random batch from memory."""
        if len(self.memory) < 500:
            return
        pick = [self.memory[i] for i in self.rng.integers(len(self.memory), size=self.batch)]
        x = np.stack([p[0] for p in pick])
        reward = np.array([p[1] for p in pick], FLOAT)
        after = np.stack([p[2] for p in pick])
        over = np.array([p[3] for p in pick], FLOAT)
        best = self._run(after, self.w, self.b).argmax(1)
        value = self._run(after, self.fw, self.fb)[np.arange(len(pick)), best]
        target = reward + self.gamma * (1 - over) * value
        layers = [x]
        for w, b in zip(self.w[:-1], self.b[:-1]):
            layers.append(np.maximum(layers[-1] @ w + b, 0))
        out = (layers[-1] @ self.w[-1] + self.b[-1])[:, 0]
        push = np.clip(out - target, -1, 1)[:, None] / len(pick)
        gw, gb = [None] * 3, [None] * 3
        for i in (2, 1, 0):
            gw[i], gb[i] = layers[i].T @ push, push.sum(0)
            if i:
                push = (push @ self.w[i].T) * (layers[i] > 0)
        self.updates += 1
        t = self.updates
        for p, g, m, v in zip(self.w + self.b, gw + gb, *self.moments):
            m += 0.1 * (g - m)
            v += 0.001 * (g * g - v)
            p -= self.rate * (m / (1 - 0.9**t)) / (np.sqrt(v / (1 - 0.999**t)) + 1e-8)
        if t % self.sync == 0:
            self._freeze()

    def to_json(self):
        return {
            "kind": KIND, "senses": list(NAMES), "attempts": self.attempts,
            "w": [w.round(5).tolist() for w in self.w], "b": [b.round(5).tolist() for b in self.b],
        }  # fmt: skip

    @classmethod
    def from_json(cls, doc, seed=0):
        if doc.get("kind") != KIND or doc.get("senses") != list(NAMES):
            raise ValueError("this model was trained on other senses")
        self = cls(seed)
        self.w, self.b = [np.array(w, FLOAT) for w in doc["w"]], [np.array(b, FLOAT) for b in doc["b"]]
        self.attempts = int(doc["attempts"])
        self._freeze()
        return self
