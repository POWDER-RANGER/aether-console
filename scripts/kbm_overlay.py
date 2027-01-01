"""Live keyboard and mouse graphic for the console's bottom panel.

Same job as ControllerOverlay: light what the player is pressing right now. Nothing here
sends input. The Governor still owns every output frame.
"""

import tkinter as tk

WIDTH, HEIGHT = 392, 168
IDLE, ACTIVE, LABEL = "#a8b5ba", "#ffad68", "#edf1f0"
KEY = 15
GAP = 1

# Standard full keyboard, compact enough to sit beside the controller picture.
# Each key is (name, width in key units). A blank name is a spacer.
ROWS = (
    (
        ("ESC", 1),
        ("", 0.4),
        ("F1", 1),
        ("F2", 1),
        ("F3", 1),
        ("F4", 1),
        ("", 0.3),
        ("F5", 1),
        ("F6", 1),
        ("F7", 1),
        ("F8", 1),
        ("", 0.3),
        ("F9", 1),
        ("F10", 1),
        ("F11", 1),
        ("F12", 1),
    ),
    (
        ("GRAVE", 1),
        ("1", 1),
        ("2", 1),
        ("3", 1),
        ("4", 1),
        ("5", 1),
        ("6", 1),
        ("7", 1),
        ("8", 1),
        ("9", 1),
        ("0", 1),
        ("MINUS", 1),
        ("EQUALS", 1),
        ("BACKSPACE", 2),
    ),
    (
        ("TAB", 1.5),
        ("Q", 1),
        ("W", 1),
        ("E", 1),
        ("R", 1),
        ("T", 1),
        ("Y", 1),
        ("U", 1),
        ("I", 1),
        ("O", 1),
        ("P", 1),
        ("LBRACKET", 1),
        ("RBRACKET", 1),
        ("BACKSLASH", 1.5),
    ),
    (
        ("CAPS", 1.7),
        ("A", 1),
        ("S", 1),
        ("D", 1),
        ("F", 1),
        ("G", 1),
        ("H", 1),
        ("J", 1),
        ("K", 1),
        ("L", 1),
        ("SEMICOLON", 1),
        ("QUOTE", 1),
        ("ENTER", 2.3),
    ),
    (
        ("SHIFT", 2.2),
        ("Z", 1),
        ("X", 1),
        ("C", 1),
        ("V", 1),
        ("B", 1),
        ("N", 1),
        ("M", 1),
        ("COMMA", 1),
        ("PERIOD", 1),
        ("SLASH", 1),
        ("SHIFT", 2.8),
    ),
    (
        ("CTRL", 1.4),
        ("ALT", 1.2),
        ("SPACE", 6.2),
        ("ALT", 1.2),
        ("CTRL", 1.4),
        ("", 0.4),
        ("LEFT", 1),
        ("UP", 1),
        ("DOWN", 1),
        ("RIGHT", 1),
    ),
)
NUMPAD = (
    (("NUMLOCK", 1), ("NUMDIV", 1), ("NUMMUL", 1), ("NUMSUB", 1)),
    (("NUM7", 1), ("NUM8", 1), ("NUM9", 1), ("NUMADD", 1)),
    (("NUM4", 1), ("NUM5", 1), ("NUM6", 1), ("", 1)),
    (("NUM1", 1), ("NUM2", 1), ("NUM3", 1), ("NUMDOT", 1)),
    (("NUM0", 2), ("", 1), ("", 1)),
)
LABELS = {
    "GRAVE": "`",
    "MINUS": "-",
    "EQUALS": "=",
    "BACKSPACE": "Bk",
    "LBRACKET": "[",
    "RBRACKET": "]",
    "BACKSLASH": "\\",
    "CAPS": "Cap",
    "SEMICOLON": ";",
    "QUOTE": "'",
    "ENTER": "Ent",
    "SHIFT": "Sh",
    "COMMA": ",",
    "PERIOD": ".",
    "SLASH": "/",
    "CTRL": "Ct",
    "SPACE": "",
    "ESC": "Es",
    "TAB": "Tb",
    "NUMLOCK": "Nm",
    "NUMDIV": "/",
    "NUMMUL": "*",
    "NUMSUB": "-",
    "NUMADD": "+",
    "NUMDOT": ".",
    "LEFT": "<",
    "UP": "^",
    "DOWN": "v",
    "RIGHT": ">",
}


def _label(name):
    if name in LABELS:
        return LABELS[name]
    if name.startswith("NUM") and name[3:].isdigit():
        return name[3:]
    return name


class KeyboardMouseOverlay:
    WIDTH, HEIGHT = WIDTH, HEIGHT

    def __init__(self, parent):
        self.CLEAR = parent["bg"]
        self.canvas = tk.Canvas(
            parent, width=self.WIDTH, height=self.HEIGHT, bg=self.CLEAR, highlightthickness=0, borderwidth=0
        )
        self.last = None

    def _key(self, name, x, y, w, h, lit):
        c = self.canvas
        c.create_rectangle(x, y, x + w, y + h, outline=ACTIVE if lit else IDLE, fill=ACTIVE if lit else self.CLEAR)
        text = _label(name)
        if text and w >= 10:
            c.create_text(x + w / 2, y + h / 2, text=text, fill="#1a1a1a" if lit else LABEL, font=("Segoe UI", 6))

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
        c.create_text(4, 8, text="KEYBOARD", fill=LABEL, anchor="w", font=("Segoe UI", 7, "bold"))
        step = KEY + GAP
        for row, keys_in_row in enumerate(ROWS):
            x = 4
            y = 16 + row * step
            for name, units in keys_in_row:
                w = units * KEY + max(0, units - 1) * GAP
                if name:
                    self._key(name, x, y, w, KEY, name in keys)
                x += w + GAP
        pad_x = 292
        for row, keys_in_row in enumerate(NUMPAD):
            x = pad_x
            y = 16 + (row + 1) * step
            for name, units in keys_in_row:
                w = units * KEY + max(0, units - 1) * GAP
                if name:
                    self._key(name, x, y, w, KEY, name in keys)
                x += w + GAP
        c.create_text(356, 118, text="MOUSE", fill=LABEL, anchor="w", font=("Segoe UI", 7, "bold"))
        for i, name in enumerate(("LEFT", "MIDDLE", "RIGHT")):
            lit = name in mouse
            x0 = 356 + i * 12
            c.create_rectangle(
                x0, 128, x0 + 10, 148, outline=ACTIVE if lit else IDLE, fill=ACTIVE if lit else self.CLEAR
            )
        moved = abs(dx) + abs(dy) >= 4
        c.create_oval(360, 152, 376, 166, outline=ACTIVE if moved else IDLE, fill=ACTIVE if moved else self.CLEAR)
        if moved:
            c.create_line(368, 159, 368 + max(-6, min(6, dx)), 159 + max(-6, min(6, dy)), fill="#1a1a1a", width=2)
