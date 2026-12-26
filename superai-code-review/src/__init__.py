"""SuperAI Code Review package."""

from .superai_code_review import (
    ALL_LENSES,
    PLUGIN_ID,
    PLUGIN_VERSION,
    TOOL_SPEC,
    build_review_scope,
    dedupe_findings,
    handle_tool,
    main,
    parse_external_report,
    parse_unified_diff,
    render_report,
    run_multi_lens_review,
)

__all__ = [
    "ALL_LENSES",
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "TOOL_SPEC",
    "build_review_scope",
    "dedupe_findings",
    "handle_tool",
    "main",
    "parse_external_report",
    "parse_unified_diff",
    "render_report",
    "run_multi_lens_review",
]
