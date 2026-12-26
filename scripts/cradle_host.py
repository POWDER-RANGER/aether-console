"""Runs Cradle (github.com/BAAI-Agents/Cradle, MIT) in its own process and environment, for cradle_brain.py.

Started as: <Cradle's python> cradle_host.py <Cradle checkout> <run folder>. It talks to the console over its own
stdin and stdout, one JSON object per line:

  in   hello   the model servers, the moves and what they do, and where Grounding DINO runs
       step    one look at the game: the picture, the goal and what the last move did
       cancel  drop that step; the player took the game back
  out  ready, stage, move, cancelled, error (this step failed), failed (Cradle cannot run)

Each step is one round of Cradle: gather information, reflect on the last move, infer the next subtask, rank the
skills, plan one action. A skill here only writes its name down. The console decides whether that move is made, and the
Governor makes it. The checkout is not changed: the replacements are made in memory, and prompts are in cradle_env/.

Runs on Cradle's Python 3.10.
"""

from __future__ import annotations

import base64
import http.client
import json
import logging
import os
import queue
import re
import select
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from urllib.parse import urlsplit

import cradle_guard

ENV = Path(__file__).resolve().parent / "cradle_env"
KEYS = (
    "Screen_classification", "Description", "Target_object_name", "Reasoning", "Progress", "History_summary",
    "Subtask", "Actions",
)  # fmt: skip
PROGRESS = ("closer", "same", "worse", "unknown")
MAX_TOKENS = 300
SEEN = 6  # moves told to the planner


class Cancelled(BaseException):
    """Not an Exception, so that Cradle's catch-all handlers let it through. So is ModelServerError."""


class ModelServerError(BaseException):
    pass


class Models:
    """One local, OpenAI-format server call at a time. cancel() cuts the call that is running."""

    def __init__(self, chat, embed):
        self.chat, self.embed = chat, embed
        self.step = self.cancelled = 0  # ids: a step at or below `cancelled` is dropped
        self.sock = None
        self.vectors = {}

    def cancel(self, step):
        self.cancelled = max(self.cancelled, step)
        sock = self.sock
        if sock and self.step <= self.cancelled:
            try:
                sock.shutdown(2)
            except OSError:
                pass

    def check(self):
        if self.step <= self.cancelled and self.step:
            raise Cancelled

    def wait(self, sock, timeout):
        """Until the server starts to answer. Looks for a cancel ten times a second: on Windows, shutting a socket down
        from another thread may not wake a read that is waiting on it."""
        end = time.monotonic() + timeout
        while not select.select([sock], [], [], 0.1)[0]:
            self.check()
            if time.monotonic() > end:
                raise TimeoutError(f"no answer in {timeout} s")

    def post(self, server, path, body, timeout=180):
        url = urlsplit(server["url"])
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=timeout)
        headers = {"Content-Type": "application/json"}
        if server.get("key"):
            headers["Authorization"] = f"Bearer {server['key']}"
        try:
            connection.connect()
            self.sock = connection.sock
            self.check()
            connection.request("POST", url.path.rstrip("/") + path, json.dumps(body), headers)
            self.wait(connection.sock, timeout)
            reply = connection.getresponse()
            status, data = reply.status, reply.read()
            self.check()  # a cut connection can also look like an empty reply
            if status != 200:
                raise ModelServerError(f"{server['url']} answered {status}: {data[:200].decode('utf-8', 'replace')}")
            return json.loads(data)
        except (OSError, http.client.HTTPException, ValueError) as err:
            self.check()
            raise ModelServerError(f"no answer from the model server at {server['url']}: {err}") from err
        finally:
            self.sock = None
            connection.close()

    def complete(self, content):
        body = {
            "model": self.chat["model"],
            "messages": [{"role": "user", "content": content}],
            "temperature": 0,
            "max_tokens": MAX_TOKENS,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        reply = self.post(self.chat, "/chat/completions", body)
        try:
            return reply["choices"][0]["message"]["content"] or "", reply.get("usage") or {}
        except (KeyError, IndexError, TypeError) as err:
            raise ModelServerError(f"{self.chat['url']} sent no message") from err

    def vector(self, text):
        """The embedding, as long as the model makes it. With no embedding model, one zero: every skill ranks equal."""
        if not self.embed:
            return [0.0]
        if text not in self.vectors:
            reply = self.post(self.embed, "/embeddings", {"model": self.embed["model"], "input": text})
            try:
                self.vectors[text] = [float(value) for value in reply["data"][0]["embedding"]]
            except (KeyError, IndexError, TypeError) as err:
                raise ModelServerError(f"{self.embed['url']} sent no embedding") from err
        return self.vectors[text]


def tidy(text):
    """Cradle reads a key only on a line of its own. Small models put the answer on the same line."""
    keys = "|".join(KEYS).replace("_", "[ _]")
    return re.sub(rf"(?mi)^[\W_]*({keys})[*_\s]*:[*_ \t]*", lambda m: f"{m[1].strip().replace(' ', '_')}:\n", text)


def _package(name, folder):
    """A Cradle package without its __init__, which would load every game and every paid client it supports."""
    module = ModuleType(name)
    module.__path__ = [str(folder)]
    sys.modules[name] = module
    return module


def load_cradle(root, run):
    """Import the parts of Cradle that are used, behind the output block, and check that the block holds."""
    gui_utils = cradle_guard.install()
    sys.path.insert(0, str(root))
    os.chdir(root)  # Cradle names its model files relative to its own folder
    provider = _package("cradle.provider", root / "cradle" / "provider")
    environment = _package("cradle.environment", root / "cradle" / "environment")
    sys.modules["cradle.utils.image_utils"] = cradle_guard._StandIn("cradle.utils.image_utils")

    from cradle.config.config import Config

    Config.work_dir = str(run)  # its logs and pictures go beside the console's, not into the checkout
    import cradle

    cradle.provider, cradle.environment = provider, environment
    import cradle.provider.base as base

    provider.BaseProvider, provider.BaseModuleProvider = base.BaseProvider, base.BaseModuleProvider
    provider.LLMProvider, provider.EmbeddingProvider = base.LLMProvider, base.EmbeddingProvider
    provider.VideoRecordProvider = cradle_guard._StandIn("cradle.provider").VideoRecordProvider

    import cradle.gameio

    cradle.gameio.gui_utils = gui_utils
    from cradle.environment.skill import Skill
    from cradle.environment.skill_registry import SkillRegistry
    from cradle.gameio.game_manager import GameManager
    from cradle.memory import LocalMemory
    from cradle.provider.llm.openai import OpenAIProvider
    from cradle.provider.module.action_planning import ActionPlanningProvider
    from cradle.provider.module.information_gathering import InformationGatheringProvider
    from cradle.provider.module.self_reflection import SelfReflectionProvider
    from cradle.provider.module.task_inference import TaskInferenceProvider

    config = Config()
    config.load_env_config(str(ENV / "env_config.json"))
    config.skill_local_path = str(run / "skills")
    blocked = cradle_guard.prove(gui_utils)
    return SimpleNamespace(
        blocked=blocked, config=config, Skill=Skill, SkillRegistry=SkillRegistry, GameManager=GameManager, memory=LocalMemory(),
        OpenAIProvider=OpenAIProvider, gather=InformationGatheringProvider, reflect=SelfReflectionProvider,
        infer=TaskInferenceProvider, plan=ActionPlanningProvider,
    )  # fmt: skip


class Finder:
    """Grounding DINO through Cradle's own wrapper, loaded on first use. On the CPU it leaves the card to the model."""

    def __init__(self, device, root):
        self.device, self.root, self.detect = device, root, None
        self.note = "off" if device == "off" else device

    def find(self, picture, target):
        if self.device == "off":
            return ""
        try:
            if not self.detect:
                if not (self.root / "cache" / "groundingdino_swinb_cogcoor.pth").is_file():
                    raise FileNotFoundError("weights not found")
                import groundingdino.util.inference  # noqa: F401  Cradle hides any failure of this import
                from cradle.utils.object_utils import groundingdino_detect

                self.detect = groundingdino_detect
            _, boxes, scores, _ = self.detect(
                image_path=picture, text_prompt=target, box_threshold=0.4, device=self.device
            )
        except (Exception, cradle_guard.OutputBlocked) as err:  # the model still sees the picture: go on and say so
            self.device, self.note = "off", f"off: {type(err).__name__}: {err}"[:200]
            return ""
        found = [
            f"{target} at {float(x):.2f} across, {float(y):.2f} down (score {float(score):.2f})"
            for (x, y, _w, _h), score in list(zip(boxes, scores))[:4]
        ]
        return "; ".join(found) or f"no {target} found"


class Runner:
    def __init__(self, parts, models, moves, finder, say):
        self.parts, self.models, self.moves, self.finder, self.say = parts, models, moves, finder, say
        self.memory, self.chosen, self.done = parts.memory, [], []
        self.pictures = Path(parts.config.work_dir)
        provider = self._provider()
        settings = {
            **parts.config.skill_configs,
            "skill_from_default": False,  # never load pickled skills from a file
            "skills_registered": {name: self._skill(name, words) for name, words in moves.items()},
        }

        class Registry(parts.SkillRegistry):
            def store_skills_to_file(self, *_):
                pass

            def register_skill_from_code(self, *_, **__):  # Cradle runs code that the model wrote; not here
                return False, "generated skills are off"

        self.registry = Registry(skill_configs=settings, embedding_provider=provider)
        self.manager = parts.GameManager(
            "aether", embedding_provider=provider, llm_provider=provider, skill_registry=self.registry
        )
        self.manager.post_action_wait = lambda: None  # the console waits for the move to finish
        for stage in ("gather", "reflect", "infer", "plan"):
            template = f"{ENV.as_posix()}/./res/{stage}.prompt"  # Cradle insists on "./res/" in the path
            setattr(self, stage, getattr(parts, stage)(template_path=template, llm_provider=provider, gm=self.manager))

    def _provider(self):
        models = self.models

        class Local(self.parts.OpenAIProvider):
            """Cradle's own prompt assembly, with every call going to this PC and no paid client loaded."""

            def init_provider(self, provider_cfg):
                raise NotImplementedError("the console chooses the models")

            def create_completion(self, messages, *_, **__):
                content = []  # one user message: some local chat templates refuse a system part or two users in a row
                for message in messages:
                    for part in message["content"]:
                        if part["type"] == "image_url":
                            part = {"type": "image_url", "image_url": {"url": part["image_url"]["url"]}}
                        content.append(part)
                text, usage = models.complete(content)
                logging.getLogger("aether").info("model: %s", text)
                return tidy(text), usage

            async def create_completion_async(self, messages, *_, **__):
                return self.create_completion(messages)

            def embed_documents(self, texts):  # Cradle sends OpenAI token numbers here, which mean nothing locally
                return [models.vector(text) for text in texts]

            def get_embedding_dim(self):
                return len(models.vector("dimension"))

        return Local()

    def _skill(self, name, words):
        def skill():
            self.chosen.append(name)

        skill.__name__, skill.__doc__ = name, words
        code = f"{name}()"
        return self.parts.Skill(name, skill, None, code, base64.b64encode(code.encode()).decode())

    def forget(self):
        self.memory.working_area.clear()
        self.memory.recent_history.clear()
        self.done.clear()

    def _stage(self, name, step, pictures, **values):
        self.models.check()
        self.say(type="stage", id=step["id"], name=name)
        self.memory.working_area.update(values)
        self.memory.working_area["image_introduction"] = [
            {"introduction": words, "path": str(path), "assistant": ""} for words, path in pictures
        ]
        started = time.monotonic()
        reply = {key: value for key, value in getattr(self, name)().items() if key and value not in (None, "", "null")}
        self.models.check()
        self.took[name] = round((time.monotonic() - started) * 1000)
        self.memory.update_info_history(reply)
        return reply

    def step(self, step):
        """One round of Cradle. Returns the move it chose."""
        if step["fresh"]:
            self.forget()
        self.took, self.chosen[:] = {}, []
        area = self.memory.working_area
        for key in ("description", "target_object_name", "reasoning", "actions", "error_message", "objects"):
            area.pop(key, None)
        now = self.pictures / f"look_{step['id']:05d}.jpeg"
        now.write_bytes(base64.b64decode(step["picture"]))
        before = area.get("picture")
        looks = [("This is the game now.", now)]
        if step.get("radar"):
            radar = self.pictures / f"radar_{step['id']:05d}.jpeg"
            radar.write_bytes(base64.b64decode(step["radar"]))
            looks.append((step["radar_note"], radar))
        area.update(
            task_description=step["goal"], route=step["route"], notes=step["notes"], player=step["player"],
            picture=str(now), progress="unknown",
        )  # fmt: skip

        seen = self._stage("gather", step, looks)
        target = str(seen.get("target_object_name", "")).strip().splitlines()[:1]
        if target:
            self.say(type="stage", id=step["id"], name="find")
            started = time.monotonic()
            area["objects"] = self.finder.find(str(now), target[0][:60])
            self.took["find"] = round((time.monotonic() - started) * 1000)

        if self.done and before:
            pair = [("This is the game before the last move.", before), ("This is the game now.", now)]
            effect = step["effect"] or "was not measured"
            self._stage("reflect", step, pair, last_move=self.done[-1], effect=effect)
            self.done[-1] = f"{self.done[-1]} ({effect})"
        said = str(area.get("progress", "")).strip(" .*_\"'`\n").lower()
        progress = said if said in PROGRESS else "unknown"  # "no closer than before" is not closer

        self._stage("infer", step, [], reflection=area.pop("reasoning", ""), moves_done="; ".join(self.done[-SEEN:]))

        ranked = [
            name for name in self.registry.retrieve_skills(step["goal"], len(self.moves), "") if name in step["moves"]
        ]
        area["skill_library"] = "\n".join(f"{name}(): {self.moves[name]}" for name in ranked)
        move = self._plan(step, looks, ranked) or self._plan(step, looks, ranked)
        if not move:
            raise ValueError("Cradle's planner named no move on offer, twice")
        self.done.append(move)
        return dict(move=move, progress=progress, see=str(seen.get("description", ""))[:80], ms=self.took)

    def _plan(self, step, looks, ranked):
        actions = self._stage("plan", step, looks).get("actions") or []
        for action in actions:
            called = re.search(r"\w+", action)
            if called and called[0] in ranked:
                self.manager.execute_actions([f"{called[0]}()"])  # writes the name down, and sends nothing
                if self.chosen:
                    return self.chosen[-1]
        named = " ".join(actions)[:60] or "nothing"
        self.memory.working_area["error_message"] = f"{named} is not on the list. Choose one from the list."
        return None


def open_channel():
    """(commands in, answers out), on handles of their own.

    Standard input becomes the null device. On Windows a read waiting on a pipe holds up every other call on that
    handle, and libraries such as numpy ask about standard input while they load: Cradle would never start. Standard
    output becomes the log, so nothing Cradle prints can land among the answers.
    """
    commands = os.fdopen(os.dup(0), encoding="utf-8")
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    os.dup2(2, 1)
    if sys.platform == "win32":
        import ctypes
        import msvcrt

        kernel = ctypes.WinDLL("kernel32")
        kernel.SetStdHandle.argtypes = (ctypes.c_uint32, ctypes.c_void_p)
        for number, name in ((0, -10), (1, -11)):
            kernel.SetStdHandle(name & 0xFFFFFFFF, msvcrt.get_osfhandle(number))
    return commands, answers


def main(root, run):
    commands, channel = open_channel()
    lock, inbox, models = threading.Lock(), queue.Queue(), Models(None, None)

    def say(**message):
        with lock:
            channel.write(json.dumps(message) + "\n")
            channel.flush()

    def listen():
        for line in commands:
            message = json.loads(line)
            if message["type"] == "cancel":
                models.cancel(message["id"])
            else:
                inbox.put(message)
        os._exit(0)  # the console closed the channel or died

    threading.Thread(target=listen, daemon=True).start()
    hello = inbox.get()
    models.chat, models.embed = hello["chat"], hello["embed"]
    try:
        parts = load_cradle(Path(root).resolve(), Path(run).resolve())
        logging.getLogger().setLevel(logging.INFO)  # at DEBUG, Cradle logs every picture as text
        finder = Finder(hello["dino"], Path(root).resolve())
        runner = Runner(parts, models, hello["moves"], finder, say)
        dimension = len(models.vector("dimension")) if models.embed else 0
    except ModuleNotFoundError as err:
        say(type="failed", error=f"Cradle's environment is missing {err.name}")
        return 1
    except BaseException as err:
        say(type="failed", error=f"{type(err).__name__}: {err}"[:300])
        raise
    say(type="ready", blocked=parts.blocked, embedding=dimension, dino=finder.note)
    while True:
        step = inbox.get()
        models.step = step["id"]
        try:
            say(type="move", id=step["id"], dino=finder.note, **runner.step(step))
        except Cancelled:
            say(type="cancelled", id=step["id"])
        except cradle_guard.OutputBlocked as err:
            say(type="error", id=step["id"], error=f"Cradle tried to use the real keyboard or mouse ({err}); blocked")
        except (ModelServerError, Exception) as err:
            logging.getLogger("aether").exception("step failed")
            say(type="error", id=step["id"], error=str(err)[:300] or type(err).__name__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
