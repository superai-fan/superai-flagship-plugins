"""SuperAI Windows MCP Bridge plugin package."""

from .superai_windows_mcp import (
    PLUGIN_ID,
    PLUGIN_VERSION,
    RISK_TIERS,
    TOOL_SPEC,
    WindowsMcpBridgeEngine,
    decode_jsonrpc_message,
    encode_jsonrpc_request,
    handle_tool,
    main,
)

__all__ = [
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "RISK_TIERS",
    "TOOL_SPEC",
    "WindowsMcpBridgeEngine",
    "decode_jsonrpc_message",
    "encode_jsonrpc_request",
    "handle_tool",
    "main",
]
