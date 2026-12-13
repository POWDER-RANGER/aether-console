"""OllamaSupervisor request options and model check, against a local fake Ollama server (SYNTHETIC).

The fake server records each request body, so these tests check the bytes the supervisor actually sends. No model
runs; latency on real hardware is only in the MSI bench (engineering/STATUS.md).
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import numpy as np
import pytest

from aether import bench
from aether.cli_ext import _supervisor_cli_options, supervisor_preflight, warm_supervisor
from prrex.backends import ollama_vlm
from prrex.backends.base import make_supervisor

REPLY = {"phase": "gameplay", "objective": "synthetic", "subgoals": [], "explanation": "ok", "confidence": 0.7}


class FakeOllama:
    def __init__(self, installed: list[str]):
        self.installed = installed
        self.bodies: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep pytest output clean
                return None

            def _send(self, code: int, payload: dict) -> None:
                data = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/api/tags":
                    self._send(200, {"models": [{"name": n, "model": n} for n in fake.installed]})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.bodies.append(body)
                if ollama_vlm._tagged(body["model"]) not in {ollama_vlm._tagged(n) for n in fake.installed}:
                    self._send(404, {"error": f"model '{body['model']}' not found"})
                else:
                    self._send(200, {"message": {"content": json.dumps(REPLY)}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ollama():
    with FakeOllama(["qwen2.5vl:7b", "llava:latest"]) as fake:
        yield fake


def test_defaults_send_context_and_keep_alive(ollama) -> None:
    sup = ollama_vlm.OllamaSupervisor(host=ollama.host)
    out = sup.assess({"roi": np.zeros((8, 8, 3), dtype=np.uint8)}, "world", "goal", ["a", "b"])
    assert out.confidence == 0.7
    body = ollama.bodies[-1]
    assert body["model"] == "qwen2.5vl:7b"
    assert body["options"] == {"num_ctx": 8192}
    assert body["keep_alive"] == "30m"
    assert body["format"] == "json" and body["stream"] is False
    assert len(body["messages"][0]["images"]) == 1


def test_settings_options_override_defaults_and_none_omits(ollama) -> None:
    sup = ollama_vlm.OllamaSupervisor(
        host=ollama.host, num_ctx=None, keep_alive=None, options={"temperature": 0.1, "num_gpu": 99}
    )
    sup.assess({}, "", None, [])
    body = ollama.bodies[-1]
    assert body["options"] == {"temperature": 0.1, "num_gpu": 99}
    assert "keep_alive" not in body

    bare = ollama_vlm.OllamaSupervisor(host=ollama.host, num_ctx=None, keep_alive=None)
    bare.assess({}, "", None, [])
    assert "options" not in ollama.bodies[-1] and "keep_alive" not in ollama.bodies[-1]

    explicit = ollama_vlm.OllamaSupervisor(host=ollama.host, options={"num_ctx": 4096})
    assert explicit.request_options() == {"num_ctx": 4096}


def test_images_capped_at_max_images(ollama) -> None:
    rois = {f"r{i}": np.zeros((4, 4, 3), dtype=np.uint8) for i in range(5)}
    ollama_vlm.OllamaSupervisor(host=ollama.host, max_images=2).assess(rois, "", None, [])
    assert len(ollama.bodies[-1]["messages"][0]["images"]) == 2


def test_missing_model_names_installed_models(ollama) -> None:
    sup = ollama_vlm.OllamaSupervisor(model="qwen2.5vl:3b", host=ollama.host)
    with pytest.raises(ollama_vlm.ModelNotInstalled) as caught:
        sup.check_model()
    assert caught.value.installed == ["llava:latest", "qwen2.5vl:7b"]
    assert "ollama pull qwen2.5vl:3b" in str(caught.value)
    with pytest.raises(ollama_vlm.ModelNotInstalled):
        sup.assess({}, "", None, [])


def test_untagged_name_matches_latest(ollama) -> None:
    ollama_vlm.OllamaSupervisor(model="llava", host=ollama.host).check_model()
    ollama_vlm.OllamaSupervisor(model="qwen2.5vl:7b", host=ollama.host + "/").check_model()


def test_invalid_settings_refused() -> None:
    with pytest.raises(ValueError):
        ollama_vlm.OllamaSupervisor(model="")
    with pytest.raises(ValueError):
        ollama_vlm.OllamaSupervisor(num_ctx=64)


def test_registry_passes_settings_through(ollama) -> None:
    sup = make_supervisor("ollama", model="llava:latest", num_ctx=4096, keep_alive=-1, host=ollama.host)
    assert sup.name == "ollama:llava:latest"
    sup.assess({}, "", None, [])
    assert ollama.bodies[-1]["options"] == {"num_ctx": 4096}
    assert ollama.bodies[-1]["keep_alive"] == -1


def test_companion_preflight(ollama, capsys) -> None:
    ok = ollama_vlm.OllamaSupervisor(host=ollama.host)
    assert supervisor_preflight(ok) is None
    missing = ollama_vlm.OllamaSupervisor(model="qwen2.5vl:3b", host=ollama.host)
    assert "supervisor not started" in supervisor_preflight(missing)
    assert supervisor_preflight(SimpleNamespace(name="null")) is None  # backends without a check are not blocked
    unreachable = ollama_vlm.OllamaSupervisor(host="http://127.0.0.1:9", timeout_s=0.5)
    assert supervisor_preflight(unreachable) is None
    assert "could not list Ollama models" in capsys.readouterr().out


def test_bench_cli_options() -> None:
    blank = SimpleNamespace(model=None, num_ctx=None, keep_alive=None)
    assert _supervisor_cli_options(blank) == {}
    full = SimpleNamespace(model="qwen2.5vl:7b", num_ctx=0, keep_alive="None")
    assert _supervisor_cli_options(full) == {"model": "qwen2.5vl:7b", "num_ctx": None, "keep_alive": None}


def test_inference_bench_records_request_options(ollama, tmp_path) -> None:
    record = bench.run_inference(
        "ollama", calls=2, root=tmp_path, supervisor_options={"host": ollama.host, "num_ctx": 4096}
    )
    assert record["results"]["ollama"]["status"] == "completed"
    assert record["ollama_request"] == {"model": "qwen2.5vl:7b", "options": {"num_ctx": 4096}, "keep_alive": "30m"}
    assert len(ollama.bodies) == 3  # one cold call, two warm


def test_shipped_env02_settings_build_the_measured_request() -> None:
    from aether.runtime.config import load_platform_settings

    st = load_platform_settings("configuration/platform/ENV-02.yaml")
    sup = ollama_vlm.OllamaSupervisor(**st.backends.supervisor_options)
    assert sup.model == "qwen2.5vl:7b"
    assert sup.request_options() == {"num_ctx": 8192}
    assert sup.keep_alive == "30m"


def test_warm_loads_with_the_same_options_as_assess(ollama) -> None:
    sup = ollama_vlm.OllamaSupervisor(host=ollama.host, num_ctx=4096)
    assert sup.warm() >= 0
    (warm,) = ollama.bodies
    assert warm["messages"] == [] and warm["model"] == "qwen2.5vl:7b"
    sup.assess({}, "", None, [])
    assert warm["options"] == ollama.bodies[-1]["options"] == {"num_ctx": 4096}
    assert warm["keep_alive"] == ollama.bodies[-1]["keep_alive"] == "30m"
    with pytest.raises(ollama_vlm.ModelNotInstalled):
        ollama_vlm.OllamaSupervisor(model="absent:1b", host=ollama.host).warm()


def test_companion_warm_up_runs_in_the_background_and_never_raises(ollama, capsys) -> None:
    warm_supervisor(ollama_vlm.OllamaSupervisor(host=ollama.host)).join(5)
    assert "supervisor model loaded" in capsys.readouterr().out
    warm_supervisor(ollama_vlm.OllamaSupervisor(model="absent:1b", host=ollama.host)).join(5)
    assert "warm-up failed (ModelNotInstalled" in capsys.readouterr().out
    assert warm_supervisor(SimpleNamespace(name="null")) is None
