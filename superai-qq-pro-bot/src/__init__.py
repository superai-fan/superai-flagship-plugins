"""SuperAI Modular Pro OneBot v11 Companion package."""

from .superai_qq_pro_bot import (
    HOOK_POINTS,
    PLUGIN_ID,
    SANDBOX_PERMISSIONS,
    TOOL_SPEC,
    ProBotEngine,
    build_onebot_action,
    encode_segments,
    handle_tool,
    in_quiet_hours,
    main,
    parse_segments,
)

__all__ = [
    "HOOK_POINTS",
    "PLUGIN_ID",
    "SANDBOX_PERMISSIONS",
    "TOOL_SPEC",
    "ProBotEngine",
    "build_onebot_action",
    "encode_segments",
    "handle_tool",
    "in_quiet_hours",
    "main",
    "parse_segments",
]
