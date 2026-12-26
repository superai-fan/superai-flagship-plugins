"""SuperAI One-Shot Coding Subagent Protocol package."""

from .superai_code_subagent import (
    DEFAULT_DISPOSE_GRACE_MS,
    PERMISSION_MODES,
    PLUGIN_ID,
    TOOL_SPEC,
    SubagentCoordinator,
    handle_tool,
    main,
    scrub_environment,
    summarize_diff,
)

__all__ = [
    "DEFAULT_DISPOSE_GRACE_MS",
    "PERMISSION_MODES",
    "PLUGIN_ID",
    "TOOL_SPEC",
    "SubagentCoordinator",
    "handle_tool",
    "main",
    "scrub_environment",
    "summarize_diff",
]
