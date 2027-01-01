"""The control client can ask the console. SYNTHETIC: the endpoint file points at a local stub."""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import aether_ctl  # noqa: E402


def test_ask_posts_the_text_and_prints_the_reply(tmp_path, monkeypatch, capsys):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            size = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(size))
            seen.append((self.path, self.headers.get("Authorization"), body))
            payload = json.dumps({"reply": "The dock is east.", "source": "control_channel"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    endpoint = tmp_path / "control.json"
    endpoint.write_text(json.dumps({"port": server.server_address[1], "token": "session-key"}), encoding="utf-8")
    monkeypatch.setattr(aether_ctl, "ENDPOINT_FILE", endpoint)
    try:
        assert aether_ctl.main(["ask", "Where", "is", "the", "dock?"]) == 0
    finally:
        server.shutdown()
        server.server_close()
    assert seen == [("/ask", "Bearer session-key", {"text": "Where is the dock?"})]
    assert "The dock is east." in capsys.readouterr().out
