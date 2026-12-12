"""The learning loop on top of the scripted baseline: experience, automatic outcomes, retraining, promotion.

1. ExperienceLog: every attempt writes one JSONL row per decision (recognised state, the decision and its reason,
   the controller input sent, what was observed after) into a local cache folder, with the frame saved beside it.
   Nothing here is committed.
2. outcome_of(): labels each attempt from what was recognised and read, with no human labelling: game_over,
   alert, evasion, stall (no progress), or clear, plus the furthest route node reached. step_weights() gives the
   steps just before a failure the most weight.
3. Retraining between sessions: crossing_examples() turns every crossing the policy took into a labelled example
   (safe if no alert or Game Over followed within the crossing); CrossingModel learns from them. Its role is a veto
   only: the locked rules still decide when a crossing is allowed, and the model may only say "not this one".
   Recognisers with a scalar cue are refitted with perception.fit_threshold on labelled frames plus the bot's own.
4. Registry: every trained version is kept with its scores; promote() replaces the current version only when the
   candidate beats it on held-out attempts neither has trained on; rollback() returns to any kept version.
5. update_patrol_routes(): guard positions logged in live runs become the area model's guard routes
   (route_status "logged"), with the previous model kept.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

FAILURES = ("game_over", "alert", "evasion", "stall")


def experience_root() -> Path:
    return Path(os.environ.get("AETHER_EXPERIENCE") or Path.home() / ".cache" / "aether-experience")


# ------------------------------------------------------------------------------------------------- 1. experience


class ExperienceLog:
    """One attempt's log. step() appends a row; the frame (a PIL image) is saved beside it when given."""

    def __init__(self, root: Path | None = None, attempt: str | None = None, *, area: str = "s00a", policy: str = ""):
        self.root = Path(root or experience_root())
        self.attempt = attempt or time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}"
        self.dir = self.root / "attempts" / self.attempt
        (self.dir / "frames").mkdir(parents=True, exist_ok=True)
        self._fh = (self.dir / "steps.jsonl").open("a", encoding="utf-8")
        self.n = 0
        meta = {"attempt": self.attempt, "area": area, "policy": policy, "started": time.time()}
        (self.dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    def step(self, t: float, *, state: Mapping, decision: Mapping, sent: Mapping, observed: Mapping, frame=None) -> int:
        row = {
            "i": self.n,
            "t": round(float(t), 3),
            "state": state,
            "decision": decision,
            "sent": sent,
            "observed": observed,
        }
        if frame is not None:
            name = f"frames/{self.n:06d}.png"
            frame.save(self.dir / name)
            row["frame"] = name
        self._fh.write(json.dumps(row, default=_jsonable) + "\n")
        self._fh.flush()
        self.n += 1
        return self.n - 1

    def close(self, outcome: Mapping | None = None) -> dict:
        self._fh.close()
        out = dict(outcome or outcome_of(read_steps(self.dir)))
        (self.dir / "outcome.json").write_text(json.dumps(out), encoding="utf-8")
        return out


def _jsonable(o):
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    if isinstance(o, float) and not math.isfinite(o):
        return str(o)
    return str(o)


def read_steps(attempt_dir: Path) -> list[dict]:
    p = Path(attempt_dir) / "steps.jsonl"
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def attempts(root: Path | None = None) -> list[Path]:
    return sorted(p for p in (Path(root or experience_root()) / "attempts").glob("*") if (p / "steps.jsonl").exists())


# ------------------------------------------------------------------------------------------------- 2. outcomes


def outcome_of(
    steps: Sequence[Mapping], *, last_node: int | None = None, stall_steps: int = 40, stall_units: float = 300.0
) -> dict:
    """Label an attempt from its own rows. A row's observed may carry: scene ("play", "alert", "evasion",
    "continue", ...), alert (bool, from the game state when read), node (route node index confirmed), position."""
    first_fail: tuple[str, int] | None = None
    best_node = 0
    for k, s in enumerate(steps):
        ob = s.get("observed") or {}
        scene = ob.get("scene")
        kind = None
        if scene == "continue" or ob.get("game_over"):
            kind = "game_over"
        elif scene == "alert" or ob.get("alert"):
            kind = "alert"
        elif scene == "evasion":
            kind = "evasion"
        if kind and first_fail is None:
            first_fail = (kind, k)
        node = ob.get("node")
        if isinstance(node, int):
            best_node = max(best_node, node)
    if first_fail is None and len(steps) >= stall_steps:
        tail = [s.get("observed", {}).get("position") for s in steps[-stall_steps:]]
        pts = [p for p in tail if isinstance(p, (list, tuple)) and len(p) == 2]
        if len(pts) >= 2:
            span = max(math.dist(a, b) for a in pts for b in pts)
            if span < stall_units:
                first_fail = ("stall", len(steps) - stall_steps)
    cleared = last_node is not None and best_node >= last_node and first_fail is None
    return {
        "result": "clear" if cleared else (first_fail[0] if first_fail else "unfinished"),
        "failed_at_step": None if first_fail is None else first_fail[1],
        "node_reached": best_node,
        "steps": len(steps),
    }


def step_weights(
    steps: Sequence[Mapping], outcome: Mapping, *, lead: int = 15, fail_weight: float = 3.0
) -> list[float]:
    """1.0 per step, fail_weight for the `lead` steps up to and including the first failure."""
    w = [1.0] * len(steps)
    k = outcome.get("failed_at_step")
    if k is not None:
        for i in range(max(0, k - lead), min(len(steps), k + 1)):
            w[i] = fail_weight
    return w


# ------------------------------------------------------------------------------------------------- 3. retraining

FEATURES = ("margin_s", "window_s", "crossing_s", "n_guards", "n_fresh")


def crossing_features(log: Mapping) -> list[float]:
    """Features of one crossing decision, from AreaPolicy's decision log."""
    guards = log.get("guards") or {}
    window = float(log.get("window_s") or 0.0)
    margins = []
    for g in guards.values():
        c = g.get("clear_for_s")
        if c is None:
            continue
        c = float(c) if c not in ("inf", math.inf) else 60.0
        margins.append(min(c, 60.0) - window)
    margin = min(margins) if margins else 60.0
    fresh = sum(1 for g in guards.values() if g.get("state") == "fresh")
    return [margin, window, float(log.get("crossing_s") or 0.0), float(len(guards)), float(fresh)]


def crossing_examples(steps: Sequence[Mapping], outcome: Mapping) -> list[tuple[list[float], bool, float]]:
    """(features, safe, weight) for every crossing the policy took in one attempt. A crossing is unsafe when the
    attempt failed (alert, evasion, Game Over) before the next crossing started and within 2x its crossing time."""
    fail_k = outcome.get("failed_at_step")
    fail_kind = outcome.get("result")
    weights = step_weights(steps, outcome)
    crosses = [k for k, s in enumerate(steps) if (s.get("decision") or {}).get("action") == "cross"]
    out = []
    for n, k in enumerate(crosses):
        s = steps[k]
        log = (s.get("decision") or {}).get("log") or {}
        nxt = crosses[n + 1] if n + 1 < len(crosses) else len(steps)
        horizon_t = float(s.get("t", 0.0)) + 2.0 * float(log.get("crossing_s") or 0.0)
        unsafe = False
        if fail_k is not None and fail_kind in ("game_over", "alert", "evasion") and k <= fail_k:
            unsafe = fail_k < nxt and float(steps[fail_k].get("t", 0.0)) <= horizon_t
        out.append((crossing_features(log), not unsafe, weights[k]))
    return out


@dataclass
class CrossingModel:
    """Logistic model of P(crossing stays unseen). Veto only: rules approve, the model may refuse."""

    w: list[float] = field(default_factory=lambda: [0.0] * len(FEATURES))
    b: float = 0.0
    mean: list[float] = field(default_factory=lambda: [0.0] * len(FEATURES))
    scale: list[float] = field(default_factory=lambda: [1.0] * len(FEATURES))
    veto_below: float = 0.5
    trained_on: int = 0

    def p_safe(self, x: Sequence[float]) -> float:
        z = self.b + sum(wi * (xi - m) / s for wi, xi, m, s in zip(self.w, x, self.mean, self.scale, strict=True))
        return 1.0 / (1.0 + math.exp(-max(-40.0, min(40.0, z))))

    def veto(self, log: Mapping) -> bool:
        return self.trained_on > 0 and self.p_safe(crossing_features(log)) < self.veto_below

    @classmethod
    def fit(
        cls,
        examples: Sequence[tuple[Sequence[float], bool, float]],
        *,
        epochs: int = 400,
        lr: float = 0.3,
        l2: float = 1e-3,
    ) -> CrossingModel:
        if not examples:
            return cls()
        X = [list(map(float, x)) for x, _, _ in examples]
        y = [1.0 if s else 0.0 for _, s, _ in examples]
        sw = [float(w) for _, _, w in examples]
        d = len(FEATURES)
        mean = [sum(r[j] for r in X) / len(X) for j in range(d)]
        scale = [max(1e-6, math.sqrt(sum((r[j] - mean[j]) ** 2 for r in X) / len(X))) for j in range(d)]
        Z = [[(r[j] - mean[j]) / scale[j] for j in range(d)] for r in X]
        w, b, total = [0.0] * d, 0.0, sum(sw)
        for _ in range(epochs):
            gw, gb = [0.0] * d, 0.0
            for zi, yi, si in zip(Z, y, sw, strict=True):
                p = 1.0 / (1.0 + math.exp(-max(-40.0, min(40.0, b + sum(a * c for a, c in zip(w, zi, strict=True))))))
                e = (p - yi) * si
                gb += e
                for j in range(d):
                    gw[j] += e * zi[j]
            b -= lr * gb / total
            w = [wj - lr * (gw[j] / total + l2 * wj) for j, wj in enumerate(w)]
        return cls(w, b, mean, scale, 0.5, len(examples))

    def to_json(self) -> dict:
        return {"kind": "crossing_logistic_v1", "features": list(FEATURES), "w": self.w, "b": self.b, "mean": self.mean,
                "scale": self.scale, "veto_below": self.veto_below, "trained_on": self.trained_on}  # fmt: skip

    @classmethod
    def from_json(cls, d: Mapping) -> CrossingModel:
        if d.get("kind") != "crossing_logistic_v1" or list(d.get("features", [])) != list(FEATURES):
            raise ValueError("not a crossing_logistic_v1 model with the current features")
        return cls(
            list(d["w"]), float(d["b"]), list(d["mean"]), list(d["scale"]), float(d["veto_below"]), int(d["trained_on"])
        )


def held_out(attempt_id: str, share: float = 0.2) -> bool:
    """Stable split: an attempt is held out (never trained on) by the hash of its id."""
    h = int(hashlib.sha256(attempt_id.encode()).hexdigest()[:8], 16)
    return (h % 1000) < share * 1000


def evaluate_crossing(model: CrossingModel, examples: Sequence[tuple[Sequence[float], bool, float]]) -> float:
    """Weighted share of crossings judged right: safe ones allowed, unsafe ones vetoed. Unsafe count double."""
    if not examples:
        return 0.0
    num = den = 0.0
    for x, safe, w in examples:
        k = w * (1.0 if safe else 2.0)
        allowed = model.trained_on == 0 or model.p_safe(x) >= model.veto_below
        num += k if allowed == safe else 0.0
        den += k
    return num / den


# ------------------------------------------------------------------------------------------------- 4. registry


class Registry:
    """Versioned models under root/models/<name>/vNNNN/model.json; root/models/<name>/current names the live one;
    every promotion, refusal and rollback is appended to root/models/registry.jsonl."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root or experience_root()) / "models"
        self.root.mkdir(parents=True, exist_ok=True)

    def _log(self, **kw) -> None:
        with (self.root / "registry.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": time.time(), **kw}) + "\n")

    def versions(self, name: str) -> list[str]:
        return sorted(p.name for p in (self.root / name).glob("v*") if (p / "model.json").exists())

    def current(self, name: str) -> str | None:
        p = self.root / name / "current"
        return p.read_text(encoding="utf-8").strip() if p.exists() else None

    def load(self, name: str, version: str | None = None) -> dict | None:
        v = version or self.current(name)
        if v is None:
            return None
        return json.loads((self.root / name / v / "model.json").read_text(encoding="utf-8"))

    def save(self, name: str, model: Mapping, meta: Mapping) -> str:
        vs = self.versions(name)
        v = f"v{(int(vs[-1][1:]) + 1) if vs else 1:04d}"
        d = self.root / name / v
        d.mkdir(parents=True)
        (d / "model.json").write_text(json.dumps(model), encoding="utf-8")
        (d / "meta.json").write_text(json.dumps(dict(meta)), encoding="utf-8")
        return v

    def _set_current(self, name: str, v: str) -> None:
        (self.root / name / "current").write_text(v, encoding="utf-8")

    def promote(self, name: str, candidate: str, evaluate: Callable[[dict | None], float]) -> bool:
        """Make `candidate` current only if it scores strictly higher than the current version on held-out data."""
        cur = self.current(name)
        cand_score = evaluate(self.load(name, candidate))
        cur_score = evaluate(self.load(name, cur)) if cur else evaluate(None)
        ok = cand_score > cur_score
        if ok:
            self._set_current(name, candidate)
        self._log(event="promote" if ok else "refuse", model=name, candidate=candidate, current=cur,
                  candidate_score=round(cand_score, 6), current_score=round(cur_score, 6))  # fmt: skip
        return ok

    def rollback(self, name: str, version: str) -> None:
        if version not in self.versions(name):
            raise ValueError(f"{name} has no version {version}")
        prev = self.current(name)
        self._set_current(name, version)
        self._log(event="rollback", model=name, to=version, previous=prev)


def retrain_crossing(root: Path | None = None) -> dict:
    """Between sessions: train on every non-held-out attempt, compare with the current version on the held-out
    ones, promote only if better. Returns what happened."""
    root = Path(root or experience_root())
    train, test = [], []
    for a in attempts(root):
        steps = read_steps(a)
        oc_path = a / "outcome.json"
        oc = json.loads(oc_path.read_text(encoding="utf-8")) if oc_path.exists() else outcome_of(steps)
        (test if held_out(a.name) else train).extend(crossing_examples(steps, oc))
    reg = Registry(root)
    model = CrossingModel.fit(train)
    v = reg.save("crossing", model.to_json(), {"train": len(train), "held_out": len(test)})

    def ev(d):
        return evaluate_crossing(CrossingModel.from_json(d) if d else CrossingModel(), test)

    promoted = reg.promote("crossing", v, ev) if test else False
    return {
        "version": v,
        "train": len(train),
        "held_out": len(test),
        "promoted": promoted,
        "current": reg.current("crossing"),
    }


# ------------------------------------------------------------------------------------------------- 5. patrol routes


def update_patrol_routes(area_path: Path, guard_samples: Mapping[str, Iterable[tuple[float, float, float]]], *,
                         history: Path | None = None, min_samples: int = 20) -> dict[str, str]:  # fmt: skip
    """Learn each guard's route from logged (t, x, z) samples and write it into the area model as "logged".
    The previous file is copied to history/ first. Guards with too few samples, or whose samples do not move, are
    left as they were. Returns guard id -> what happened."""
    from area_model import AreaModelError, learn_route, validate_model

    area_path = Path(area_path)
    doc = json.loads(area_path.read_text(encoding="utf-8"))
    result: dict[str, str] = {}
    changed = False
    for g in doc.get("guards", []):
        samples = list(guard_samples.get(g["id"], ()))
        if len(samples) < min_samples:
            result[g["id"]] = f"kept: {len(samples)} samples"
            continue
        try:
            r = learn_route(samples)
        except AreaModelError as e:
            result[g["id"]] = f"kept: {e}"
            continue
        g.update(route=[[round(x), round(z)] for x, z in r.points], route_status="logged", loop=r.loop,
                 speed_units_s=round(r.speed, 1), pauses=[round(p, 2) for p in r.pauses],
                 logged={"samples": len(samples), "span_s": round(max(s[0] for s in samples) - min(s[0] for s in samples), 1)})  # fmt: skip
        result[g["id"]] = f"logged: {len(r.points)} turn points, {'loop' if r.loop else 'back and forth'}"
        changed = True
    if changed:
        problems = validate_model(doc)
        if problems:
            raise AreaModelError("; ".join(problems))
        hist = Path(history or area_path.parent / "history")
        hist.mkdir(parents=True, exist_ok=True)
        shutil.copy2(area_path, hist / f"{area_path.stem}.{time.strftime('%Y%m%d-%H%M%S')}.json")
        area_path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


__all__ = [
    "FAILURES",
    "FEATURES",
    "CrossingModel",
    "ExperienceLog",
    "Registry",
    "attempts",
    "crossing_examples",
    "crossing_features",
    "evaluate_crossing",
    "experience_root",
    "held_out",
    "outcome_of",
    "read_steps",
    "retrain_crossing",
    "step_weights",
    "update_patrol_routes",
]
