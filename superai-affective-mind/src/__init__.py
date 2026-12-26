"""SuperAI Affective Mind plugin package."""

from .superai_affective_mind import (
    MOOD_CATALOG,
    PLUGIN_ID,
    TOOL_SPEC,
    evaluate_proactive,
    get_mood_catalog,
    handle_tool,
    main,
    manage_taste_vault,
    open_journal_vault,
    seal_journal_vault,
    update_mood_state,
)

__all__ = [
    "MOOD_CATALOG",
    "PLUGIN_ID",
    "TOOL_SPEC",
    "evaluate_proactive",
    "get_mood_catalog",
    "handle_tool",
    "main",
    "manage_taste_vault",
    "open_journal_vault",
    "seal_journal_vault",
    "update_mood_state",
]
