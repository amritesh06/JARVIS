import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.tool_registry import SchemaError, Tool, ToolRegistry, ToolResult, validate_args
from utils.validators import ValidationError

STR = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}


def _reg(**kw):
    r, calls = ToolRegistry(), []
    r.register(Tool("make_folder", "Create a folder.", dict(STR), lambda name: calls.append(name) or f"Created {name}."))
    r.register(Tool("erase", "Delete a file.", dict(STR), lambda name: calls.append(("erase", name)) or "Deleted.",
                    destructive=True, confirm=lambda a: f"Delete {a['name']}?"))
    return r, calls


def test_schemas_shape():
    r, _ = _reg()
    s = r.schemas()
    assert s[0]["type"] == "function" and s[0]["function"]["name"] == "make_folder"
    assert s[0]["function"]["parameters"]["additionalProperties"] is False


def test_valid_call_runs():
    r, calls = _reg()
    res = r.execute("make_folder", {"name": "AI Projects"})
    assert res.ok and res.message == "Created AI Projects." and calls == ["AI Projects"]


def test_unknown_tool_rejected():
    r, calls = _reg()
    res = r.execute("format_disk", {})
    assert not res.ok and calls == []


def test_bad_arguments_rejected_without_running():
    r, calls = _reg()
    for bad in ({}, {"name": ""}, {"name": 5}, {"name": "x", "extra": 1}, "not a dict", {"name": "a" * 600}, {"name": "a\x00"}):
        assert not r.execute("make_folder", bad).ok, bad
    assert calls == []


def test_destructive_needs_confirmation_and_model_cannot_self_confirm():
    r, calls = _reg()
    res = r.execute("erase", {"name": "old.txt"})
    assert res.needs_confirmation and res.message == "Delete old.txt?" and calls == []
    res = r.execute("erase", {"name": "old.txt", "confirmed": True})  # smuggled argument
    assert not res.ok and calls == []
    res = r.execute("erase", {"name": "old.txt"}, confirmed=True)  # only the app can do this
    assert res.ok and calls == [("erase", "old.txt")]


def test_exception_mapping_never_leaks_details():
    r = ToolRegistry()
    def boom(): raise RuntimeError("secret path C:\\Users\\x")
    def perm(): raise PermissionError("denied")
    def nf(): raise FileNotFoundError("x")
    def val(): raise ValidationError("That name is reserved by Windows.")
    for n, f in (("boom", boom), ("perm", perm), ("nf", nf), ("val", val)):
        r.register(Tool(n, "t", {}, f))
    assert "secret" not in r.execute("boom", {}).message
    assert "permission" in r.execute("perm", {}).message
    assert "couldn't find" in r.execute("nf", {}).message
    assert r.execute("val", {}).message == "That name is reserved by Windows."
    assert not any(r.execute(n, {}).ok for n in ("boom", "perm", "nf", "val"))


def test_tool_result_passthrough():
    r = ToolRegistry()
    r.register(Tool("t", "t", {}, lambda: ToolResult(False, "No luck.")))
    res = r.execute("t", {})
    assert not res.ok and res.message == "No luck."


def test_types_enum_ranges_and_coercion():
    schema = {"type": "object", "properties": {
        "level": {"type": "integer", "minimum": 0, "maximum": 100},
        "mode": {"type": "string", "enum": ["up", "down"]},
        "flag": {"type": "boolean"}}}
    assert validate_args(schema, {"level": "30", "flag": "true"}) == {"level": 30, "flag": True}
    for bad in ({"level": 101}, {"level": -1}, {"level": True}, {"level": 1.5}, {"mode": "sideways"}, {"flag": "maybe"}):
        try:
            validate_args(schema, bad)
            assert False, bad
        except SchemaError:
            pass


def test_duplicate_and_invalid_names():
    r, _ = _reg()
    for bad in (lambda: r.register(Tool("make_folder", "d", {}, lambda: "")), lambda: Tool("Bad Name", "d", {}, lambda: "")):
        try:
            bad()
            assert False
        except ValueError:
            pass
