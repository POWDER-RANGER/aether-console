"""Live keyboard and mouse graphic for the console's bottom panel.

Same job as ControllerOverlay: light what the player is pressing right now. Nothing here
sends input. The Governor still owns every output frame.
"""

import tkinter as tk

WIDTH, HEIGHT = 258, 168
IDLE, ACTIVE, LABEL = "#a8b5ba", "#ffad68", "#edf1f0"

# Compact clusters that match the keys games actually use.
ROWS = (
    ("ESC", "1", "2", "3", "4", "5"),
    ("TAB", "Q", "W", "E", "R", "T"),
    ("SHIFT", "A", "S", "D", "F", "G"),
    ("CTRL", "Z", "X", "C", "V", "SPACE"),
)


class KeyboardMouseOverlay:
    WIDTH, HEIGHT = WIDTH, HEIGHT

    def __init__(self, parent):
        self.CLEAR = parent["bg"]
        self.canvas = tk.Canvas(
            parent, width=self.WIDTH, height=self.HEIGHT, bg=self.CLEAR, highlightthickness=0, borderwidth=0
        )
        self.last = None

    def render(self, state):
        keys = getattr(state, "keys", frozenset())
        mouse = getattr(state, "mouse", frozenset())
        dx, dy = getattr(state, "dx", 0), getattr(state, "dy", 0)
        snapshot = (keys, mouse, dx, dy)
        if self.last == snapshot:
            return
        self.last = snapshot
        c = self.canvas
        c.delete("all")
        c.create_text(8, 10, text="KEYBOARD", fill=LABEL, anchor="w", font=("Segoe UI", 8, "bold"))
        for row, names in enumerate(ROWS):
            for col, name in enumerate(names):
                lit = name in keys or (name == "SPACE" and "SPACE" in keys)
                x0, y0 = 8 + col * 32, 22 + row * 22
                c.create_rectangle(
                    x0, y0, x0 + 28, y0 + 18, outline=ACTIVE if lit else IDLE, fill=ACTIVE if lit else self.CLEAR
                )
                c.create_text(
                    x0 + 14,
                    y0 + 9,
                    text=name[0] if name not in {"SPACE", "SHIFT", "CTRL", "TAB", "ESC"} else name[:2],
                    fill="#1a1a1a" if lit else LABEL,
                    font=("Segoe UI", 7, "bold"),
                )
        # Arrows and mouse sit on the right, the way the pad overlay keeps sticks apart from buttons.
        arrows = (("UP", 214, 28), ("LEFT", 196, 48), ("DOWN", 214, 48), ("RIGHT", 232, 48))
        for name, x, y in arrows:
            lit = name in keys
            c.create_rectangle(
                x, y, x + 16, y + 16, outline=ACTIVE if lit else IDLE, fill=ACTIVE if lit else self.CLEAR
            )
        c.create_text(214, 78, text="MOUSE", fill=LABEL, anchor="w", font=("Segoe UI", 8, "bold"))
        for i, name in enumerate(("LEFT", "MIDDLE", "RIGHT")):
            lit = name in mouse
            x0 = 196 + i * 18
            c.create_rectangle(
                x0, 90, x0 + 16, 118, outline=ACTIVE if lit else IDLE, fill=ACTIVE if lit else self.CLEAR
            )
        moved = abs(dx) + abs(dy) >= 4
        c.create_oval(210, 128, 234, 152, outline=ACTIVE if moved else IDLE, fill=ACTIVE if moved else self.CLEAR)
        if moved:
            c.create_line(222, 140, 222 + max(-10, min(10, dx)), 140 + max(-10, min(10, dy)), fill="#1a1a1a", width=2)
