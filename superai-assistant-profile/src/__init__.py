"""SuperAI Assistant Profile plugin package."""

from .superai_assistant_profile import (
    BUILTIN_PRESETS,
    PLUGIN_ID,
    TOOL_SPEC,
    AssistantProfileManager,
    handle_tool,
    main,
)

__all__ = [
    "PLUGIN_ID",
    "TOOL_SPEC",
    "BUILTIN_PRESETS",
    "AssistantProfileManager",
    "handle_tool",
    "main",
]
