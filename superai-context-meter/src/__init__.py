"""SuperAI Context Meter plugin package."""

from .superai_context_meter import (
    PLUGIN_ID,
    PRICING_PROFILES,
    TOOL_SPEC,
    analyze_breakdown,
    analyze_evolution,
    build_report,
    detect_bloat,
    estimate_cost,
    estimate_tokens,
    handle_tool,
    list_pricing_profiles,
    main,
)

__all__ = [
    "PLUGIN_ID",
    "PRICING_PROFILES",
    "TOOL_SPEC",
    "analyze_breakdown",
    "analyze_evolution",
    "build_report",
    "detect_bloat",
    "estimate_cost",
    "estimate_tokens",
    "handle_tool",
    "list_pricing_profiles",
    "main",
]
