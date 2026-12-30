"""The learning step: PPO, the method RLGym bots are usually trained with. One file, plain PyTorch.

Two networks. The actor scores the 90 driving choices. The critic guesses how much reward is still to come, so the
actor can tell a choice that went better than expected from one that went worse.
"""

from __future__ import annotations

import math

import numpy as np
import torch
from torch import nn

GAE_LAMBDA = 0.95  # how much a choice is judged by what really followed, rather than by the critic's guess
CLIP = 0.2  # how far one learning step may move the odds of a choice
MAX_GRADIENT = 0.5


def network(inputs: int, hidden: tuple[int, ...], outputs: int) -> nn.Sequential:
    widths, layers = [inputs, *hidden], []
    for a, b in zip(widths, widths[1:]):
        layers += [nn.Linear(a, b), nn.ReLU()]
    return nn.Sequential(*layers, nn.Linear(widths[-1], outputs))


def advantages(reward, value, after, over, gamma: float, lam: float = GAE_LAMBDA) -> np.ndarray:
    """How much better each choice went than expected. Rows are decisions, columns are cars.

    ``after`` is the critic's guess for the moment after each decision: 0 when the match ended there, and the
    guess for the last thing seen when it only ran out of time. ``over`` stops one match leaking into the next.
    """
    result, running = np.zeros_like(reward), np.zeros_like(reward[0])
    for t in reversed(range(len(reward))):
        surprise = reward[t] + gamma * after[t] - value[t]
        running = surprise + gamma * lam * running * ~over[t]
        result[t] = running
    return result


class RewardScale:
    """Divides rewards by the usual size of their running total, so weights in rewards.toml can be any size."""

    def __init__(self, rows: int, gamma: float):
        self.gamma, self.total = gamma, np.zeros(rows)
        self.count, self.mean, self.square = 0.0, 0.0, 0.0

    def __call__(self, reward: np.ndarray, over: np.ndarray) -> np.ndarray:
        for r, o in zip(reward, over):
            self.total = self.total * self.gamma + r
            batch, seen = self.total, self.count + len(self.total)
            shift = batch.mean() - self.mean
            self.square += batch.var() * len(batch) + shift**2 * self.count * len(batch) / seen
            self.mean += shift * len(batch) / seen
            self.count = seen
            self.total = self.total * ~o
        return (reward / max(math.sqrt(self.square / self.count), 1e-4)).astype(np.float32)


class Learner:
    def __init__(self, train, obs_size: int, actions: int, rows: int, device: str):
        torch.manual_seed(train.seed)
        self.settings, self.device = train, torch.device(device)
        self.actor = network(obs_size, train.network, actions).to(self.device)
        self.critic = network(obs_size, train.network, 1).to(self.device)
        with torch.no_grad():  # start with even odds and a guess of nothing
            self.actor[-1].weight *= 0.01
            self.critic[-1].weight *= 0.01
        self.parameters = [*self.actor.parameters(), *self.critic.parameters()]
        self.optimizer = torch.optim.Adam(self.parameters, lr=train.learning_rate, eps=1e-5)
        self.scale = RewardScale(rows, train.gamma)

    def _put(self, array) -> torch.Tensor:
        return torch.as_tensor(array).to(self.device)

    @torch.no_grad()
    def choose(self, obs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """One choice per car, drawn by its odds, and the log of those odds."""
        odds = torch.log_softmax(self.actor(self._put(obs)), dim=1)
        choice = torch.multinomial(odds.exp(), 1)
        return choice[:, 0].cpu().numpy(), odds.gather(1, choice)[:, 0].cpu().numpy()

    @torch.no_grad()
    def values(self, obs: np.ndarray) -> np.ndarray:
        parts = [
            self.critic(self._put(part))[:, 0].cpu().numpy() for part in np.array_split(obs, len(obs) // 16384 + 1)
        ]
        return np.concatenate(parts)

    def learn(self, obs, choice, odds, reward, over, cut, cut_obs) -> dict[str, float]:
        """``obs`` has one more row of decisions than the rest: what the cars see after the last one."""
        t = self.settings
        steps, rows = reward.shape
        value = self.values(obs.reshape(-1, obs.shape[-1])).reshape(steps + 1, rows)
        after = np.where(over, 0, value[1:])
        if cut.any():
            after[cut] = self.values(cut_obs)
        scaled = self.scale(reward, over)
        better = advantages(scaled, value[:-1], after, over, t.gamma)
        goal = better + value[:-1]

        flat = [self._put(a.reshape(steps * rows, *a.shape[2:])) for a in (obs[:-1], choice, odds, better, goal)]
        kept, moved = [], []
        for _ in range(t.epochs):
            for pick in torch.randperm(steps * rows, device=self.device).chunk(t.minibatches):
                o, c, old, a, g = (x[pick] for x in flat)
                new = torch.log_softmax(self.actor(o), dim=1)
                ratio = (new.gather(1, c[:, None])[:, 0] - old).exp()
                a = (a - a.mean()) / (a.std() + 1e-8)
                gain = torch.min(ratio * a, ratio.clamp(1 - CLIP, 1 + CLIP) * a).mean()
                spread = -(new.exp() * new).sum(1).mean()
                miss = (self.critic(o)[:, 0] - g).pow(2).mean()
                loss = -gain - t.entropy * spread + 0.5 * miss
                self.optimizer.zero_grad(set_to_none=True)
                loss.backward()
                for part in (self.actor, self.critic):
                    nn.utils.clip_grad_norm_(part.parameters(), MAX_GRADIENT)
                self.optimizer.step()
                kept.append(spread.detach())
                moved.append(((ratio - 1).abs() > CLIP).float().mean().detach())
        explained = 1 - np.var(goal - value[:-1]) / max(np.var(goal), 1e-8)
        # Even odds over 90 choices is 100% undecided; always the same choice is 0%.
        undecided = torch.stack(kept).mean().item() / math.log(self.actor[-1].out_features)
        return {"undecided": undecided, "clipped": torch.stack(moved).mean().item(), "foresight": float(explained)}

    def state(self) -> dict:
        def layers(net):
            return [[m.weight.detach().cpu().clone(), m.bias.detach().cpu().clone()] for m in net if hasattr(m, "bias")]

        s = self.scale
        scale = {"count": float(s.count), "mean": float(s.mean), "square": float(s.square)}
        return {
            "actor": layers(self.actor),
            "critic": layers(self.critic),
            "optimizer": self.optimizer.state_dict(),
            "scale": scale,
        }

    def restore(self, state: dict) -> None:
        with torch.no_grad():
            for net, saved in ((self.actor, state["actor"]), (self.critic, state["critic"])):
                for layer, (weight, bias) in zip([m for m in net if hasattr(m, "bias")], saved, strict=True):
                    layer.weight.copy_(weight)
                    layer.bias.copy_(bias)
        self.optimizer.load_state_dict(state["optimizer"])
        for group in self.optimizer.param_groups:
            group["lr"] = self.settings.learning_rate  # the file wins, so it can be changed between runs
        for key, value in state["scale"].items():
            setattr(self.scale, key, value)
