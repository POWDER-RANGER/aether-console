# DRAFT 2026-10-28 (bulk scaffold). 2026-12-13: request options and model check covered by SYNTHETIC tests
# (tests/prrex/test_ollama_supervisor.py); live latency only from the MSI bench. See docs/drafts/BULK-SCAFFOLD-2026-10-28.md
"""Local VLM supervisor via Ollama HTTP API (local-first, no paid API, §6). Model is a setting, e.g. a small
vision model that fits the RTX 4060's 8 GB. Output must be JSON; malformed output -> confidence 0, no subgoals.

Request options (2026-12-13). Without ``num_ctx`` Ollama loads a model at its full native context (128k for
qwen2.5vl), and on the MSI most of the model then ran from system RAM: warm 5.8 s per call, against 1.6 s with
``num_ctx`` 8192 (engineering/STATUS.md, MSI pass 2026-12-09). So the supervisor now sends ``num_ctx`` and
``keep_alive`` by default, and its default model is the one installed and measured there. A model that is not
installed raises ``ModelNotInstalled`` naming the installed models, instead of a bare HTTP 404.
"""

from __future__ import annotations

import base64
import io
import json
import time
import urllib.error
import urllib.request

from PIL import Image

from .base import Subgoal, SupervisorOutput, register_supervisor

PROMPT = """You are the supervisor of a game-playing companion. The player directs; you plan.
World state (observed facts with confidence and age):
{world}
Player goal: {goal}
Recent history: {history}
Images: high-resolution regions of interest from the current frame.
Reply ONLY with JSON: {{"phase": "menu|gameplay|loading|cutscene|paused|unknown", "objective": str|null,
"subgoals": [{{"text": str, "success_check": str|null, "timeout_s": number}}], "explanation": str, "confidence": 0..1}}
Say "unknown" and low confidence when unsure. Never claim to see things not in the images."""


DEFAULT_MODEL = "qwen2.5vl:7b"  # installed on the MSI and measured there; the old default (3b) was not installed
DEFAULT_NUM_CTX = 8192  # MSI bench: warm 1.6 s with it, 5.8 s at the native 128k context
DEFAULT_KEEP_ALIVE = "30m"  # keep the model on the GPU between supervisor periods (Ollama's own default is 5m)


class ModelNotInstalled(RuntimeError):
    """The configured model is not in the local Ollama library."""

    def __init__(self, model: str, installed: list[str] | None):
        self.model, self.installed = model, installed
        if installed is None:
            known = "the installed list could not be read"
        else:
            known = "installed: " + (", ".join(installed) or "none")
        super().__init__(f"Ollama model {model!r} is not installed ({known}); run `ollama pull {model}` or set model")


def _tagged(name: str) -> str:
    """Ollama treats a name without a tag as ':latest'."""
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def _b64(img) -> str:
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


class OllamaSupervisor:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        host: str = "http://127.0.0.1:11434",
        timeout_s: float = 30.0,
        max_images: int = 3,
        num_ctx: int | None = DEFAULT_NUM_CTX,
        keep_alive: str | int | None = DEFAULT_KEEP_ALIVE,
        options: dict | None = None,
    ):
        if not model:
            raise ValueError("model must be a non-empty Ollama model name")
        if num_ctx is not None and int(num_ctx) < 512:
            raise ValueError("num_ctx must be at least 512, or None to use the model's native context")
        self.model, self.host, self.timeout_s, self.max_images = model, host.rstrip("/"), timeout_s, max_images
        self.num_ctx = None if num_ctx is None else int(num_ctx)
        self.keep_alive = keep_alive
        self.options = dict(options or {})
        self.name = f"ollama:{model}"

    def request_options(self) -> dict:
        """Model options sent with every call. ``options`` from settings wins over the defaults."""
        merged: dict = {}
        if self.num_ctx is not None:
            merged["num_ctx"] = self.num_ctx
        merged.update(self.options)
        return merged

    def request_body(self, rois, world_text, player_goal, history) -> dict:
        body: dict = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "messages": [
                {
                    "role": "user",
                    "content": PROMPT.format(
                        world=world_text or "(none)",
                        goal=player_goal or "(none)",
                        history="; ".join(history[-5:]) or "(none)",
                    ),
                    "images": [_b64(v) for v in list(rois.values())[: self.max_images]],
                }
            ],
        }
        opts = self.request_options()
        if opts:
            body["options"] = opts
        if self.keep_alive is not None:
            body["keep_alive"] = self.keep_alive
        return body

    def installed_models(self) -> list[str]:
        """Names in the local Ollama library (``/api/tags``)."""
        with urllib.request.urlopen(self.host + "/api/tags", timeout=min(self.timeout_s, 5.0)) as r:
            data = json.loads(r.read())
        return sorted(
            m.get("name") or m.get("model") for m in data.get("models", []) if m.get("name") or m.get("model")
        )

    def check_model(self) -> None:
        """Raise ``ModelNotInstalled`` before the first call when the model is missing."""
        installed = self.installed_models()
        if _tagged(self.model) not in {_tagged(n) for n in installed}:
            raise ModelNotInstalled(self.model, installed)

    def _installed_or_none(self) -> list[str] | None:
        try:
            return self.installed_models()
        except (OSError, ValueError):
            return None

    def warm(self) -> float:
        """Load the model with the same options as ``assess`` so the first assessment is not a cold start.

        Ollama loads a model on a chat request with no messages; the options must match, or the first real call
        reloads it at a different context size. Returns the seconds the load took.
        """
        t0 = time.monotonic()
        body: dict = {"model": self.model, "messages": [], "stream": False}
        opts = self.request_options()
        if opts:
            body["options"] = opts
        if self.keep_alive is not None:
            body["keep_alive"] = self.keep_alive
        req = urllib.request.Request(
            self.host + "/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=max(self.timeout_s, 120.0)) as r:
                r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise ModelNotInstalled(self.model, self._installed_or_none()) from e
            raise
        return time.monotonic() - t0

    def assess(self, rois, world_text, player_goal, history):
        t0 = time.monotonic()
        body = self.request_body(rois, world_text, player_goal, history)
        req = urllib.request.Request(
            self.host + "/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                raw = json.loads(r.read())["message"]["content"]
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise ModelNotInstalled(self.model, self._installed_or_none()) from e
            raise
        ms = (time.monotonic() - t0) * 1000
        try:
            d = json.loads(raw)
            subs = [
                Subgoal(s["text"], s.get("success_check"), float(s.get("timeout_s", 30))) for s in d.get("subgoals", [])
            ]
            return SupervisorOutput(
                d.get("phase"),
                d.get("objective"),
                subs,
                d.get("explanation", ""),
                float(d.get("confidence", 0)),
                ms,
                self.name,
                raw,
            )
        except Exception as e:
            return SupervisorOutput(None, None, [], f"unparseable output: {e!r}", 0.0, ms, self.name, raw)


register_supervisor("ollama", lambda **o: OllamaSupervisor(**o))
