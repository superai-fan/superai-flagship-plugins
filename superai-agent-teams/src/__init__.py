"""SuperAI Agent Teams plugin package."""

from .superai_agent_teams import (
    PLUGIN_ID,
    PLUGIN_VERSION,
    TASK_KINDS,
    TASK_STATUSES,
    TOOL_POLICIES,
    TOOL_SPEC,
    AgentTeamsEngine,
    handle_tool,
    main,
)

__all__ = [
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "TASK_KINDS",
    "TASK_STATUSES",
    "TOOL_POLICIES",
    "TOOL_SPEC",
    "AgentTeamsEngine",
    "handle_tool",
    "main",
]
