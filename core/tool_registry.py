"""Registry of the only actions JARVIS may perform, with strict argument validation.

The model can only *request* a registered tool. Arguments are validated against
the tool's JSON schema, destructive tools need confirmation that comes from the
user (never from model-supplied arguments), and nothing here runs shell commands
or AI-generated code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from utils.logger import get_logger
from utils.validators import AmbiguousError, ValidationError

log = get_logger("tools")

_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")
DEFAULT_MAX_STRING = 500


class SchemaError(ValidationError):
    """Arguments don't match a tool's schema."""


@dataclass
class ToolResult:
    ok: bool
    message: str
    needs_confirmation: bool = False
    clarify: bool = False  # message is a question; listen for the answer


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable[..., "str | ToolResult"]
    destructive: bool = False
    confirm: Callable[[dict], str] | None = None
    status: str | None = None  # shown in the popup while running

    def __post_init__(self) -> None:
        if not _NAME_RE.match(self.name):
            raise ValueError(f"Invalid tool name: {self.name!r}")
        self.parameters.setdefault("type", "object")
        self.parameters.setdefault("properties", {})
        self.parameters.setdefault("additionalProperties", False)


def validate_args(schema: dict, args: Any) -> dict:
    """Validate (and lightly coerce) `args` against a small JSON-schema subset."""
    if not isinstance(args, dict):
        raise SchemaError("I couldn't read the details of that request.")
    props: dict = schema.get("properties", {})
    unknown = set(args) - set(props)
    if unknown and not schema.get("additionalProperties", False):
        raise SchemaError("That request included options I don't support.")
    for req in schema.get("required", []):
        if req not in args or args[req] in (None, ""):
            raise SchemaError(f"I need a {req.replace('_', ' ')} to do that.")
    clean: dict = {}
    for key, value in args.items():
        spec = props.get(key, {})
        clean[key] = _check_value(key, spec, value)
    return clean


def _check_value(key: str, spec: dict, value: Any) -> Any:
    label = key.replace("_", " ")
    typ = spec.get("type")
    if typ in ("integer", "number") and isinstance(value, str):
        try:
            value = int(value) if typ == "integer" else float(value)
        except ValueError:
            raise SchemaError(f"The {label} should be a number.") from None
    if typ == "boolean" and isinstance(value, str) and value.lower() in ("true", "false"):
        value = value.lower() == "true"
    if typ == "string":
        if not isinstance(value, str):
            raise SchemaError(f"The {label} should be text.")
        if len(value) > spec.get("maxLength", DEFAULT_MAX_STRING):
            raise SchemaError(f"The {label} is too long.")
        if "\x00" in value:
            raise SchemaError(f"The {label} isn't valid.")
    elif typ == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SchemaError(f"The {label} should be a whole number.")
    elif typ == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SchemaError(f"The {label} should be a number.")
    elif typ == "boolean":
        if not isinstance(value, bool):
            raise SchemaError(f"The {label} should be yes or no.")
    if "enum" in spec and value not in spec["enum"]:
        raise SchemaError(f"The {label} must be one of: {', '.join(map(str, spec['enum']))}.")
    if typ in ("integer", "number"):
        if "minimum" in spec and value < spec["minimum"]:
            raise SchemaError(f"The {label} is too low.")
        if "maximum" in spec and value > spec["maximum"]:
            raise SchemaError(f"The {label} is too high.")
    return value


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def __len__(self) -> int:
        return len(self._tools)

    def schemas(self) -> list[dict]:
        """Tool definitions in the OpenAI/Groq function-calling format."""
        return [{"type": "function",
                 "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in self._tools.values()]

    def execute(self, name: str, args: Any, confirmed: bool = False) -> ToolResult:
        """Run a tool. `confirmed` is set only by the application after the user said yes."""
        tool = self._tools.get(name)
        if tool is None:
            log.warning("Model requested unknown tool")
            return ToolResult(False, "I'm sorry, I don't have a way to do that.")
        try:
            clean = validate_args(tool.parameters, args if args is not None else {})
        except ValidationError as exc:
            log.info("Tool %s rejected arguments", name)
            return ToolResult(False, str(exc))
        if tool.destructive and not confirmed:
            try:
                prompt = tool.confirm(clean) if tool.confirm else "That could change or remove things. Shall I go ahead?"
            except AmbiguousError as exc:
                return ToolResult(False, str(exc), clarify=True)
            except ValidationError as exc:
                return ToolResult(False, str(exc))
            except Exception:
                log.exception("Tool %s confirm step crashed", name)
                return ToolResult(False, "I'm sorry, something went wrong while doing that.")
            return ToolResult(False, prompt, needs_confirmation=True)
        try:
            out = tool.func(**clean)
        except AmbiguousError as exc:
            return ToolResult(False, str(exc), clarify=True)
        except ValidationError as exc:
            log.info("Tool %s failed validation", name)
            return ToolResult(False, str(exc))
        except PermissionError:
            return ToolResult(False, "I'm sorry, I don't have permission to do that.")
        except FileNotFoundError:
            return ToolResult(False, "I'm sorry, I couldn't find that.")
        except OSError:
            log.exception("Tool %s hit an OS error", name)
            return ToolResult(False, "I'm sorry, the system refused that request.")
        except Exception:
            log.exception("Tool %s crashed", name)
            return ToolResult(False, "I'm sorry, something went wrong while doing that.")
        result = out if isinstance(out, ToolResult) else ToolResult(True, str(out))
        log.info("Tool %s finished ok=%s", name, result.ok)
        return result
