"""SuperAI Skills Manager package."""

from .superai_skills_manager import (
    PLUGIN_ID,
    PLUGIN_VERSION,
    TOOL_SPEC,
    SkillManifest,
    compute_trust_score,
    detect_conflicts,
    discover_skills,
    handle_tool,
    is_safe_rel_path,
    is_valid_skill_name,
    load_state,
    main,
    parse_frontmatter,
    save_state,
    scan_policy_findings,
)

__all__ = [
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "TOOL_SPEC",
    "SkillManifest",
    "compute_trust_score",
    "detect_conflicts",
    "discover_skills",
    "handle_tool",
    "is_safe_rel_path",
    "is_valid_skill_name",
    "load_state",
    "main",
    "parse_frontmatter",
    "save_state",
    "scan_policy_findings",
]
