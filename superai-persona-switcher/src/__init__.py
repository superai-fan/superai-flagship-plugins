"""SuperAI Persona Switcher plugin package."""

from .superai_persona_switcher import (
    NONE_PERSONA,
    PERSONA_ORDER,
    PERSONA_SECTION,
    PLUGIN_ID,
    PLUGIN_VERSION,
    TOOL_SPEC,
    PersonaSwitcherEngine,
    handle_tool,
    main,
    parse_role_markdown,
)

__all__ = [
    "NONE_PERSONA",
    "PERSONA_ORDER",
    "PERSONA_SECTION",
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "TOOL_SPEC",
    "PersonaSwitcherEngine",
    "handle_tool",
    "main",
    "parse_role_markdown",
]
