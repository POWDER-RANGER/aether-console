"""Read-only companion knowledge: answer the Ask box from the selected game's pack.

A knowledge file is JSON with a ``stages`` mapping of id -> {label, objective, verify?, notes?}.
Anything else in the file is ignored. It is reference text only: a stage that carries input
actions is refused, and a file that declares a policy other than ``reference_only`` is refused,
so nothing here can drive the controller. Answers never claim to know the current stage; the
workbench has no verified scene recognition yet.

Area references (2026-12-13, BACKLOG Dock item 9): a profile may also name ``references``, files with schema
``aether.<area>.reference.v1`` such as ``mgs1/dock-reference.json``. Their guards, hazards, items, entry and exit
cues, control cards and source conflicts become ``Fact`` answers, each carrying its evidence label (VERIFIED_MSI,
DOCUMENTED, HEARD, ...) and source, so the player can tell a tested fact from something said in a video.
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


REFERENCE_SCHEMA = re.compile(r"aether\.[a-z0-9_]+\.reference\.v1")
MAX_FACTS = 200
NOT_SEEN = "  •  Reference only; I can't see where you are yet."
# Short names for the reference files' source ids; a file may add its own under "source_names".
SOURCE_NAMES = {
    "msi": "MSI runs",
    "manual": "Windows manual",
    "tutorial": "PC speedrun tutorial",
    "autosplitter": "PC autosplitter",
}
# Question words folded onto the words the reference files use.
SYNONYMS = {
    "elevator": "lift",
    "elevators": "lift",
    "lifts": "lift",
    "puddle": "puddles",
    "soldier": "guard",
    "soldiers": "guard",
    "enemy": "guard",
    "enemies": "guard",
    "guards": "guard",
    "sneezing": "sneezes",
    "sneeze": "sneezes",
    "rations": "ration",
    "leave": "leaves",
    "leaving": "leaves",
    "items": "item",
    "codec": "skip",
    "cutscene": "skip",
    "prone": "crawl",
    "crawling": "crawl",
    "crouching": "crouch",
    "knocking": "knock",
}
KIND_KEYS = {
    "guard": {"guard", "patrol"},
    "hazard": {"hazard", "danger"},
    "item": {"item", "ration", "pickup"},
    "entry": {"start", "spawn", "entry", "beginning"},
    "exit": {"exit", "end", "finish", "heliport"},
    "control": {"button", "bind", "binding", "press"},
    "conflict": set(),
}
# Words that appear in claims and in ordinary questions alike; they never pick a fact on their own.
LOOSE = frozenset(
    "about after all also any as by come comes down get goes happen happens he here his if into just left like "
    "may more not now off one out over right s say says so tell than that their them they up very when will".split()
)
MAX_FACT_TEXT = 900


@dataclass(frozen=True)
class Fact:
    area: str
    kind: str
    ident: str
    text: str
    keys: frozenset
    detail: frozenset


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


def _asked(text):
    return {SYNONYMS.get(w, w) for w in words(text)}


def _plain(value, field, where):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: '{field}' must be non-empty text")
    return " ".join(value.split())


def _evidence(item, names, where):
    label = _plain(item.get("label"), "label", where)
    source = item.get("source")
    source = names.get(source, source) if isinstance(source, str) and source.strip() else None
    bits = [label]
    if source:
        bits.append(" ".join(source.split()))
    if isinstance(item.get("locator"), str) and item["locator"].strip():
        bits.append(item["locator"].strip())
    return "(" + "; ".join(bits) + ")"


def _keyset(*texts):
    out = set()
    for t in texts:
        out |= {SYNONYMS.get(w, w) for w in words(t or "")}
    return frozenset(out - STOPWORDS - RESERVED)


def _sentence(text):
    text = " ".join(text.split()).rstrip(".")
    return text[:1].upper() + text[1:] + "."


def _fact(area, kind, ident, text, keys, detail):
    text = text if len(text) <= MAX_FACT_TEXT else text[: MAX_FACT_TEXT - 1].rstrip() + "…"
    keys = keys | KIND_KEYS[kind]
    detail = detail - keys - LOOSE - set(words(area))  # the area's own name is in nearly every claim
    return Fact(area, kind, ident, text, frozenset(keys), frozenset(detail))


def load_reference(path) -> tuple[Fact, ...]:
    """Facts from one area reference file. Raises ValueError on anything that is not plain reference text."""
    try:
        return _load_reference(path)
    except (AttributeError, TypeError, KeyError) as err:  # a list or number where an object or text belongs
        raise ValueError(f"reference file is malformed: {err}") from err


def _load_reference(path) -> tuple[Fact, ...]:
    raw = Path(path).read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError("reference file is too large")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or not REFERENCE_SCHEMA.fullmatch(str(data.get("schema", ""))):
        raise ValueError("reference file needs a schema like 'aether.<area>.reference.v1'")
    policy = data.get("policy")
    if not isinstance(policy, dict) or policy.get("default") != "reference_only":
        raise ValueError("reference must be reference_only")
    area = _plain(data.get("stage"), "stage", "reference").replace("_", " ").replace("-", " ")
    Area = area[:1].upper() + area[1:]
    names = dict(SOURCE_NAMES)
    if isinstance(data.get("source_names"), dict):
        names.update({k: v for k, v in data["source_names"].items() if isinstance(v, str) and v.strip()})
    room = data.get("room") if isinstance(data.get("room"), dict) else {}
    facts = []

    for c in data.get("conflicts") or []:
        ident = _plain(c.get("id"), "id", "conflict")
        claims = [f"{_plain(x.get('text'), 'text', ident)} {_evidence(x, names, ident)}" for x in c.get("claims", [])]
        if not claims:
            raise ValueError(f"conflict {ident!r} has no claims")
        text = f"{Area}, sources disagree on {ident.replace('_', ' ')}: " + "; ".join(claims) + "."
        if isinstance(c.get("resolve_by"), str):
            text += f" Settles with: {_sentence(c['resolve_by'])}"
        detail = _keyset(*(x.get("text") for x in c.get("claims", [])))
        facts.append(_fact(area, "conflict", ident, text, set(_keyset(ident)), set(detail)))

    for g in room.get("guards") or []:
        ident = _plain(g.get("id"), "id", "guard")
        claim = _plain(g.get("claim"), "claim", ident)
        text = f"{Area}, {ident.replace('_', ' ')} guard {_evidence(g, names, ident)}: {claim}."
        if isinstance(g.get("open"), str) and g["open"].strip():
            text += f" Not known: {_sentence(g['open'])}"
        facts.append(_fact(area, "guard", ident, text, set(_keyset(ident)), set(_keyset(claim))))

    for h in room.get("hazards") or []:
        ident = _plain(h.get("id"), "id", "hazard")
        claim = _plain(h.get("claim"), "claim", ident)
        text = f"{Area}, {ident.replace('_', ' ')} {_evidence(h, names, ident)}: {claim}."
        facts.append(_fact(area, "hazard", ident, text, set(_keyset(ident)), set(_keyset(claim))))

    items = room.get("items")
    for it in [items] if isinstance(items, dict) else (items or []):
        claim = _plain(it.get("claim"), "claim", "items")
        text = f"{Area} items {_evidence(it, names, 'items')}: {claim}."
        facts.append(_fact(area, "item", "items", text, set(_keyset(claim)), set()))  # item names are keys

    for kind, word in (("entry", "start"), ("exit", "exit")):
        cue = room.get(kind)
        if isinstance(cue, dict) and cue.get("cue"):
            text = f"{Area} {word} {_evidence(cue, names, kind)}: {_plain(cue['cue'], 'cue', kind)}."
            if isinstance(cue.get("note"), str) and cue["note"].strip():
                text += f" {_sentence(cue['note'])}"
            facts.append(_fact(area, kind, kind, text, set(), set(_keyset(cue["cue"]))))

    for card in data.get("command_cards") or []:
        ident = _plain(card.get("id"), "id", "command card")
        action = _plain(card.get("action"), "action", ident)
        binding = card.get("binding")
        binding = "binding not verified" if not binding or binding == "UNVERIFIED" else " ".join(str(binding).split())
        text = f"To {action}: {binding}"
        if isinstance(card.get("input"), str):
            text += f", {card['input']}"
        if isinstance(card.get("gates"), str):
            text += f" (when {card['gates']})"
        text += f". {_evidence(card, names, ident)}"
        if isinstance(card.get("timing"), str) and card["timing"].strip():
            text += f" Timing: {_sentence(card['timing'])}"
        facts.append(_fact(area, "control", ident, text, set(_keyset(ident, action)), set()))

    if len(facts) > MAX_FACTS:
        raise ValueError("too many facts in reference")
    return tuple(facts)


def retrieve_fact(question, facts):
    """The reference fact the question asks about, or None. A named key counts three times a word from the claim;
    a fact needs one key, or two claim words, to be chosen. Ties go to the earlier fact (conflicts come first)."""
    asked = _asked(question) - STOPWORDS - RESERVED - LOOSE
    best, best_key = None, None
    for index, fact in enumerate(facts):
        hits, extra = len(asked & fact.keys), len(asked & fact.detail)
        if not hits and extra < 2:
            continue
        key = (3 * hits + extra, -index)
        if best_key is None or key > best_key:
            best, best_key = fact, key
    return best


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


def answer(question, card, topics=(), facts=()):
    """The composer's reply. Without knowledge or references, the replies are unchanged from the earlier workbench."""
    q = question.casefold()
    fact = retrieve_fact(question, facts) if facts else None
    if fact:
        return fact.text + NOT_SEEN
    topic = retrieve(question, topics) if topics else None
    if topic:
        text = f"Reference for {topic.label}: {topic.objective}"
        if topic.verify:
            text += f" Check: {topic.verify}"
        label = set(words(topic.label))
        areas = sorted({f.area for f in facts if set(words(f.area)) <= label})
        if areas:
            text += f" Ask about its guards, hazards, the lift or a control for the {areas[0]} notes."
        return text + UNCONFIRMED
    if any(word in q for word in ("goal", "objective", "route", "tip")):
        hint = card.hint if card else None
        return hint + UNCONFIRMED if hint else "Select a game with companion tips in the library."
    if any(word in q for word in ("control", "stop", "driv")):
        return "You have control. STOP latches neutral. Autonomous play awaits a verified route."
    if facts:
        areas = ", ".join(sorted({f.area for f in facts}))
        return (
            "Local companion topics: opening goal, route hint, controller status, objectives for a named stage, "
            f"and guards, hazards, controls and open questions for: {areas}."
        )
    if topics:
        return "Local companion topics: opening goal, route hint, controller status, and objectives for a named stage."
    return "Local companion topics: opening goal, route hint, and controller status."
