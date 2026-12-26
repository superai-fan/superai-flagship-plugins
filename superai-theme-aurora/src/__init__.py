"""SuperAI Aurora Theme — pure stdlib theme token, contrast & SVG aura engine."""

from .superai_theme_aurora import (
    PARTICLE_TIERS,
    PLUGIN_ID,
    PLUGIN_VERSION,
    THEME_PRESETS,
    TOOL_SPEC,
    audit_wcag_contrast,
    contrast_ratio,
    export_theme,
    generate_particle_field,
    handle_tool,
    harmonize_accent_hue,
    main,
    parse_hex_color,
    relative_luminance,
    rgb_to_hex,
    validate_splash_timeline,
)

__all__ = [
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "THEME_PRESETS",
    "PARTICLE_TIERS",
    "TOOL_SPEC",
    "parse_hex_color",
    "rgb_to_hex",
    "relative_luminance",
    "contrast_ratio",
    "audit_wcag_contrast",
    "harmonize_accent_hue",
    "validate_splash_timeline",
    "generate_particle_field",
    "export_theme",
    "handle_tool",
    "main",
]
