"""Tool modules. Each exposes register(registry)."""
from core.tool_registry import ToolRegistry


def build_default_registry() -> ToolRegistry:
    from tools import app_control, browser, file_manager, system_control, system_info

    registry = ToolRegistry()
    for module in (system_info, browser, file_manager, app_control, system_control):
        module.register(registry)
    return registry
