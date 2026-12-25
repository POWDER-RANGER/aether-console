"""Supervisor backend that plans through a local llama-server.

The console already runs a llama.cpp server for its built-in brain
(scripts/llama_server.py): an OpenAI-format endpoint on 127.0.0.1 serving a
vision model. This backend speaks that same endpoint for the deliberative
layer, so PR-REX needs no second server and no second model: one local
model, asked two different questions. The reflex question ("which move,
right now?") stays with the built-in brain; this one asks the planner's
question ("what is the goal made of, and which moves work toward each
part?") and parses the answer into Subgoals, each optionally carrying a
short plan of console move names.

Localhost only, like every backend in this package. A reply that cannot
be parsed is reported as zero confidence with no subgoals - the same
honesty rule the Ollama backend follows - so a confused model degrades
the companion to its reflexes instead of inventing a plan.
"""
from __future__ import annotations

import base64
import io
import json
import time
import urllib.error
import urllib.request

import numpy as np
from PIL import Image

from .base import Subgoal, SupervisorOutput, register_supervisor

SYSTEM = (
    "You supervise a game companion that plays alongside its player. You are shown the current "
    "screen and told the player's goal. Break the goal into a short queue of subgoals - the next "
    "few concrete things to achieve, in order. For each subgoal you may also give a plan: a short "
    "sequence of move names, chosen only from the moves listed, that works toward it. Keep plans "
    "short (at most six moves); leave the plan empty when you are not sure of the moves. A "
    "success_check is an expression over these facts only: screen_changed (true/false), "
    "last_move, phase. Example: \"screen_changed == True\". Reply with one JSON object only, no "
    "prose around it: {\"phase\": \"...\", \"objective\": \"...\", \"subgoals\": [{\"text\": "
    "\"...\", \"success_check\": \"...\" or null, \"timeout_s\": 30, \"moves\": [\"...\"]}], "
    "\"explanation\": \"...\", \"confidence\": 0.0}"
)


class LlamaSupervisor:
    """SupervisorBackend over an OpenAI-format chat endpoint (llama-server)."""

    def __init__(self, url: str, key: str = "", model: str = "", moves: dict | None = None,
                 timeout_s: float = 120.0):
        if not (url.startswith("http://127.0.0.1") or url.startswith("http://localhost")):
            raise ValueError(f"supervisor server must be local, got {url!r}")
        self.url = url.rstrip("/")
        self.key = key
        self.model = model
        self.moves = dict(moves or {})  # move name -> what it does, for the prompt and for filtering
        self.timeout_s = timeout_s
        self.name = f"llama_supervisor:{model or 'default'}"

    # -- transport ------------------------------------------------------
    def _post(self, payload: dict) -> dict:
        req = urllib.request.Request(
            self.url + "/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {self.key}"} if self.key else {})},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise OSError(f"supervisor server at {self.url} did not answer: {exc}") from exc

    def check(self) -> None:
        """Raise OSError unless the server answers and names a model to use."""
        req = urllib.request.Request(
            self.url + "/models",
            headers={"Authorization": f"Bearer {self.key}"} if self.key else {},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise OSError(f"supervisor server at {self.url} did not answer: {exc}") from exc
        ids = [row.get("id", "") for row in data.get("data", [])]
        if self.model and ids and self.model not in ids:
            raise OSError(f"supervisor model {self.model!r} is not served here (served: {', '.join(ids)})")
        if not self.model and ids:
            self.model = ids[0]

    # -- SupervisorBackend ----------------------------------------------
    def assess(self, rois: dict, world_text: str, player_goal: str, history: list) -> SupervisorOutput:
        content: list[dict] = []
        for name in ("full", "before", "radar"):
            if name in rois:
                content.append({"type": "image_url",
                                "image_url": {"url": "data:image/jpeg;base64," + self._jpeg(rois[name])}})
        move_lines = "\n".join(f"- {name}: {what}" for name, what in self.moves.items())
        prompt = (
            f"Player goal: {player_goal or '(none given)'}\n\n"
            f"World:\n{world_text or '(nothing recorded yet)'}\n\n"
            f"Recent history:\n" + ("\n".join(history[-8:]) if history else "(none)") +
            (f"\n\nMoves you may plan with:\n{move_lines}" if move_lines else "")
        )
        # One user message, text first then pictures: the shape the console's
        # own server plumbing already sends, so both brains speak alike.
        content.insert(0, {"type": "text", "text": SYSTEM + "\n\n" + prompt})
        payload = {
            "messages": [{"role": "user", "content": content}],
            "temperature": 0,
            "max_tokens": 700,
        }
        if self.model:
            payload["model"] = self.model
        started = time.monotonic()
        raw = self._post(payload)
        latency_ms = (time.monotonic() - started) * 1000.0
        try:
            text = raw["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise OSError(f"supervisor server sent an unreadable reply: {exc}") from exc
        return self._parse(text, latency_ms)

    # -- parsing ----------------------------------------------------------
    def _parse(self, text: str, latency_ms: float) -> SupervisorOutput:
        data = _json_object(text)
        if data is None:
            return SupervisorOutput(phase="unknown", objective="", subgoals=[],
                                    explanation="supervisor reply was not JSON; no plan taken from it",
                                    confidence=0.0, latency_ms=latency_ms, backend=self.name,
                                    raw=(text or "")[:500])
        subgoals = []
        for row in data.get("subgoals") or []:
            if not isinstance(row, dict) or not str(row.get("text") or "").strip():
                continue
            moves = tuple(m for m in (row.get("moves") or [])
                          if isinstance(m, str) and (not self.moves or m in self.moves))
            try:
                timeout = float(row.get("timeout_s") or 30.0)
            except (TypeError, ValueError):
                timeout = 30.0
            check = row.get("success_check")
            subgoals.append(Subgoal(text=str(row["text"]).strip(),
                                    success_check=str(check) if check else None,
                                    timeout_s=max(5.0, min(timeout, 300.0)),
                                    moves=moves))
        try:
            confidence = float(data.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        return SupervisorOutput(phase=str(data.get("phase") or "unknown"),
                                objective=str(data.get("objective") or ""),
                                subgoals=subgoals,
                                explanation=str(data.get("explanation") or "")[:300],
                                confidence=max(0.0, min(confidence, 1.0)),
                                latency_ms=latency_ms, backend=self.name,
                                raw=(text or "")[:500])

    @staticmethod
    def _jpeg(image) -> str:
        if isinstance(image, np.ndarray):
            image = Image.fromarray(image)
        if image.mode != "RGB":
            image = image.convert("RGB")
        if image.size != (672, 504):
            image = image.resize((672, 504))
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=80)
        return base64.b64encode(buf.getvalue()).decode()


def _json_object(text: str) -> dict | None:
    """The object inside a model reply: bare, fenced, or surrounded by prose."""
    text = (text or "").strip()
    if "```" in text:
        for part in text.split("```"):
            part = part.strip()
            if part.startswith("json"):
                part = part[4:].strip()
            if part.startswith("{"):
                text = part
                break
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


register_supervisor("llama", lambda **kw: LlamaSupervisor(**kw))
