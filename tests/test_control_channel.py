"""The control channel refuses strangers and presses only enabled buttons. SYNTHETIC: an off-screen Tk window."""

import json
import sys
import threading
import tkinter as tk
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import control_channel  # noqa: E402


@pytest.fixture
def channel(tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.geometry("+-3000+-3000")
    pressed = []
    tk.Button(root, text="STOP", command=lambda: pressed.append("STOP")).pack()
    tk.Button(root, text="Replay", state="disabled").pack()
    root.update()
    events = tmp_path / "events.jsonl"
    events.write_text('{"kind": "one"}\n{"kind": "two"}\n', encoding="utf-8")
    asked = []

    class Log:
        def __init__(self):
            self.rows = []

        def append(self, kind, **fields):
            self.rows.append({"kind": kind, **fields})

    log = Log()

    def reply(text):
        asked.append(text)
        return f"heard {text}"

    ch = control_channel.ControlChannel(
        root,
        lambda: {"line": "hi"},
        events,
        dict,
        log,
        endpoint_file=tmp_path / "control.json",
        ask=reply,
    )
    yield ch, root, pressed, asked, log
    ch.close()
    root.destroy()


def ask(channel, root, path, body=None, headers=None):
    """Request from a worker thread while this thread runs Tk."""
    result = []

    def work():
        sent = {"Authorization": f"Bearer {channel.token}", **(headers or {})}
        request = urllib.request.Request(
            f"http://127.0.0.1:{channel.port}{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers=sent,
        )
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as reply:
                result.append((reply.status, json.loads(reply.read())))
        except urllib.error.HTTPError as err:
            result.append((err.code, json.loads(err.read())))

    worker = threading.Thread(target=work)

    def poll():
        if worker.is_alive():
            root.after(10, poll)
        else:
            root.after(20, root.quit)  # lets a queued button press run

    worker.start()
    root.after(10, poll)
    root.mainloop()
    return result[0]


def test_reads_and_presses(channel):
    ch, root, pressed, _asked, _log = channel
    assert ask(ch, root, "/state") == (200, {"line": "hi"})
    assert ask(ch, root, "/events?n=1") == (200, [{"kind": "two"}])
    assert [b["name"] for b in ask(ch, root, "/buttons")[1]] == ["STOP", "Replay"]
    assert ask(ch, root, "/press", {"name": "stop"})[0] == 200
    assert pressed == ["STOP"]
    assert ask(ch, root, "/press", {"name": "Replay"})[0] == 409
    assert ask(ch, root, "/press", {"name": "nope"})[0] == 404


def test_refuses_strangers(channel):
    ch, root, pressed, _asked, _log = channel
    for headers, status in [
        ({"Authorization": "Bearer wrong"}, 401),
        ({"Origin": "http://example.test"}, 403),
        ({"Host": "rebound.test"}, 403),
    ]:
        assert ask(ch, root, "/press", {"name": "STOP"}, headers)[0] == status
    assert pressed == []
    assert ch.server.server_address[0] == "127.0.0.1"


def test_close_removes_only_its_own_endpoint(channel):
    ch = channel[0]
    ch.endpoint_file.write_text('{"token": "newer"}', encoding="utf-8")
    ch.close()
    assert ch.endpoint_file.exists()


def test_ask_delivers_the_text_and_returns_the_reply(channel):
    ch, root, pressed, asked, log = channel
    status, body = ask(ch, root, "/ask", {"text": "Where is the cargo dock?"})
    assert status == 200
    assert asked == ["Where is the cargo dock?"]
    assert body["reply"] == "heard Where is the cargo dock?"
    assert body["source"] == "control_channel"
    assert pressed == []
    logged = [row for row in log.rows if row["kind"] == "control_ask"]
    assert logged and logged[0]["source"] == "control_channel"
    assert logged[0]["text"] == "Where is the cargo dock?"
    assert logged[0]["reply"] == "heard Where is the cargo dock?"


def test_ask_refuses_a_stranger_and_an_empty_message(channel):
    ch, root, _pressed, asked, _log = channel
    assert ask(ch, root, "/ask", {"text": "hello"}, {"Authorization": "Bearer wrong"})[0] == 401
    assert ask(ch, root, "/ask", {"text": "   "})[0] == 400
    assert ask(ch, root, "/ask", {"text": 3})[0] == 400
    assert asked == []
