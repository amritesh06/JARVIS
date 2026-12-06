"""Animation maths (pure, testable) and Canvas drawing helpers."""
from __future__ import annotations

import math

from core.state import State

BG = "#050a14"
PANEL = "#0a1528"
EDGE = "#12365e"
CYAN = "#00e5ff"
BLUE = "#2a7fff"
DIM = "#16314f"
TEXT = "#d7ecff"
MUTED = "#6f8fb3"

STATE_COLOR = {
    State.STANDBY: DIM,
    State.ACTIVATING: BLUE,
    State.LISTENING: CYAN,
    State.THINKING: BLUE,
    State.EXECUTING: "#ffb300",
    State.SPEAKING: "#40ffb0",
}


def bar_heights(t: float, n: int, level: float, state: State) -> list[float]:
    """Return n bar heights in 0..1 for the waveform at time t (seconds)."""
    level = min(1.0, max(0.0, level))
    out = []
    for i in range(n):
        phase = i / max(1, n - 1)
        if state is State.LISTENING:
            amp = 0.12 + 0.88 * level
            v = abs(math.sin(t * 7 + i * 0.9) * 0.6 + math.sin(t * 3.1 + i * 1.7) * 0.4)
            h = 0.08 + amp * v
        elif state is State.SPEAKING:
            v = abs(math.sin(t * 6 + i * 0.7) * 0.7 + math.sin(t * 2.3 + i * 1.3) * 0.3)
            h = 0.1 + 0.8 * v
        elif state in (State.THINKING, State.EXECUTING):
            pos = (t * 1.4) % 1.0
            d = min(abs(phase - pos), 1 - abs(phase - pos))
            h = 0.08 + 0.8 * math.exp(-(d * 7) ** 2)
        else:
            h = 0.06 + 0.04 * math.sin(t * 2 + i)
        out.append(min(1.0, max(0.03, h)))
    return out


def ring_arcs(t: float, state: State) -> list[tuple[float, float, float]]:
    """Return (start_deg, extent_deg, radius_scale) for the rotating rings."""
    speed = {State.THINKING: 3.0, State.EXECUTING: 2.0, State.ACTIVATING: 4.0}.get(state, 1.0)
    return [
        ((t * 90 * speed) % 360, 110, 1.00),
        ((-t * 140 * speed) % 360, 70, 0.84),
        ((t * 200 * speed + 120) % 360, 45, 0.68),
    ]


def pulse_radius(t: float, level: float, state: State) -> float:
    """Core orb radius scale (0.2..0.5)."""
    base = 0.30
    if state is State.LISTENING:
        return base + 0.18 * min(1.0, level) + 0.02 * math.sin(t * 8)
    if state is State.SPEAKING:
        return base + 0.08 * abs(math.sin(t * 6))
    return base + 0.03 * math.sin(t * 2.5)


def rounded_rect(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


def draw_ring(canvas, cx, cy, radius, t, level, state: State) -> None:
    color = STATE_COLOR[state]
    canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, outline=DIM, width=1, tags="anim")
    for start, extent, scale in ring_arcs(t, state):
        r = radius * scale
        canvas.create_arc(cx - r, cy - r, cx + r, cy + r, start=start, extent=extent,
                          style="arc", outline=color, width=3, tags="anim")
    orb = radius * pulse_radius(t, level, state)
    canvas.create_oval(cx - orb, cy - orb, cx + orb, cy + orb, fill=color, outline="", tags="anim")
    canvas.create_oval(cx - orb * 0.5, cy - orb * 0.5, cx + orb * 0.5, cy + orb * 0.5, fill=TEXT, outline="", tags="anim")


def draw_waveform(canvas, x1, y1, x2, y2, t, level, state: State, bars: int = 24) -> None:
    color = STATE_COLOR[state]
    heights = bar_heights(t, bars, level, state)
    step = (x2 - x1) / bars
    mid = (y1 + y2) / 2
    half = (y2 - y1) / 2
    for i, h in enumerate(heights):
        x = x1 + i * step + step / 2
        canvas.create_line(x, mid - half * h, x, mid + half * h, fill=color, width=max(2, int(step * 0.55)),
                           capstyle="round", tags="anim")
