"""SuperAI SSH Workspace plugin package."""

from .superai_ssh_workspace import (
    PLUGIN_ID,
    TOOL_SPEC,
    agent_exec_envelope,
    diff_workspace,
    handle_tool,
    main,
    manage_hosts,
    search_workspace,
    terminal_queue,
    workspace_fs,
)

__all__ = [
    "PLUGIN_ID",
    "TOOL_SPEC",
    "agent_exec_envelope",
    "diff_workspace",
    "handle_tool",
    "main",
    "manage_hosts",
    "search_workspace",
    "terminal_queue",
    "workspace_fs",
]
