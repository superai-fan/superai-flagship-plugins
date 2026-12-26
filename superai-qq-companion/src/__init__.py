"""SuperAI QQ Companion plugin package."""

from .superai_qq_companion import (
    PLUGIN_ID,
    TOOL_SPEC,
    build_action_payload,
    build_cq_text,
    check_access,
    decide_group_reply,
    get_status_config,
    handle_tool,
    main,
    parse_cq_segments,
    route_event,
    run_leak_guard,
)

__all__ = [
    "PLUGIN_ID",
    "TOOL_SPEC",
    "build_action_payload",
    "build_cq_text",
    "check_access",
    "decide_group_reply",
    "get_status_config",
    "handle_tool",
    "main",
    "parse_cq_segments",
    "route_event",
    "run_leak_guard",
]
