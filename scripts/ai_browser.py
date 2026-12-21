"""The console's own browser: Edge with a separate profile, driven over the DevTools protocol (standard library only).

Layering: the AI's input goes in through DevTools, the player's input comes from Windows. The two never share a path,
so any real mouse or key press on the browser can mean "the player takes over" (call take_over). Every AI action is
refused unless the player has handed the browser over.

The debugging port listens on this PC only, but any local program can use it while the browser is open, so the
profile is the console's own and never holds the player's everyday sign-ins.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

EDGE = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe"


class Socket:
    """Just enough of a WebSocket client for a local DevTools endpoint."""

    def __init__(self, url, timeout=15):
        u = urlsplit(url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            f"GET {u.path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        self.file = self.sock.makefile("rb")
        if b" 101 " not in self.file.readline():
            raise OSError("The browser refused the DevTools connection")
        while self.file.readline() not in (b"\r\n", b""):
            pass

    def _read(self, count):
        data = self.file.read(count)
        if len(data) != count:
            raise OSError("The browser closed the DevTools connection")
        return data

    def _send(self, opcode, payload):
        size, mask = len(payload), os.urandom(4)
        head = bytes([0x80 | opcode])
        if size < 126:
            head += bytes([0x80 | size])
        elif size < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", size)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", size)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send(self, text):
        self._send(1, text.encode())

    def receive(self):
        message = b""
        while True:
            first, second = self._read(2)
            size = second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self._read(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._read(8))[0]
            payload, opcode = self._read(size), first & 0x0F
            if opcode == 8:
                raise OSError("The browser closed the DevTools connection")
            if opcode == 9:
                self._send(10, payload)
                continue
            if opcode in (0, 1, 2):
                message += payload
                if first & 0x80:
                    return message.decode()

    def close(self):
        self.sock.close()


class Browser:
    def __init__(self, profile: Path, headless=False, on_owner=None):
        self.owner, self.on_owner = "player", on_owner
        profile.mkdir(parents=True, exist_ok=True)
        port_file = profile / "DevToolsActivePort"
        port_file.unlink(missing_ok=True)
        args = [str(EDGE), f"--user-data-dir={profile}", "--remote-debugging-port=0", "--no-first-run",
                "--no-default-browser-check", "--app=about:blank"]  # fmt: skip
        self.process = subprocess.Popen(args + (["--headless=new"] if headless else []))
        self.ws, self.serial = None, 0
        try:
            self._connect(port_file)
        except OSError:
            self.close()
            raise

    def _connect(self, port_file, wait=15):
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            try:
                port = int(port_file.read_text().split()[0])
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as reply:
                    pages = [p for p in json.load(reply) if p.get("type") == "page"]
                if pages:
                    self.ws = Socket(pages[0]["webSocketDebuggerUrl"])
                    return
            except (OSError, ValueError, IndexError):
                pass
            time.sleep(0.2)
        raise OSError("The browser did not open its DevTools port")

    def _call(self, method, **params):
        self.serial += 1
        self.ws.send(json.dumps({"id": self.serial, "method": method, "params": params}))
        while True:
            reply = json.loads(self.ws.receive())
            if reply.get("id") == self.serial:
                if "error" in reply:
                    raise OSError(reply["error"].get("message", "DevTools error"))
                return reply.get("result", {})

    # -- who is driving ---------------------------------------------------

    def _set_owner(self, owner):
        if owner != self.owner:
            self.owner = owner
            if self.on_owner:
                self.on_owner(owner)

    def hand_to_ai(self):
        self._set_owner("ai")

    def take_over(self):
        self._set_owner("player")

    def _ai(self, method, **params):
        if self.owner != "ai":  # checked before every single action, so a takeover stops the next one
            raise PermissionError("The player has the browser")
        return self._call(method, **params)

    # -- what the AI can do -----------------------------------------------

    def read(self, expression="document.body.innerText"):
        """Looking never changes anything, so it is allowed whoever is driving."""
        return self._call("Runtime.evaluate", expression=expression, returnByValue=True)["result"].get("value")

    def goto(self, url):
        if urlsplit(url).scheme not in ("http", "https", "data", "about"):
            raise PermissionError("The AI may only open web pages")
        self._ai("Page.navigate", url=url)

    def click(self, x, y):
        for kind in ("mousePressed", "mouseReleased"):
            self._ai("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def type(self, text):
        self._ai("Input.insertText", text=text)

    def close(self):
        if self.ws:
            try:
                self._call("Browser.close")
            except OSError:
                pass
            self.ws.close()
            self.ws = None
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
