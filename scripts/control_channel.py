"""Loopback control channel for the running console: read state and events, take pictures, press its buttons.

Listens on 127.0.0.1 only, on a port the system picks. Every request needs the per-session secret, which is written
with the port to control.json under the user's local app data. A press calls the button's own command inside Tk, so
no mouse or keyboard input is made. HTTP threads never touch Tk: each request is queued and run on the Tk thread.

  GET  /state     GET /events?n=50     GET /buttons     GET /screenshot?target=console|game
  POST /press     {"name": "STOP"}  or  {"index": 3}
  POST /ask       {"text": "..."}   same path as typing in the composer and pressing Enter
"""

from __future__ import annotations

import ctypes as ct
import hmac
import io
import json
import os
import queue
import secrets
import threading
import tkinter as tk
from concurrent.futures import Future
from ctypes import wintypes as wt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ENDPOINT_FILE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AetherGameCompanion" / "control.json"


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# -- Tk side ------------------------------------------------------------------------------------------------------
def buttons(root):
    """Every button in the console, in widget order. `near` tells apart buttons that share a caption."""
    found = []

    def walk(widget):
        for child in widget.winfo_children():
            if isinstance(child, tk.Button):
                near = [str(s.cget("text")) for s in child.master.winfo_children() if isinstance(s, tk.Label)]
                found.append((child, " | ".join(t for t in near if t)[:120]))
            walk(child)

    walk(root)
    return found


def describe(root):
    return [
        {
            "index": i,
            "name": str(b.cget("text")),
            "enabled": str(b.cget("state")) != "disabled",
            "visible": bool(b.winfo_viewable()),
            "near": near,
        }
        for i, (b, near) in enumerate(buttons(root))
    ]


def press(root, name=None, index=None):
    listed = describe(root)
    if index is not None:
        hits = [b for b in listed if b["index"] == index and (name is None or b["name"].casefold() == name.casefold())]
    elif name:
        hits = [b for b in listed if b["name"].casefold() == name.casefold() and b["visible"]]
    else:
        raise Refused(400, "give a button name or index")
    if not hits:
        raise Refused(404, "no such button on screen")
    if len(hits) > 1:
        raise Refused(409, f"{len(hits)} buttons share that name; give an index")
    if not hits[0]["enabled"]:
        raise Refused(409, "button is disabled")
    button = buttons(root)[hits[0]["index"]][0]
    root.after(1, button.invoke)  # after the reply is queued: Exit destroys the window
    return {"pressed": hits[0]["name"], "index": hits[0]["index"]}


def capture(hwnd):
    """PNG of one window's client area, drawn by the window itself: works when covered or unfocused."""
    from PIL import Image

    user, gdi = ct.WinDLL("user32"), ct.WinDLL("gdi32")
    for fn, args, result in [
        (user.GetClientRect, (wt.HWND, ct.POINTER(wt.RECT)), wt.BOOL),
        (user.GetDC, (wt.HWND,), wt.HDC),
        (user.ReleaseDC, (wt.HWND, wt.HDC), ct.c_int),
        (user.PrintWindow, (wt.HWND, wt.HDC, wt.UINT), wt.BOOL),
        (gdi.CreateCompatibleDC, (wt.HDC,), wt.HDC),
        (gdi.CreateCompatibleBitmap, (wt.HDC, ct.c_int, ct.c_int), wt.HBITMAP),
        (gdi.SelectObject, (wt.HDC, wt.HGDIOBJ), wt.HGDIOBJ),
        (gdi.DeleteObject, (wt.HGDIOBJ,), wt.BOOL),
        (gdi.DeleteDC, (wt.HDC,), wt.BOOL),
        (gdi.GetDIBits, (wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ct.c_void_p, ct.c_void_p, wt.UINT), ct.c_int),
    ]:
        fn.argtypes, fn.restype = args, result
    rect = wt.RECT()
    if not user.GetClientRect(hwnd, ct.byref(rect)) or rect.right <= 0 or rect.bottom <= 0:
        raise Refused(409, "window has no visible area")
    width, height = rect.right, rect.bottom
    screen = user.GetDC(None)
    memory = gdi.CreateCompatibleDC(screen)
    bitmap = gdi.CreateCompatibleBitmap(screen, width, height)
    try:
        previous = gdi.SelectObject(memory, bitmap)
        drawn = user.PrintWindow(hwnd, memory, 1 | 2)  # client only, include DirectComposition content
        gdi.SelectObject(memory, previous)
        # BITMAPINFOHEADER: 32-bit, negative height = top-down rows
        header = (ct.c_int32 * 11)(40, width, -height, 1 | (32 << 16), 0, 0, 0, 0, 0, 0, 0)
        pixels = ct.create_string_buffer(width * height * 4)
        if not drawn or gdi.GetDIBits(memory, bitmap, 0, height, pixels, header, 0) != height:
            raise Refused(500, "window could not be captured")
    finally:
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(memory)
        user.ReleaseDC(None, screen)
    out = io.BytesIO()
    Image.frombuffer("RGB", (width, height), pixels.raw, "raw", "BGRX", 0, 1).save(out, "PNG")
    return out.getvalue()


def tail(path, count):
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines[-count:] if count > 0 else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            out.append({"unreadable": line[:200]})
    return out


# -- server -------------------------------------------------------------------------------------------------------
class ControlChannel:
    def __init__(self, root, state, events_path, windows, log=None, endpoint_file=ENDPOINT_FILE, ask=None):
        """state() -> dict and windows() -> {"console": hwnd, "game": hwnd|None} are called on the Tk thread.

        ask(text) -> reply is the composer path, also called on the Tk thread. It must not write controller output.
        """
        self.root, self.state, self.events_path, self.windows, self.log = root, state, events_path, windows, log
        self.ask = ask
        self.token = secrets.token_urlsafe(32)
        self.jobs: queue.Queue = queue.Queue()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.endpoint_file = Path(endpoint_file)
        self.endpoint_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.endpoint_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"port": self.port, "token": self.token, "pid": os.getpid()}), encoding="utf-8")
        os.replace(tmp, self.endpoint_file)  # inherits the profile folder's user-only permissions
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.closed = False
        self._drain()

    def _drain(self):
        if self.closed:
            return
        self.root.after(50, self._drain)  # rescheduled first, so a job that opens a dialog does not stop the queue
        while True:
            try:
                job, done = self.jobs.get_nowait()
            except queue.Empty:
                return
            if not done.set_running_or_notify_cancel():
                continue  # the caller gave up: do not act late
            try:
                done.set_result(job())
            except Exception as err:
                done.set_exception(err)

    def _on_tk(self, job):
        done: Future = Future()
        self.jobs.put((job, done))
        try:
            return done.result(timeout=5)
        except TimeoutError:
            if done.cancel():
                raise Refused(503, "console is busy; nothing was done") from None
            return done.result(timeout=5)

    def route(self, method, path, query, body):
        if method == "GET" and path == "/state":
            return self._on_tk(self.state)
        if method == "GET" and path == "/events":
            return tail(self.events_path, min(int(query.get("n", ["50"])[0]), 1000))
        if method == "GET" and path == "/buttons":
            return self._on_tk(lambda: describe(self.root))
        if method == "GET" and path == "/screenshot":
            which = query.get("target", ["console"])[0]

            def shot():
                hwnd = self.windows().get(which)
                if not hwnd:
                    raise Refused(409, f"no {which} window")
                return capture(hwnd)

            return self._on_tk(shot)
        if method == "POST" and path == "/press":
            name, index = body.get("name"), body.get("index")
            if not isinstance(name, (str, type(None))) or not isinstance(index, (int, type(None))):
                raise Refused(400, "name is text, index is a number")

            def do():
                result = press(self.root, name, index)
                if self.log:
                    self.log.append("control_press", button=result["pressed"])
                return result

            return self._on_tk(do)
        if method == "POST" and path == "/ask":
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                raise Refused(400, "text is required")
            text = text.strip()
            if self.ask is None:
                raise Refused(409, "the composer is not available")

            def deliver():
                reply = self.ask(text)
                reply = "" if reply is None else str(reply)
                if self.log:
                    self.log.append("control_ask", source="control_channel", text=text[:500], reply=reply[:500])
                return {"reply": reply, "source": "control_channel"}

            return self._on_tk(deliver)
        raise Refused(404, "unknown path")

    def _handler(self):
        channel = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def log_message(self, *_):
                pass

            def reply(self, status, payload):
                png = isinstance(payload, bytes)
                data = payload if png else json.dumps(payload, default=str).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "image/png" if png else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def serve(self):
                try:
                    # Read the body before judging the sender: closing on unread data resets the connection.
                    size = int(self.headers.get("Content-Length", 0))
                    if not 0 <= size <= 4096:
                        raise Refused(413, "body too large")
                    sent = self.rfile.read(size)
                    # A web page can reach loopback: refuse browsers (Origin) and rebound host names.
                    if self.headers.get("Host") != f"127.0.0.1:{channel.port}" or self.headers.get("Origin"):
                        raise Refused(403, "local clients only")
                    given = self.headers.get("Authorization", "").encode("latin-1", "replace")
                    if not hmac.compare_digest(given, f"Bearer {channel.token}".encode()):
                        raise Refused(401, "secret key required")
                    body = {}
                    if self.command == "POST":
                        body = json.loads(sent or b"{}")
                        if not isinstance(body, dict):
                            raise Refused(400, "body must be an object")
                    url = urlsplit(self.path)
                    self.reply(200, channel.route(self.command, url.path, parse_qs(url.query), body))
                except Refused as err:
                    self.reply(err.status, {"error": str(err)})
                except ValueError:
                    self.reply(400, {"error": "bad request"})
                except Exception as err:
                    self.reply(500, {"error": type(err).__name__})

            do_GET = do_POST = serve

        return Handler

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.server.shutdown()
        self.server.server_close()
        try:  # leave a newer console's endpoint alone
            if json.loads(self.endpoint_file.read_text(encoding="utf-8")).get("token") == self.token:
                self.endpoint_file.unlink()
        except (OSError, ValueError):
            pass
