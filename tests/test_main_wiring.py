"""Guards against main.py silently running without the real handler (Phase 3 echo)."""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _assistant_call():
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Assistant":
            return node
    raise AssertionError("main.py never constructs Assistant")


def test_main_passes_brain_as_handler():
    kws = {k.arg: k.value for k in _assistant_call().keywords}
    assert "handler" in kws, "Assistant() in main.py has no handler= (would fall back to echo)"
    assert getattr(kws["handler"], "id", "") == "brain"


def test_main_builds_brain_with_registry():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "Brain(" in src and "build_default_registry()" in src


def test_echo_handler_is_not_default_in_main_path():
    import inspect
    from core.assistant import Assistant
    assert "echo_handler" in inspect.signature(Assistant.__init__).parameters["handler"].default.__name__
