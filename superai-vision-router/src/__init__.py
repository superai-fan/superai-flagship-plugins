"""SuperAI Vision Router package."""

from .superai_vision_router import (
    FAILURE_KINDS,
    PLUGIN_ID,
    PLUGIN_VERSION,
    TOOL_SPEC,
    CircuitBreakerStore,
    classify_failure,
    color_histogram,
    crop_region,
    handle_tool,
    main,
    pixel_diff_grid,
    plan_ocr_chunks,
    route_vision_request,
)

__all__ = [
    "FAILURE_KINDS",
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "TOOL_SPEC",
    "CircuitBreakerStore",
    "classify_failure",
    "color_histogram",
    "crop_region",
    "handle_tool",
    "main",
    "pixel_diff_grid",
    "plan_ocr_chunks",
    "route_vision_request",
]
