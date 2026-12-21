"""The AI player behind the touchpad handoff.

It looks at the game, asks a local model for one move, and sends that move to the Governor under a delegation the
player granted. It never touches a controller itself: the Governor decides, and drives the virtual pad. Taking
control back revokes the delegation, so a move the model is still thinking about is thrown away.

The Governor is only called from the caller's thread (poll); the model runs on a worker thread.
"""

from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import threading
import time
import urllib.request

from aether.control.intent import Delegation, GamepadFrame, IntentPacket, Source

# move name -> (controls, how long it is held in seconds)
MOVES = {
    "forward": ({"ly": 1.0}, 0.6),
    "back": ({"ly": -1.0}, 0.6),
    "left": ({"lx": -1.0}, 0.4),
    "right": ({"lx": 1.0}, 0.4),
    "confirm": ({"buttons": frozenset({"SOUTH"})}, 0.15),
    "cancel": ({"buttons": frozenset({"EAST"})}, 0.15),
    "menu_up": ({"buttons": frozenset({"DPAD_UP"})}, 0.15),
    "menu_down": ({"buttons": frozenset({"DPAD_DOWN"})}, 0.15),
    "wait": ({}, 0.0),
}
FRAME_MS = 1000 / 120
PROMPT = (
    "You are playing the game in this picture with a controller. Choose the single next move. "
    f'Answer only JSON like {{"move": "wait"}}. Moves: {", ".join(MOVES)}. '
    "If the screen asks for a button, or shows a menu or title, press confirm. In a playable scene, move. "
    "Choose wait only during cutscenes, loading screens and dialogue."
)


class ModelServer:
    """A model server of the console's own: its own port and model folder, so no machine setting is touched."""

    def __init__(self, port=11435):
        self.port, self.process = port, None
        self.url = f"http://127.0.0.1:{port}/api/generate"

    def decide(self, image):
        self.start()
        return ollama_move(image, url=self.url)

    def start(self, wait=20):
        if not (self.process and self.process.poll() is None):
            exe = os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Ollama", "ollama.exe")
            env = dict(os.environ, OLLAMA_HOST=f"127.0.0.1:{self.port}",
                       OLLAMA_MODELS=os.path.join(os.path.expanduser("~"), ".ollama", "models"))  # fmt: skip
            self.process = subprocess.Popen([exe, "serve"], env=env, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)  # fmt: skip
        deadline = time.monotonic() + wait
        while True:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/version", timeout=2).close()
                return
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.3)

    def stop(self):
        if self.process and self.process.poll() is None:  # /T: the server runs the model in a child of its own
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.process.pid)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)  # fmt: skip
        self.process = None


def ollama_move(image, model="qwen2.5vl:7b", url="http://127.0.0.1:11434/api/generate"):
    """Ask a local Ollama-style server which move to make. Cradle's llama-server replaces this later."""
    picture = io.BytesIO()
    image.convert("RGB").resize((672, 504)).save(picture, "JPEG", quality=80)
    body = {"model": model, "prompt": PROMPT, "format": "json", "stream": False,
            "images": [base64.b64encode(picture.getvalue()).decode()]}  # fmt: skip
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=180) as reply:  # the first answer loads the model
        return json.loads(json.load(reply)["response"]).get("move", "wait")


class AIPlayer:
    def __init__(self, gov, observe, decide=ollama_move):
        self.gov, self.observe, self.decide = gov, observe, decide
        self.delegation = None
        self.turn = self.seq = 0
        self.thinking = False
        self.answer = None  # (turn, move, error)
        self.last_move = self.error = ""

    @property
    def playing(self):
        return self.delegation is not None

    def start(self, seconds=600):
        self.turn += 1
        now = time.monotonic()
        self.delegation = Delegation(f"touchpad-{self.turn}", "full_autopilot", now, now + seconds, "touchpad handoff")
        self.gov.handle("resume", {})
        self.gov.handle("grant", self.delegation.to_dict())
        self.error = self.last_move = ""

    def stop(self):
        if self.delegation:
            self.gov.handle("revoke", {"id": self.delegation.id})
            self.delegation, self.answer = None, None
            self.turn += 1  # an answer still on its way belongs to an old turn

    def poll(self):
        """Call often. Sends a finished move and starts thinking about the next."""
        if not self.playing:
            return
        if not self.delegation.active(time.monotonic()):
            self.stop()
            return
        if self.answer:
            turn, move, error = self.answer
            self.answer = None
            if turn == self.turn:
                if error:  # no model, no moves: give the game back instead of guessing
                    self.error = error
                    self.stop()
                    return
                self.send(move)
        if not self.thinking:
            self.thinking = True
            threading.Thread(target=self._think, args=(self.turn, self.observe()), daemon=True).start()

    def _think(self, turn, image):
        try:
            self.answer = (turn, self.decide(image), "")
        except (OSError, ValueError, KeyError) as err:
            self.answer = (turn, "wait", str(err))
        finally:
            self.thinking = False

    def send(self, move):
        controls, seconds = MOVES.get(move, MOVES["wait"])
        self.last_move = move if move in MOVES else "wait"
        if not seconds:
            return
        self.seq += 1
        frames = (GamepadFrame(**controls),) * max(1, round(seconds * 1000 / FRAME_MS))
        packet = IntentPacket(seq=self.seq, source=Source.REFLEX, created_at=time.monotonic(), ttl_ms=500,
                              frames=frames, frame_dt_ms=FRAME_MS, producer="aether-ai-player",
                              delegation_id=self.delegation.id, note=move)  # fmt: skip
        self.gov.handle("intent", packet.to_dict())
