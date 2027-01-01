"""Live controller graphic for the console's bottom panel."""

import tkinter as tk
from pathlib import Path

from aether.control.adapters import DryRunAdapter
from aether.control.intent import GamepadFrame


class ObservedOutput:
    """Record a frame only after the actual output adapter accepts it."""

    def __init__(self, adapter):
        self.adapter = adapter
        self.frame = GamepadFrame.neutral()
        self.available = True
        self.turn = None  # a pad_turn.PadTurn while the AI plays
        self.process = 0

    def __getattr__(self, name):
        return getattr(self.adapter, name)

    def apply(self, frame):
        try:
            self.adapter.apply(frame)
        except Exception:
            self.available = False
            self.frame = GamepadFrame.neutral()
            raise
        self.frame = frame
        self.available = True
        if self.turn:
            self.turn.ai(frame, self.process)

    def lend(self, turn, process):
        """From the next frame on, the game in this process reads this pad and not the player's (see pad_turn.py)."""
        self.turn, self.process = turn, process

    def give_back(self):
        """The game reads the player again at once, whether or not this pad stays plugged in."""
        turn, self.turn = self.turn, None
        if turn:
            turn.player()

    @property
    def heard(self):
        """The game itself has just read this pad, as far as the DLL beside it reports."""
        return bool(self.turn and self.turn.heard(self.process))

    @property
    def plugged(self):
        return not isinstance(self.adapter, DryRunAdapter)

    def unplug(self):
        """Take the virtual pad off the PC. close() alone leaves it listed, ahead of the player's own controller."""
        try:
            self.close()
        finally:
            self.give_back()
            self.adapter = DryRunAdapter(keep=1)  # dropping the last reference is what removes the pad

    def close(self):
        try:
            self.adapter.close()
        finally:
            self.frame = GamepadFrame.neutral()
            self.available = False


class ControllerOverlay:
    WIDTH, HEIGHT = 258, 168
    IDLE, ACTIVE, LABEL = "#a8b5ba", "#ffad68", "#edf1f0"

    def __init__(self, parent, layout="dualsense"):
        """A canvas inside the console's own panel, so it never covers the game."""
        self.layout = layout
        self.CLEAR = parent["bg"]
        self.canvas = tk.Canvas(
            parent, width=self.WIDTH, height=self.HEIGHT, bg=self.CLEAR, highlightthickness=0, borderwidth=0
        )
        self.dualsense_art = None
        try:
            from PIL import Image, ImageFilter, ImageTk

            with Image.open(Path(__file__).with_name("dualsense-pr-outline.png")) as source:
                art = source.convert("RGBA")
                # Thicken the thin outline before shrinking it, so the lines stay solid.
                art.putalpha(art.getchannel("A").filter(ImageFilter.MaxFilter(5)))
                art.thumbnail((self.WIDTH, self.HEIGHT - 4), Image.Resampling.LANCZOS)
                self.dualsense_art = ImageTk.PhotoImage(art, master=self.canvas)
        except (ImportError, OSError, tk.TclError):
            pass
        self.last = None
        self.trace = []

    def render(self, frame, label, touch=None, pressed=False):
        if touch:
            self.trace.append(touch)
            self.trace = self.trace[-24:]
        elif self.trace:
            self.trace = self.trace[1:]
        snapshot = (frame, label, touch, pressed, tuple(self.trace[-3:]))
        if self.last == snapshot and not self.trace:
            return
        self.last = snapshot
        c = self.canvas
        c.delete("all")
        if self.layout == "dualsense" and self.dualsense_art is not None:
            self.draw_dualsense_art(frame, label)
            self.draw_touch(touch, pressed)
            return
        # The transparent cutouts leave the real game visible. A continuous
        # thin shell and split grips match the DualSense design reference.
        dualsense = (
            7,
            79,
            9,
            66,
            13,
            44,
            18,
            31,
            24,
            23,
            29,
            21,
            45,
            20,
            57,
            23,
            63,
            25,
            109,
            25,
            115,
            23,
            127,
            20,
            143,
            21,
            148,
            23,
            154,
            31,
            159,
            44,
            163,
            66,
            165,
            79,
            160,
            89,
            154,
            92,
            148,
            88,
            142,
            79,
            135,
            70,
            129,
            66,
            123,
            68,
            113,
            75,
            101,
            75,
            71,
            75,
            59,
            75,
            49,
            68,
            43,
            66,
            37,
            70,
            30,
            79,
            24,
            88,
            18,
            92,
            12,
            89,
            7,
            79,
        )
        xbox = (
            8,
            74,
            10,
            55,
            15,
            36,
            24,
            20,
            39,
            16,
            53,
            19,
            68,
            23,
            104,
            23,
            119,
            19,
            133,
            16,
            148,
            20,
            157,
            36,
            162,
            55,
            164,
            74,
            157,
            87,
            150,
            91,
            143,
            86,
            137,
            78,
            127,
            72,
            111,
            71,
            61,
            71,
            45,
            72,
            35,
            78,
            29,
            86,
            22,
            91,
            15,
            87,
            8,
            74,
        )
        generic = (
            9,
            72,
            9,
            51,
            13,
            32,
            23,
            22,
            36,
            20,
            136,
            20,
            149,
            22,
            159,
            32,
            163,
            51,
            163,
            72,
            157,
            84,
            146,
            88,
            135,
            79,
            124,
            70,
            48,
            70,
            37,
            79,
            26,
            88,
            15,
            84,
            9,
            72,
        )
        is_xbox = self.layout == "xbox"
        is_dualsense = self.layout == "dualsense"
        shell = dualsense if is_dualsense else xbox if is_xbox else generic
        c.create_line(*shell, smooth="bezier", splinesteps=16, fill=self.LABEL, width=1)
        if is_dualsense:
            for points in [
                (25, 24, 19, 38, 20, 54, 34, 66, 31, 74, 22, 87),
                (147, 24, 153, 38, 152, 54, 138, 66, 141, 74, 150, 87),
                (60, 27, 57, 38, 62, 47, 70, 48, 102, 48, 110, 47, 115, 38, 112, 27),
            ]:
                c.create_line(*points, smooth=True, fill=self.IDLE, width=1)
            c.create_line(62, 28, 110, 28, fill=self.IDLE, width=1)
            c.create_line(78, 53, 94, 53, fill="#738084", width=1)
        # Every shape uses the same brand mark. The surrounding badge is layout-specific.
        badge_y = 36 if is_xbox else 62 if is_dualsense else 44
        radius = 10 if is_xbox else 8
        c.create_oval(
            86 - radius,
            badge_y - radius,
            86 + radius,
            badge_y + radius,
            outline=self.ACTIVE if "GUIDE" in frame.buttons else self.IDLE,
            tags=("center_badge",),
        )
        c.create_text(
            86, badge_y, text="PR", fill=self.LABEL, font=("Segoe UI", 7, "bold italic"), tags=("center_mark",)
        )
        face = ("△", "○", "×", "□") if is_dualsense else ("Y", "B", "A", "X") if is_xbox else ("", "", "", "")
        dpad_x, dpad_y = (60, 60) if is_xbox else (37, 45)
        buttons = [
            ("NORTH", 135, 35, face[0]),
            ("EAST", 147, 45, face[1]),
            ("SOUTH", 135, 55, face[2]),
            ("WEST", 123, 45, face[3]),
            ("DPAD_UP", dpad_x, dpad_y - 10, "↑"),
            ("DPAD_RIGHT", dpad_x + 12, dpad_y, "→"),
            ("DPAD_DOWN", dpad_x, dpad_y + 10, "↓"),
            ("DPAD_LEFT", dpad_x - 12, dpad_y, "←"),
        ]
        for button, x, y, glyph in buttons:
            lit = button in frame.buttons
            edge = self.ACTIVE if lit else self.IDLE
            fill = self.ACTIVE if lit else self.CLEAR
            if lit:
                c.create_oval(x - 8, y - 8, x + 8, y + 8, outline="#a7623f", width=2)
            if button.startswith("DPAD"):
                c.create_polygon(
                    x - 5,
                    y - 4,
                    x - 3,
                    y - 6,
                    x + 3,
                    y - 6,
                    x + 5,
                    y - 4,
                    x + 5,
                    y + 3,
                    x,
                    y + 6,
                    x - 5,
                    y + 3,
                    outline=edge,
                    fill=fill,
                )
            else:
                c.create_oval(x - 6, y - 6, x + 6, y + 6, outline=edge, fill=fill)
            c.create_text(x, y, text=glyph, fill=self.CLEAR if lit else self.LABEL, font=("Segoe UI", 6))
        for x, y, dx, dy, pressed in [
            (35 if is_xbox else 62, 40 if is_xbox else 59, frame.lx, frame.ly, "LEFT_THUMB"),
            (110, 59, frame.rx, frame.ry, "RIGHT_THUMB"),
        ]:
            c.create_oval(x - 11, y - 11, x + 11, y + 11, outline=self.IDLE)
            c.create_oval(x - 8, y - 8, x + 8, y + 8, outline="#738084")
            xx, yy = x + dx * 5, y - dy * 5
            hot = abs(dx) + abs(dy) > 0.05 or pressed in frame.buttons
            if hot:
                c.create_oval(xx - 6, yy - 6, xx + 6, yy + 6, outline="#a7623f", width=2)
            c.create_oval(
                xx - 4,
                yy - 4,
                xx + 4,
                yy + 4,
                outline=self.ACTIVE if hot else self.IDLE,
                fill=self.ACTIVE if hot else self.CLEAR,
            )
        for x1, x2, val, button, side in [
            (23, 53, frame.lt, "LEFT_SHOULDER", "left"),
            (119, 149, frame.rt, "RIGHT_SHOULDER", "right"),
        ]:
            hot = button in frame.buttons
            trigger = val > 0.05
            if trigger:
                c.create_line(x1, 13, x2, 13, fill="#a7623f", width=4)
            c.create_line(
                x1,
                13,
                x2,
                13,
                fill=self.ACTIVE if trigger else self.IDLE,
                width=2 if trigger else 1,
                tags=(side + "_trigger",),
            )
            c.create_line(
                x1,
                22,
                x1 + 3,
                17,
                x2 - 3,
                17,
                x2,
                21,
                smooth=True,
                fill=self.ACTIVE if hot else self.IDLE,
                width=2 if hot else 1,
                tags=(side + "_bumper",),
            )
        if label:
            c.create_text(86, 98, text=label, fill=self.LABEL, font=("Segoe UI", 7, "bold"))
        c.scale("all", 0, 0, self.WIDTH / 172, self.HEIGHT / 104)

    def draw_dualsense_art(self, frame, label):
        c = self.canvas
        w, h = self.dualsense_art.width(), self.dualsense_art.height()
        left = (self.WIDTH - w) / 2
        c.create_image(left, 0, anchor="nw", image=self.dualsense_art)

        def light(tag, x, y, radius=6, filled=True):
            x, y = left + w * x, h * y
            c.create_oval(
                x - radius - 2, y - radius - 2, x + radius + 2, y + radius + 2, outline="#aa673f", width=2, tags=(tag,)
            )
            style = {"fill": self.ACTIVE} if filled else {}
            c.create_oval(
                x - radius, y - radius, x + radius, y + radius, outline=self.ACTIVE, width=1, tags=(tag,), **style
            )

        anchors = {
            "NORTH": (0.802, 0.230),
            "EAST": (0.867, 0.326),
            "SOUTH": (0.802, 0.421),
            "WEST": (0.736, 0.327),
            "DPAD_UP": (0.203, 0.254),
            "DPAD_RIGHT": (0.250, 0.325),
            "DPAD_DOWN": (0.203, 0.397),
            "DPAD_LEFT": (0.153, 0.325),
            "BACK": (0.279, 0.176),
            "START": (0.722, 0.176),
            "GUIDE": (0.500, 0.529),
        }
        for name, (x, y) in anchors.items():
            if name in frame.buttons:
                light(name, x, y)
        for x, dx, dy, name in [(0.349, frame.lx, frame.ly, "LEFT_THUMB"), (0.650, frame.rx, frame.ry, "RIGHT_THUMB")]:
            if abs(dx) + abs(dy) > 0.05 or name in frame.buttons:
                light(name, x + dx * 0.034, 0.515 - dy * 0.044, 5, filled=True)
        for x, side, trigger, bumper in [
            (0.203, "left", frame.lt, "LEFT_SHOULDER"),
            (0.793, "right", frame.rt, "RIGHT_SHOULDER"),
        ]:
            if trigger > 0.05:
                light(side + "_trigger", x, 0.076, 3)
            if bumper in frame.buttons:
                light(side + "_bumper", x, 0.109, 4)
        if label:
            c.create_text(self.WIDTH / 2, self.HEIGHT - 6, text=label, fill=self.LABEL, font=("Segoe UI", 7, "bold"))

    def draw_touch(self, point, pressed=False):
        """Finger and trace on the touchpad of the DualSense picture. 1920 x 1080 maps onto that pad."""
        if self.dualsense_art is None:
            return
        w, h = self.dualsense_art.width(), self.dualsense_art.height()
        left = (self.WIDTH - w) / 2
        # The outline's touchpad sits above the PR mark, between the sticks.
        x0, y0, x1, y1 = left + w * 0.355, h * 0.10, left + w * 0.645, h * 0.40

        def at(sample):
            if not sample:
                return None
            return x0 + sample[0] / 1919 * (x1 - x0), y0 + sample[1] / 1079 * (y1 - y0)

        drawn = [at(sample) for sample in self.trace]
        for start, end in zip(drawn, drawn[1:]):
            if start and end:
                self.canvas.create_line(*start, *end, fill="#d9a9ad", width=2)
        here = at(point)
        if here:
            r = 5 if pressed else 3
            self.canvas.create_oval(
                here[0] - r, here[1] - r, here[0] + r, here[1] + r, fill=self.ACTIVE, outline=self.LABEL
            )
