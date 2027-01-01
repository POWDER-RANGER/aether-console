"""Live DualSense touchpad graphic: finger dot, fading trace, and handover corner.

Same family as the controller and keyboard overlays. It shows where the touchpad is pointing.
It does not move the cursor and does not send game input.
"""

import tkinter as tk

WIDTH, HEIGHT = 258, 168
IDLE, ACTIVE, LABEL, TRACE = "#a8b5ba", "#ffad68", "#edf1f0", "#d9a9ad"
PAD = (18, 28, 240, 148)  # drawing of the 1920 x 1080 touch surface
TRACE_LEN = 24


def pad_xy(point):
    x0, y0, x1, y1 = PAD
    if not point:
        return None
    x = x0 + (point[0] / 1919) * (x1 - x0)
    y = y0 + (point[1] / 1079) * (y1 - y0)
    return x, y


class TouchpadOverlay:
    WIDTH, HEIGHT = WIDTH, HEIGHT

    def __init__(self, parent):
        self.CLEAR = parent["bg"]
        self.canvas = tk.Canvas(
            parent, width=self.WIDTH, height=self.HEIGHT, bg=self.CLEAR, highlightthickness=0, borderwidth=0
        )
        self.trace = []
        self.last = None

    def render(self, point, pressed=False, driving=False):
        snapshot = (point, pressed, driving, tuple(self.trace[-3:]))
        if point:
            self.trace.append(point)
            self.trace = self.trace[-TRACE_LEN:]
        elif self.trace:
            self.trace = self.trace[1:]
        if self.last == snapshot and not self.trace:
            return
        self.last = snapshot
        c = self.canvas
        c.delete("all")
        c.create_text(8, 12, text="TOUCHPAD", fill=LABEL, anchor="w", font=("Segoe UI", 8, "bold"))
        x0, y0, x1, y1 = PAD
        c.create_rectangle(x0, y0, x1, y1, outline=ACTIVE if driving else IDLE, width=2)
        # Top-right handover corner, the same region ai_gesture uses.
        cx = x0 + (1280 / 1919) * (x1 - x0)
        cy = y0 + (540 / 1079) * (y1 - y0)
        c.create_rectangle(cx, y0, x1, cy, outline=TRACE)
        drawn = [pad_xy(item) for item in self.trace]
        for start, end in zip(drawn, drawn[1:]):
            if start and end:
                c.create_line(*start, *end, fill=TRACE, width=2)
        here = pad_xy(point)
        if here:
            r = 7 if pressed else 5
            c.create_oval(here[0] - r, here[1] - r, here[0] + r, here[1] + r, fill=ACTIVE, outline=LABEL, width=2)
            # Highlighted pointer, so the finger is as visible as the MSI mouse.
            c.create_polygon(
                here[0], here[1], here[0] + 12, here[1] + 4, here[0] + 4, here[1] + 12, fill=ACTIVE, outline=LABEL
            )
