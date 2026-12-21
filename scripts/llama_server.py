"""The console's own model server: llama.cpp's llama-server, started on first use and stopped with the console.

Same interface as ai_player.ModelServer (decide, start, stop), with no Ollama. The server listens on 127.0.0.1 on a
free port and needs a per-run key. It and the model are files already on this PC (by default the ones LM Studio
downloaded; LM Studio itself does not run). AETHER_LLAMA_SERVER, AETHER_MODEL and AETHER_MMPROJ override them.
"""

from __future__ import annotations

import base64
import ctypes as ct
import io
import json
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.request
from collections import deque
from ctypes import wintypes as wt
from pathlib import Path

from ai_player import MOVES, PROMPT

LM_STUDIO = Path.home() / ".lmstudio"
MODEL_DIR = LM_STUDIO / "models" / "lmstudio-community" / "gemma-4-E4B-it-GGUF"
LOG = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AetherGameCompanion" / "llama-server.log"
MOVE_SCHEMA = {
    "type": "object",
    "properties": {"move": {"enum": list(MOVES)}},
    "required": ["move"],
    "additionalProperties": False,
}


def _version(folder):
    return tuple(int(part) for part in folder.name.rsplit("-", 1)[-1].split(".") if part.isdigit())


def installed():
    """(server exe, model, projector, extra DLL folder), or FileNotFoundError naming what is missing."""
    backends = LM_STUDIO / "extensions" / "backends"
    cuda = sorted(backends.glob("llama.cpp-win-x86_64-nvidia-cuda12-avx2-*"), key=_version)
    server = os.environ.get("AETHER_LLAMA_SERVER") or (cuda and cuda[-1] / "llama-server.exe")
    model = os.environ.get("AETHER_MODEL") or MODEL_DIR / "gemma-4-E4B-it-Q4_K_M.gguf"
    mmproj = os.environ.get("AETHER_MMPROJ") or MODEL_DIR / "mmproj-gemma-4-E4B-it-BF16.gguf"
    for label, path in (("llama-server", server), ("model", model), ("vision projector", mmproj)):
        if not path or not Path(path).is_file():
            raise FileNotFoundError(f"{label} not found: {path or backends}")
    return Path(server), Path(model), Path(mmproj), backends / "vendor" / "win-llama-cuda12-vendor-v2"


def _end_with_this_process(process):
    """Put the child in a job that Windows kills when the console dies, so a crash does not hold the GPU."""

    class Basic(ct.Structure):
        _fields_ = [
            ("process_time", ct.c_int64), ("job_time", ct.c_int64), ("flags", wt.DWORD),
            ("min_set", ct.c_size_t), ("max_set", ct.c_size_t), ("active", wt.DWORD),
            ("affinity", ct.c_size_t), ("priority", wt.DWORD), ("scheduling", wt.DWORD),
        ]  # fmt: skip

    class Extended(ct.Structure):
        _fields_ = [("basic", Basic), ("io", ct.c_uint64 * 6), ("memory", ct.c_size_t * 4)]

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wt.HANDLE
    kernel.SetInformationJobObject.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (wt.HANDLE, wt.HANDLE)
    job = kernel.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (
        job
        and kernel.SetInformationJobObject(job, 9, ct.byref(limits), ct.sizeof(limits))
        and kernel.AssignProcessToJobObject(job, int(process._handle))
    ):
        raise ct.WinError(ct.get_last_error())
    return job  # held open for as long as the server object lives


class LlamaServer:
    def __init__(self, files=None):
        self.files = files
        self.process = self.job = None
        self.port, self.key = 0, secrets.token_urlsafe(24)
        self.lock = threading.Lock()  # stop() comes from the Tk thread while decide() starts on a worker
        self.stopped = False
        self.recent: deque = deque(maxlen=4)  # moves already made
        self.seen = None  # thumbnail of the last picture

    def _request(self, path, body=None, timeout=5):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            None if body is None else json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=timeout) as reply:
            return json.load(reply)

    def start(self, wait=180):
        with self.lock:
            if self.stopped:
                raise OSError("model server was stopped")
            if not (self.process and self.process.poll() is None):
                self._launch()
            process = self.process
        deadline = time.monotonic() + wait
        while True:
            if process.poll() is not None:
                raise OSError(f"model server exited ({process.returncode}); see {LOG}")
            try:
                self._request("/health")  # 503 until the model is loaded
                return
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)

    def _launch(self):
        server, model, mmproj, vendor = self.files or installed()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        command = [str(server), "-m", str(model), "--mmproj", str(mmproj), "--host", "127.0.0.1",
                   "--port", str(self.port), "-ngl", "99", "-c", "4096", "--parallel", "1", "--jinja"]  # fmt: skip
        env = dict(os.environ, LLAMA_API_KEY=self.key, PATH=f"{vendor}{os.pathsep}{os.environ['PATH']}")
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("wb") as log:
            self.process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT,
                                            creationflags=subprocess.CREATE_NO_WINDOW)  # fmt: skip
        self.job = _end_with_this_process(self.process)

    def _prompt(self, image):
        """One picture has no past, so say what was tried and whether it changed anything."""
        thumb = image.convert("L").resize((32, 24)).tobytes()
        still = self.seen is not None and sum(abs(a - b) for a, b in zip(thumb, self.seen)) / len(thumb) < 2
        self.seen = thumb
        if not self.recent:
            return PROMPT
        note = f"{PROMPT} Your last moves, oldest first: {', '.join(self.recent)}."
        if still and self.recent[-1] != "wait":
            note += f" The picture has not changed since {self.recent[-1]}, so choose a different move."
        return note

    def decide(self, image):
        self.start()
        prompt = self._prompt(image)
        picture = io.BytesIO()
        image.convert("RGB").resize((672, 504)).save(picture, "JPEG", quality=80)
        url = "data:image/jpeg;base64," + base64.b64encode(picture.getvalue()).decode()
        reply = self._request(
            "/v1/chat/completions",
            {
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url}}],
                    }
                ],
                "temperature": 0,
                "max_tokens": 20,
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_schema", "json_schema": {"name": "move", "schema": MOVE_SCHEMA}},
            },
            timeout=180,
        )
        move = json.loads(reply["choices"][0]["message"]["content"])["move"]
        self.recent.append(move)
        return move

    def stop(self):
        with self.lock:
            self.stopped = True
            if self.process and self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=10)
            self.process = None
