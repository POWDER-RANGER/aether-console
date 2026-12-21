"""The console's model server: missing files are named, and stop() is final. SYNTHETIC: no model is loaded."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
llama_server = (
    pytest.importorskip("llama_server")
    if sys.platform == "win32"
    else pytest.skip("Windows only", allow_module_level=True)
)


def test_missing_model_is_named(tmp_path, monkeypatch):
    server = tmp_path / "llama-server.exe"
    server.write_bytes(b"")
    monkeypatch.setenv("AETHER_LLAMA_SERVER", str(server))
    monkeypatch.setenv("AETHER_MODEL", str(tmp_path / "absent.gguf"))
    with pytest.raises(FileNotFoundError, match="model not found"):
        llama_server.installed()


def test_a_stopped_server_does_not_start_again():
    server = llama_server.LlamaServer()
    server.stop()
    with pytest.raises(OSError, match="stopped"):
        server.start()
    assert server.process is None


def test_decide_sends_the_picture_and_reads_the_move(monkeypatch):
    from PIL import Image

    server, sent = llama_server.LlamaServer(), {}
    monkeypatch.setattr(server, "start", lambda: None)

    def reply(path, body, timeout):
        sent.update(path=path, body=body)
        return {"choices": [{"message": {"content": '{"move": "confirm"}'}}]}

    monkeypatch.setattr(server, "_request", reply)
    assert server.decide(Image.new("RGB", (8, 8))) == "confirm"
    assert sent["path"] == "/v1/chat/completions"
    assert sent["body"]["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_an_unchanged_picture_after_a_move_is_reported():
    from PIL import Image

    server = llama_server.LlamaServer()
    dark, light = Image.new("RGB", (64, 48)), Image.new("RGB", (64, 48), "white")
    assert "last moves" not in server._prompt(dark)
    server.recent.append("forward")
    assert "choose a different move" in server._prompt(dark)
    assert "choose a different move" not in server._prompt(light)
