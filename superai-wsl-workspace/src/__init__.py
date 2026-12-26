"""SuperAI WSL Workspace plugin package."""

from .superai_wsl_workspace import (
    PLUGIN_ID,
    TOOL_SPEC,
    benchmark_substrates,
    check_version_token,
    execute_batch_ops,
    frame_rpc,
    handle_tool,
    main,
    manage_channel,
    translate_path,
)

__all__ = [
    "PLUGIN_ID",
    "TOOL_SPEC",
    "benchmark_substrates",
    "check_version_token",
    "execute_batch_ops",
    "frame_rpc",
    "handle_tool",
    "main",
    "manage_channel",
    "translate_path",
]
