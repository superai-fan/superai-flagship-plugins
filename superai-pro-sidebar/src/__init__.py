"""SuperAI Pro Sidebar — per-conversation isolated dual-workbench engine."""

from .superai_pro_sidebar import (
    DEFAULT_TABS,
    DEFAULT_VIEWERS,
    PLUGIN_ID,
    PLUGIN_VERSION,
    SidebarManager,
    TOOL_SPEC,
    build_file_tree,
    compute_file_diff,
    create_default_registry,
    handle_tool,
    main,
    normalize_workspace_path,
    register_tab,
    register_viewer,
    resolve_viewer,
    search_files,
)

__all__ = [
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "DEFAULT_TABS",
    "DEFAULT_VIEWERS",
    "TOOL_SPEC",
    "SidebarManager",
    "normalize_workspace_path",
    "build_file_tree",
    "search_files",
    "compute_file_diff",
    "create_default_registry",
    "register_tab",
    "register_viewer",
    "resolve_viewer",
    "handle_tool",
    "main",
]
