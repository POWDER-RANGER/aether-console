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


def test_decide_sends_the_pictures_and_reads_the_reply(monkeypatch):
    from PIL import Image

    server, sent = llama_server.LlamaServer(), {}
    monkeypatch.setattr(server, "start", lambda: None)

    def reply(path, body, timeout):
        sent.update(path=path, body=body)
        return {"choices": [{"message": {"content": '{"see": "title", "progress": "same", "move": "confirm"}'}}]}

    monkeypatch.setattr(server, "_request", reply)
    picture = Image.new("RGB", (8, 8))
    assert server.decide([picture, picture], "goal text")["move"] == "confirm"
    assert sent["path"] == "/v1/chat/completions"
    text, *images = sent["body"]["messages"][0]["content"]
    assert text["text"] == "goal text"
    assert len(images) == 2 and images[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    server.pictures_first = True
    server.decide([picture, picture], "goal text")
    assert [part["type"] for part in sent["body"]["messages"][0]["content"]] == ["image_url", "image_url", "text"]
