"""SuperAI Short-Drama Studio plugin package."""

from .superai_aidrama_studio import (
    PLUGIN_ID,
    PROMPT_DIALECTS,
    STAGES,
    STYLE_PRESETS,
    TOOL_SPEC,
    DramaStudio,
    handle_tool,
    main,
)

__all__ = [
    "PLUGIN_ID",
    "TOOL_SPEC",
    "STAGES",
    "STYLE_PRESETS",
    "PROMPT_DIALECTS",
    "DramaStudio",
    "handle_tool",
    "main",
]
