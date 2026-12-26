"""SuperAI Windows Computer Use plugin package."""

from .superai_win_computer_use import (
    PLUGIN_ID,
    SUPPORTED_ACTIONS,
    TOOL_SPEC,
    WinComputerUseEngine,
    build_action_envelope,
    handle_tool,
    main,
    map_image_to_screen,
    match_ocr_boxes,
    plan_capture_region,
    scale_point,
)

__all__ = [
    "PLUGIN_ID",
    "TOOL_SPEC",
    "SUPPORTED_ACTIONS",
    "WinComputerUseEngine",
    "scale_point",
    "map_image_to_screen",
    "match_ocr_boxes",
    "plan_capture_region",
    "build_action_envelope",
    "handle_tool",
    "main",
]
