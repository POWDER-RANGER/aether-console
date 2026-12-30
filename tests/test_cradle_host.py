"""Cradle's process, the parts that need no Cradle: cutting a model call, and saying why the finder is off. SYNTHETIC."""

import socket
import sys
import threading
import time
from pathlib import Path
from types import ModuleType

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cradle_guard  # noqa: E402
import cradle_host  # noqa: E402


@pytest.fixture
def silent():
    """A server that takes the question and never answers."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        yield {"url": f"http://127.0.0.1:{listener.getsockname()[1]}/v1", "model": "m"}


@pytest.mark.parametrize("socket_wakes", [True, False], ids=["shutdown wakes the read", "shutdown wakes nothing"])
def test_a_cancel_ends_a_model_call_at_once(silent, socket_wakes):
    models, ended = cradle_host.Models(silent, None), []
    models.step = 1

    def ask():
        try:
            models.post(silent, "/chat/completions", {}, timeout=5)
        except cradle_host.Cancelled:
            ended.append(time.monotonic())

    worker = threading.Thread(target=ask, daemon=True)
    worker.start()
    time.sleep(0.4)
    if not socket_wakes:  # what the takeback looked like on Windows: it lasted as long as the model did
        models.sock = None
    asked = time.monotonic()
    models.cancel(1)
    worker.join(3)
    assert ended and ended[0] - asked < 1.0


def test_a_server_that_never_answers_is_still_given_up_on(silent):
    models = cradle_host.Models(silent, None)
    models.step = 1
    with pytest.raises(cradle_host.ModelServerError, match="no answer in 0.3 s"):
        models.post(silent, "/chat/completions", {}, timeout=0.3)


@pytest.mark.parametrize("failure", [ImportError("no module _C"), cradle_guard.OutputBlocked("user32")])
def test_the_finder_says_what_really_stopped_it(tmp_path, monkeypatch, failure):
    """Cradle imports the finder under a bare `except: pass`, so the run on the MSI only said that a name was missing."""
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "groundingdino_swinb_cogcoor.pth").touch()

    class Refusing:
        def find_spec(self, name, *_):
            if name == "groundingdino.util.inference":
                raise failure

    for name in ("groundingdino", "groundingdino.util"):
        module = ModuleType(name)
        module.__path__ = []
        monkeypatch.setitem(sys.modules, name, module)
    hidden = ModuleType("cradle.utils.object_utils")

    def detect(**_):
        raise NameError("name 'load_model' is not defined")

    hidden.groundingdino_detect = detect
    for name in ("cradle", "cradle.utils"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setitem(sys.modules, "cradle.utils.object_utils", hidden)
    monkeypatch.setattr(sys, "meta_path", [Refusing(), *sys.meta_path])
    finder = cradle_host.Finder("cpu", tmp_path)
    assert finder.find("p.png", "door") == ""
    assert str(failure) in finder.note and type(failure).__name__ in finder.note
