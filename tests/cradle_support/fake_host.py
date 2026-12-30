"""Stands in for cradle_host.py: speaks the same protocol, holds each answer until the console asks again or cancels.

FAKE_CRADLE: normal | unblocked (ready without the block) | broken (cannot start) | late (answers after a cancel)
| failing (each step fails)
"""

import json
import os
import sys

mode = os.environ.get("FAKE_CRADLE", "normal")


def say(**message):
    print(json.dumps(message), flush=True)


def move(step, name):
    say(type="move", id=step["id"], move=name, progress="same", see=json.dumps([step["fresh"], step["goal"]]),
        ms={}, dino="off")  # fmt: skip


hello = json.loads(sys.stdin.readline())
if mode == "broken":
    say(type="failed", error="Cradle's environment is missing dill")
    sys.exit(1)
say(type="ready", blocked=[] if mode == "unblocked" else ["key_down"], embedding=768, dino="off")
held = None
for line in sys.stdin:
    message = json.loads(line)
    if message["type"] == "step":
        say(type="stage", id=message["id"], name="gather")
        if mode == "late":
            held = message
        elif mode == "failing":
            say(type="error", id=message["id"], error="no answer from the model server")
        else:
            move(message, "forward")
    elif message["type"] == "cancel" and held:
        move(held, "forward")
        held, mode = None, "normal"
