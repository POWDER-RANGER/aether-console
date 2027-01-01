"""Small movable PR-REX companion badge. Original drawing, docked off the console tools.

The badge is a Tk canvas so it needs no image library. Drag it to move it. It starts in the
top-left corner under the header, away from the button row.
"""

import tkinter as tk

SIZE = 72
INK, PANEL, LINE, ACCENT, LIGHT, FOCUS = "#150809", "#2a1317", "#4a2a30", "#d9a9ad", "#e9e3d9", "#f2c230"


class PrrexAvatar:
    def __init__(self, root):
        self.root = root
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.configure(bg=INK)
        self.win.attributes("-topmost", True)
        self.canvas = tk.Canvas(
            self.win, width=SIZE, height=SIZE, bg=INK, highlightthickness=1, highlightbackground=LINE
        )
        self.canvas.pack()
        self._draw()
        self._drag = None
        self.canvas.bind("<ButtonPress-1>", self._start)
        self.canvas.bind("<B1-Motion>", self._move)
        root.update_idletasks()
        x = root.winfo_rootx() + 8
        y = root.winfo_rooty() + 36
        self.win.geometry(f"{SIZE}x{SIZE}+{x}+{y}")

    def _draw(self):
        c = self.canvas
        c.create_rectangle(1, 1, SIZE - 1, SIZE - 1, outline=LINE, fill=INK)
        c.create_polygon(22, 44, 16, 60, 22, 62, 28, 46, fill=PANEL, outline=ACCENT)
        c.create_polygon(50, 44, 56, 60, 50, 62, 44, 46, fill=PANEL, outline=ACCENT)
        c.create_rectangle(14, 60, 24, 64, fill=PANEL, outline=ACCENT)
        c.create_rectangle(48, 60, 58, 64, fill=PANEL, outline=ACCENT)
        c.create_polygon(18, 26, 54, 26, 60, 40, 52, 50, 20, 50, 12, 40, fill=PANEL, outline=ACCENT, width=2)
        c.create_rectangle(26, 32, 46, 42, outline=FOCUS)
        c.create_oval(33, 34, 39, 40, fill=FOCUS, outline="")
        c.create_text(36, 48, text="PR-REX", fill=ACCENT, font=("Segoe UI", 6, "bold"))
        c.create_text(36, 16, text="PR-REX", fill=LIGHT, font=("Segoe UI", 7, "bold"))

    def _start(self, event):
        self._drag = event.x_root - self.win.winfo_x(), event.y_root - self.win.winfo_y()

    def _move(self, event):
        if not self._drag:
            return
        x = event.x_root - self._drag[0]
        y = event.y_root - self._drag[1]
        self.win.geometry(f"+{x}+{y}")

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
