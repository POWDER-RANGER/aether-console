"""A stand-in for a local OpenAI-format model server. Answers are scripted; every request is kept."""

import gc
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ModelServer:
    def __init__(self, models=("gemma-test", "nomic-embed-text:latest"), size=768, answer=None):
        self.models, self.size, self.answer = models, size, answer or played
        self.asked, self.embedded, self.keys, self.cut = [], [], [], 0
        self.delay, self.status = 0.0, 200
        stand = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, payload):
                data = json.dumps(payload).encode()
                self.send_response(stand.status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                stand.keys.append(self.headers.get("Authorization"))
                self.reply({"data": [{"id": name} for name in stand.models]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stand.keys.append(self.headers.get("Authorization"))
                if self.path.endswith("/embeddings"):
                    stand.embedded.append(body)
                    self.reply({"data": [{"embedding": vector(body["input"], stand.size)}]})
                    return
                text = "\n".join(part.get("text", "") for part in body["messages"][0]["content"])
                stand.asked.append(body)
                time.sleep(stand.delay)
                try:
                    self.reply({"choices": [{"message": {"content": stand.answer(text)}}], "usage": {}})
                except OSError:
                    stand.cut += 1

        gc.collect()  # a Tk window an earlier test left must be freed on this thread: Tcl aborts if a server thread does it
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def text(self, number=-1):
        return "\n".join(part.get("text", "") for part in self.asked[number]["messages"][0]["content"])

    def pictures(self, number=-1):
        return sum(part["type"] == "image_url" for part in self.asked[number]["messages"][0]["content"])

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def vector(text, size):
    """Texts about the same words point the same way: enough to see a ranking."""
    values = [0.001] * size
    for word in text.lower().replace(":", " ").replace(",", " ").split():
        values[sum(word.encode()) % size] += 1.0
    return values


def stage(text):
    for mark, name in (
        ("Screen_classification:", "gather"),
        ("Progress:", "reflect"),
        ("History_summary:", "infer"),
        ("Actions:", "plan"),
    ):
        if mark in text:
            return name
    raise AssertionError(f"not one of the four prompts: {text[:80]}")


def played(text, move="forward"):
    """What a small model sends: keys and answers on one line, some of them in bold."""
    return {
        "gather": "**Screen_classification:** playable\nDescription: A corridor with a door ahead.\nTarget_object_name: door",
        "reflect": "Reasoning: The door is nearer.\nProgress: closer",
        "infer": "History_summary: Walked up the corridor.\nSubtask: Reach the door.",
        "plan": f"Reasoning: The way is clear.\nActions:\n```python\n{move}()\n```",
    }[stage(text)]
