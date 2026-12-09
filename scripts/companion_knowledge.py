"""Read-only companion knowledge: answer the Ask box from the selected game's pack.

A knowledge file is JSON with a ``stages`` mapping of id -> {label, objective, verify?, notes?}.
Anything else in the file is ignored. It is reference text only: a stage that carries input
actions is refused, and a file that declares a policy other than ``reference_only`` is refused,
so nothing here can drive the controller. Answers never claim to know the current stage; the
workbench has no verified scene recognition yet.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 128_000
MAX_STAGES = 500
MAX_TEXT = 600
UNCONFIRMED = "  •  Current stage unconfirmed."
FORBIDDEN_KEYS = ("actions", "inputs", "frames", "keys")
# Words the composer already routes (goal, route, controls) never select a stage on their own.
RESERVED = frozenset("control driving goal next objective route stop tip tips".split())
STOPWORDS = frozenset(
    "a an and are at be can do does for from get go how i in is it me my of on or past the then there "
    "this through to what whats where which who why with you".split()
)


@dataclass(frozen=True)
class Topic:
    id: str
    label: str
    objective: str
    verify: str | None = None
    notes: str | None = None


def _clean(value, field, ident, required=True):
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"stage {ident!r}: '{field}' must be non-empty text")
    value = " ".join(value.split())
    return value if len(value) <= MAX_TEXT else value[: MAX_TEXT - 1].rstrip() + "…"


def load_knowledge(path) -> tuple[Topic, ...]:
    raw = Path(path).read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError("knowledge file is too large")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("knowledge file must be an object")
    policy = data.get("policy")
    if policy is not None and (not isinstance(policy, dict) or policy.get("default") != "reference_only"):
        raise ValueError("knowledge must be reference_only")
    stages = data.get("stages")
    if not isinstance(stages, dict) or not stages:
        raise ValueError("knowledge file needs a non-empty 'stages' mapping")
    if len(stages) > MAX_STAGES:
        raise ValueError("too many stages")
    topics = []
    for ident, stage in stages.items():
        if not isinstance(stage, dict):
            raise ValueError(f"stage {ident!r} must be an object")
        if any(k in stage for k in FORBIDDEN_KEYS):
            raise ValueError(f"stage {ident!r} carries input actions; knowledge is reference only")
        topics.append(
            Topic(
                str(ident),
                _clean(stage.get("label"), "label", ident),
                _clean(stage.get("objective"), "objective", ident),
                _clean(stage.get("verify"), "verify", ident, required=False),
                _clean(stage.get("notes"), "notes", ident, required=False),
            )
        )
    return tuple(topics)


def words(text):
    return re.findall(r"[a-z0-9]+", text.casefold().replace("'", ""))


def retrieve(question, topics):
    """The stage the question names, or None. Deterministic; needs a non-stopword label match."""
    asked = set(words(question))
    best, best_key = None, None
    for index, topic in enumerate(topics):
        label = words(topic.label)
        if not label:
            continue
        hits = [w for w in label if w in asked]
        if not any(w not in STOPWORDS and w not in RESERVED for w in hits):
            continue
        key = (len(hits) / len(label), len(hits), -len(label), -index)
        if best_key is None or key > best_key:
            best, best_key = topic, key
    return best


def answer(question, card, topics=()):
    """The composer's reply. Without knowledge, the replies are unchanged from the earlier workbench."""
    q = question.casefold()
    topic = retrieve(question, topics) if topics else None
    if topic:
        text = f"Reference for {topic.label}: {topic.objective}"
        if topic.verify:
            text += f" Check: {topic.verify}"
        return text + UNCONFIRMED
    if any(word in q for word in ("goal", "objective", "route", "tip")):
        hint = card.hint if card else None
        return hint + UNCONFIRMED if hint else "Select a game with companion tips in the library."
    if any(word in q for word in ("control", "stop", "driv")):
        return "You have control. STOP latches neutral. Autonomous play awaits a verified route."
    if topics:
        return "Local companion topics: opening goal, route hint, controller status, and objectives for a named stage."
    return "Local companion topics: opening goal, route hint, and controller status."
