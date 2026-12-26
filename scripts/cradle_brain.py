"""Cradle as the AI player's brain: same job as llama_server.LlamaServer.decide, done by Cradle's planning round.

Off unless the player turns it on in the console. Cradle runs in its own process and environment (cradle_host.py) and
only ever answers "which move next?". It has no way to send one: AIPlayer checks the answer and hands it to the
Governor, so STOP, takeback and the stuck and loop checks are the ones the built-in AI has.

Models, all on this PC, never a paid service:
  chat        AETHER_MODEL_SERVER if set, else the console's model server on port 11535 if it answers, else the
              console's own llama-server. AETHER_CRADLE_MODEL picks one by name; otherwise the one that is loaded.
  embeddings  an embedding model on the same server, else one in Ollama (AETHER_CRADLE_EMBED_SERVER,
              AETHER_CRADLE_EMBED_MODEL). Without one Cradle still plays; its skills are just not ranked by the goal.
  Grounding DINO  AETHER_CRADLE_DINO = cpu (default, leaves the card to the chat model), cuda or off.
AETHER_CRADLE and AETHER_CRADLE_PYTHON say where the checkout and its Python are, if not third_party/Cradle/ and
.venv-cradle/ beside the console.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
HOST = Path(__file__).resolve().with_name("cradle_host.py")
RUNS = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AetherGameCompanion" / "cradle"
MODEL_SERVER = "http://127.0.0.1:11535/v1"
OLLAMA = "http://127.0.0.1:11434/v1"
START_S = 300  # torch and the first model load
STEP_S = 240
STAGES = {
    "starting": "STARTING (first time can take a few minutes)",
    "gather": "LOOKING",
    "find": "FINDING IT ON SCREEN",
    "reflect": "CHECKING THE LAST MOVE",
    "infer": "DECIDING WHAT IS NEXT",
    "plan": "CHOOSING A MOVE",
}
WORDS = {
    "forward": "walk forward for about half a second",
    "back": "walk back for about half a second",
    "left": "walk left for a moment",
    "right": "walk right for a moment",
    "forward_long": "walk forward for about a second and a half, when the way is clear",
    "left_long": "walk left for a second, when the way is clear",
    "right_long": "walk right for a second, when the way is clear",
    "confirm": "press the confirm button",
    "cancel": "press the cancel button",
    "menu_up": "move up in a menu",
    "menu_down": "move down in a menu",
    "wait": "do nothing for half a second",
    "crouch": "switch between standing and crouching",
    "crawl": "crawl forward for two seconds; only works while crouched",
}


def places():
    """(checkout, its Python). Raises FileNotFoundError naming what is missing."""
    checkout = Path(os.environ.get("AETHER_CRADLE") or ROOT / "third_party" / "Cradle")
    inside = ("Scripts", "python.exe") if sys.platform == "win32" else ("bin", "python")
    named = os.environ.get("AETHER_CRADLE_PYTHON")
    spots = [Path(named)] if named else [base.joinpath(".venv-cradle", *inside) for base in (ROOT, checkout)]
    if not (checkout / "cradle" / "gameio" / "io_env.py").is_file():
        raise FileNotFoundError(f"Cradle not found: {checkout}")
    python = next((spot for spot in spots if spot.is_file()), None)
    if not python:
        raise FileNotFoundError(f"Cradle's Python not found: {spots[0]}")
    return checkout, python


def local(url):
    """The address, if it is on this PC."""
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1") or not parts.port:
        raise ValueError(f"model servers must be on this PC, like {MODEL_SERVER}; not {url}")
    return url.rstrip("/")


def listed(url, key="", timeout=3):
    """The models a server lists, the loaded ones first. ConnectionRefusedError when nothing listens there; any other
    trouble is an OSError that says what."""
    request = urllib.request.Request(f"{url}/models", headers={"Authorization": f"Bearer {key}"} if key else {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as reply:
            answer = json.load(reply)
    except urllib.error.HTTPError as err:
        raise OSError(f"the model server at {url} answered {err.code}") from err
    except (OSError, http.client.HTTPException, ValueError) as err:
        if isinstance(getattr(err, "reason", err), ConnectionRefusedError):
            raise ConnectionRefusedError(f"no model server at {url}") from err
        raise OSError(f"{url} did not answer like a model server: {err!r}"[:200]) from err
    entries = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(entries, list) or not all(isinstance(entry, dict) and entry.get("id") for entry in entries):
        raise OSError(f"{url} did not answer with a list of models")

    def idle(entry):
        status = entry.get("status")
        return isinstance(status, dict) and status.get("value") != "loaded"  # llama.cpp's router says; others don't

    return [entry["id"] for entry in sorted(entries, key=idle)]


def embeds(name):
    return "embed" in name.lower()


def pick(url, key, wanted, kind):
    """A model of that kind on a server, or None."""
    names = listed(url, key)
    if wanted:
        return next((name for name in names if name in (wanted, f"{wanted}:latest")), None)
    return next((name for name in names if embeds(name) == (kind == "embedding")), None)


def own_url(built_in):
    return f"http://127.0.0.1:{built_in.port}/v1"


def find_models(built_in=None):
    """(chat, embeddings or None), each {"url", "key", "model"}. built_in: the console's LlamaServer, started if used."""
    named, key = os.environ.get("AETHER_MODEL_SERVER"), os.environ.get("AETHER_MODEL_KEY", "")
    wanted = os.environ.get("AETHER_CRADLE_MODEL", "")
    url = local(named or MODEL_SERVER)
    try:
        model = pick(url, key, wanted, "chat")
    except ConnectionRefusedError as err:  # only then: a second server beside a running one would not fit the card
        if named or not built_in:
            raise OSError(f"{err}. Start it, or set AETHER_MODEL_SERVER") from err
        built_in.start()
        url, key = own_url(built_in), built_in.key
        model = pick(url, key, wanted, "chat")
    if not model:
        raise OSError(f"the model server at {url} lists no {wanted or 'chat model'}")
    chat = {"url": url, "key": key, "model": model}
    wanted = os.environ.get("AETHER_CRADLE_EMBED_MODEL", "")
    own = os.environ.get("AETHER_CRADLE_EMBED_SERVER")
    for place, secret in ((local(own), ""),) if own else ((url, key), (OLLAMA, "")):
        try:
            model = pick(place, secret, wanted, "embedding")
        except OSError:
            continue
        if model:
            return chat, {"url": place, "key": secret, "model": model}
    return chat, None


def _jpeg(image):
    data = io.BytesIO()
    image.convert("RGB").resize((672, 504)).save(data, "JPEG", quality=80)
    return base64.b64encode(data.getvalue()).decode()


class CradleBrain:
    def __init__(self, facts, built_in=None, log=None):
        """facts() -> goal, route, notes, player, effect, radar_note: what AIPlayer knows beside the picture."""
        self.facts, self.built_in = facts, built_in
        self.log = log or (lambda *_args, **_fields: None)
        self.process = self.output = None
        self.chat = self.own = None  # the chat server in use, and the address of the console's own
        self.stage = ""  # what Cradle is doing, for the console to show
        self.dino = ""
        self.changed = threading.Condition()
        self.answers = {}
        self.sent = self.dropped = 0  # step ids: anything at or below `dropped` belongs to a finished grant
        self.grants = 0  # how many have ended
        self.fresh, self.stopped = True, False

    # -- the child process ---------------------------------------------------

    def start(self):
        with self.changed:
            if self.stopped:
                raise OSError("Cradle was turned off")
            running = self.process and self.process.poll() is None
        if running:
            if not self.built_in or self.chat["url"] != self.own:
                return
            self.built_in.start()  # brings it back if it died, on another port
            if own_url(self.built_in) == self.own:
                return
            self._kill()
        self.stage = "starting"
        checkout, python = places()
        chat, embed = find_models(self.built_in)
        self.chat, self.own = chat, own_url(self.built_in) if self.built_in else None
        run = RUNS / time.strftime("%Y%m%d-%H%M%S")
        run.mkdir(parents=True, exist_ok=True)
        # Nothing that opens an account goes along, and Hugging Face files come from the disk only.
        env = {
            name: value
            for name, value in os.environ.items()
            if not any(word in name.upper() for word in ("KEY", "TOKEN", "SECRET", "PASSWORD"))
        }
        env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", MPLBACKEND="Agg", HF_HUB_OFFLINE="1")
        env.update(TRANSFORMERS_OFFLINE="1")
        dino = os.environ.get("AETHER_CRADLE_DINO", "cpu").lower()
        if dino not in ("cpu", "cuda", "off"):
            raise ValueError("AETHER_CRADLE_DINO is cpu, cuda or off")
        with (run / "host.log").open("wb") as log, self.changed:
            if self.stopped:
                raise OSError("Cradle was turned off")
            self.answers.clear()
            self.process = subprocess.Popen(
                [str(python), str(HOST), str(checkout), str(run)],
                env=env, cwd=run, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True,
                encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )  # fmt: skip
        threading.Thread(target=self._listen, args=(self.process,), daemon=True).start()
        self._say(type="hello", chat=chat, embed=embed, moves=WORDS, dino=dino)
        ready = self._wait("ready", START_S)
        if ready["type"] != "ready" or not ready.get("blocked"):
            self._kill()
            raise OSError(ready.get("error") or "Cradle did not confirm that its keyboard and mouse are blocked")
        self.dino = ready["dino"]
        self.fresh = True
        self.log(
            "cradle_ready", model=chat["model"], server=chat["url"], embedding=embed and embed["model"],
            embedding_size=ready["embedding"], dino=self.dino, blocked=ready["blocked"], run=str(run),
        )  # fmt: skip

    def _listen(self, process):
        for line in process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            with self.changed:
                if process is not self.process:
                    return
                if message["type"] == "stage":
                    if message["id"] > self.dropped:
                        self.stage = message["name"]
                else:
                    self.answers["ready" if message["type"] in ("ready", "failed") else message["id"]] = message
                self.changed.notify_all()
        with self.changed:
            self.changed.notify_all()

    def _say(self, **message):
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except (AttributeError, ValueError) as err:  # closed by stop()
            raise OSError("Cradle is not running") from err

    def _wait(self, name, seconds):
        deadline = time.monotonic() + seconds
        with self.changed:
            while name not in self.answers:
                if self.stopped or (name != "ready" and name <= self.dropped):
                    raise OSError("dropped: the AI no longer has control")
                left = deadline - time.monotonic()
                if self.process is None or self.process.poll() is not None:
                    raise OSError(f"Cradle stopped; see host.log in the newest folder of {RUNS}")
                if left <= 0:
                    break
                self.changed.wait(min(left, 1.0))
            else:
                return self.answers.pop(name)
        self._kill()
        raise OSError(f"Cradle did not answer within {seconds} seconds")

    def _kill(self):
        with self.changed:
            process, self.process = self.process, None
        if process and process.poll() is None:
            process.kill()
            process.wait(timeout=10)

    # -- what AIPlayer calls -------------------------------------------------

    def decide(self, pictures, prompt, moves):
        """AIPlayer's question, on its worker thread. prompt is for the built-in model; Cradle writes its own."""
        try:
            return self._decide(pictures, moves)
        except (OSError, ValueError):
            raise
        except (
            Exception
        ) as err:  # AIPlayer hands the game back on an OSError; anything else it would ask again for ever
            raise OSError(f"Cradle failed: {err!r}"[:200]) from err

    def _decide(self, pictures, moves):
        grants = self.grants
        self.start()
        facts = self.facts()
        with self.changed:
            if self.stopped or self.grants != grants:  # taken back while Cradle was starting
                raise OSError("dropped: the AI no longer has control")
            self.sent += 1
            number, fresh, self.fresh = self.sent, self.fresh, False
        radar = facts.pop("radar_note")
        now, scope = (pictures[-2], pictures[-1]) if radar else (pictures[-1], None)
        self._say(
            type="step", id=number, fresh=fresh, picture=_jpeg(now), radar=scope and _jpeg(scope), radar_note=radar,
            moves=[move for move in moves if move in WORDS], **facts,
        )  # fmt: skip
        reply = self._wait(number, STEP_S)
        self.stage = ""
        if reply["type"] == "error":  # the grant ends here; the next one starts Cradle and finds its models again
            self._kill()
        if reply["type"] != "move":
            raise OSError(reply.get("error") or "dropped: the AI no longer has control")
        if reply["dino"] != self.dino:
            self.dino = reply["dino"]
            self.log("cradle_dino", state=self.dino)
        self.log("cradle_step", move=reply["move"], ms=reply["ms"])
        if reply["move"] not in moves:
            raise ValueError(f"Cradle answered with a move that was not on offer: {str(reply['move'])[:40]}")
        return reply

    def cancel(self):
        """The grant ended: drop the step being worked on, and start the next grant from the screen as it is then."""
        with self.changed:
            self.dropped, self.fresh, self.stage = self.sent, True, ""
            self.grants += 1
            self.changed.notify_all()
            running = self.process and self.process.poll() is None
        if running:
            try:
                self._say(type="cancel", id=self.dropped)
            except OSError:
                pass

    def stop(self):
        self.stopped = True
        self._kill()
        with self.changed:
            self.changed.notify_all()
