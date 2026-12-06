import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.state import State
from interface import animations as a


def test_bar_heights_bounded_for_all_states():
    for s in State:
        for t in (0, 0.37, 5.1):
            hs = a.bar_heights(t, 24, 0.8, s)
            assert len(hs) == 24 and all(0.0 < h <= 1.0 for h in hs)


def test_listening_louder_with_level():
    quiet = sum(a.bar_heights(1.0, 24, 0.0, State.LISTENING))
    loud = sum(a.bar_heights(1.0, 24, 1.0, State.LISTENING))
    assert loud > quiet


def test_ring_arcs():
    arcs = a.ring_arcs(2.0, State.THINKING)
    assert len(arcs) == 3 and all(0 <= s < 360 for s, _, _ in arcs)
