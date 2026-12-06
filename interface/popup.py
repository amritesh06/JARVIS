"""Futuristic Tkinter popup. All widget access happens on the Tk thread.

Other threads talk to the popup only through the public methods below, which
enqueue commands; the Tk thread drains the queue from an ``after`` loop.
"""
from __future__ import annotations

import queue
import time
import tkinter as tk
from typing import Callable

from core.state import DEFAULT_STATUS, State
from interface import animations as anim
from utils.logger import get_logger

log = get_logger("popup")


class JarvisPopup:
    W, H = 400, 220
    ALPHA = 0.96

    def __init__(self, on_cancel: Callable[[], None] | None = None,
                 on_manual_activate: Callable[[], None] | None = None,
                 on_exit: Callable[[], None] | None = None) -> None:
        self._q: queue.Queue = queue.Queue()
        self._on_cancel = on_cancel
        self._on_manual = on_manual_activate
        self._on_exit = on_exit
        self._state = State.STANDBY
        self._status = DEFAULT_STATUS[State.STANDBY]
        self._transcript = ""
        self._level = 0.0
        self._visible = False
        self._drag = (0, 0)
        self._t0 = time.monotonic()

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=anim.BG)
        self.root.title("JARVIS")
        self._place_window()
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass

        self.canvas = tk.Canvas(self.root, width=self.W, height=self.H, bg=anim.BG, highlightthickness=0)
        self.canvas.pack()
        self._bind_events()
        self.root.protocol("WM_DELETE_WINDOW", self._escape)
        self.root.after(33, self._tick)

    # ---------- thread-safe public API ----------
    def show(self) -> None: self._q.put(("show",))
    def hide(self) -> None: self._q.put(("hide",))
    def quit(self) -> None: self._q.put(("quit",))

    def set_state(self, state: State, status: str | None = None) -> None:
        self._q.put(("state", state, status))

    def set_transcript(self, text: str) -> None:
        self._q.put(("transcript", text))

    def set_level(self, level: float) -> None:
        self._level = min(1.0, max(0.0, float(level)))  # atomic float write

    def run(self) -> None:
        self.root.mainloop()

    # ---------- Tk-thread internals ----------
    def _place_window(self) -> None:
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{self.W}x{self.H}+{(sw - self.W) // 2}+{sh - self.H - 90}")

    def _bind_events(self) -> None:
        self.root.bind("<Escape>", lambda e: self._escape())
        self.root.bind("<Control-space>", lambda e: self._manual())
        self.canvas.bind("<ButtonPress-1>", self._click)
        self.canvas.bind("<B1-Motion>", self._motion)

    def _escape(self) -> None:
        log.info("Popup dismissed by user")
        if self._on_cancel:
            try:
                self._on_cancel()
            except Exception:
                log.exception("on_cancel failed")
        self._do_hide()

    def _manual(self) -> None:
        if self._on_manual:
            self._on_manual()

    def _click(self, e) -> None:
        if e.y < 30 and e.x > self.W - 30:
            self._escape()
        elif e.y < 30 and e.x > self.W - 56:
            self._do_hide()  # minimise = hide popup, keep listening in background
        else:
            self._drag = (e.x, e.y)

    def _motion(self, e) -> None:
        if self._drag[1] < 30:
            x = self.root.winfo_x() + e.x - self._drag[0]
            y = self.root.winfo_y() + e.y - self._drag[1]
            self.root.geometry(f"+{x}+{y}")

    def _drain(self) -> None:
        try:
            while True:
                cmd = self._q.get_nowait()
                kind = cmd[0]
                if kind == "show":
                    self._do_show()
                elif kind == "hide":
                    self._do_hide()
                elif kind == "state":
                    self._state = cmd[1]
                    self._status = cmd[2] or DEFAULT_STATUS[cmd[1]]
                elif kind == "transcript":
                    self._transcript = cmd[1]
                elif kind == "quit":
                    self.root.destroy()
                    return
        except queue.Empty:
            pass

    def _do_show(self) -> None:
        if self._visible:
            return
        self._visible = True
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass
        self._fade(0.0, self.ALPHA, 0.12)

    def _do_hide(self) -> None:
        if not self._visible:
            return
        self._visible = False
        self._fade(self.ALPHA, 0.0, -0.16, then=self.root.withdraw)

    def _fade(self, a: float, end: float, step: float, then: Callable[[], None] | None = None) -> None:
        a += step
        done = (step > 0 and a >= end) or (step < 0 and a <= end)
        try:
            self.root.attributes("-alpha", end if done else a)
        except tk.TclError:
            done = True
        if done:
            if then:
                then()
        else:
            self.root.after(15, lambda: self._fade(a, end, step, then))

    def _tick(self) -> None:
        try:
            self._drain()
            if self._visible:
                self._draw()
        except tk.TclError:
            return  # window destroyed
        except Exception:
            log.exception("Popup draw error")
        try:
            self.root.after(33 if self._visible else 100, self._tick)
        except tk.TclError:
            pass

    def _draw(self) -> None:
        c, t = self.canvas, time.monotonic() - self._t0
        c.delete("all")
        anim.rounded_rect(c, 2, 2, self.W - 2, self.H - 2, 18, fill=anim.PANEL, outline=anim.EDGE, width=2)
        c.create_text(18, 16, text="J.A.R.V.I.S", anchor="w", fill=anim.CYAN, font=("Segoe UI Semibold", 10))
        c.create_text(self.W - 62, 15, text="\u2013", fill=anim.MUTED, font=("Segoe UI", 12))
        c.create_text(self.W - 18, 15, text="\u2715", fill=anim.MUTED, font=("Segoe UI", 10))
        c.create_line(14, 30, self.W - 14, 30, fill=anim.EDGE)

        anim.draw_ring(c, 78, 126, 52, t, self._level, self._state)

        mic_on = self._state is State.LISTENING
        c.create_oval(160, 46, 168, 54, fill=anim.STATE_COLOR[State.SPEAKING] if mic_on else anim.DIM, outline="")
        c.create_text(174, 50, text="MIC ACTIVE" if mic_on else "MIC IDLE", anchor="w", fill=anim.MUTED, font=("Segoe UI", 8))
        c.create_text(160, 76, text=self._status, anchor="w", fill=anim.TEXT, font=("Segoe UI Semibold", 12), width=225)
        anim.draw_waveform(c, 160, 100, self.W - 20, 140, t, self._level, self._state)
        shown = self._transcript if len(self._transcript) <= 90 else self._transcript[:87] + "..."
        c.create_text(160, 180, text=f"\u201c{shown}\u201d" if shown else "", anchor="w", fill=anim.MUTED,
                      font=("Segoe UI", 9, "italic"), width=225)
