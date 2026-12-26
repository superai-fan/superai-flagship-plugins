"""Pure Python 3.12 stdlib engine for the SuperAI Aurora Theme plugin.

Provides:
- 3 original Aurora design-token presets (aurora-emerald, midnight-mint, glacier-dawn)
- Exact WCAG 2.1 relative-luminance & contrast-ratio auditor
- HLS accent-hue harmonizer with auto-selected high-contrast ink color
- Splash-animation timeline validator with reduced-motion accessibility checks
- Deterministic SVG ambient aurora particle-field generator
- Injection-safe CSS custom-property and JSON theme bundle exporter
- MCP TOOL_SPEC / handle_tool dispatcher and CLI entrypoint
"""

from __future__ import annotations

import argparse
import colorsys
import copy
import json
import math
import re
import sys
from typing import Any

PLUGIN_ID = "superai-theme-aurora"
PLUGIN_VERSION = "1.0.0"

HEX_RE = re.compile(r"^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")
SAFE_TOKEN_KEY_RE = re.compile(r"^[a-z0-9_-]{2,40}$")
CSS_UNSAFE_RE = re.compile(r"[;{}<>\\]|url\s*\(|expression\s*\(", re.IGNORECASE)

PARTICLE_TIERS: dict[str, int] = {
    "off": 0,
    "sparse": 12,
    "drift": 28,
    "luminous": 64,
}

THEME_PRESETS: dict[str, dict[str, Any]] = {
    "aurora-emerald": {
        "id": "aurora-emerald",
        "name_en": "Aurora Emerald",
        "name_zh": "极光翠绿",
        "polarity": "dark",
        "description": "Obsidian canvas paired with crisp luminescent emerald neon accents.",
        "colors": {
            "bg_canvas": "#090D16",
            "bg_surface": "#0F172A",
            "bg_elevated": "#162133",
            "border_subtle": "#1E3A34",
            "text_primary": "#F0FDF4",
            "text_muted": "#94A3B8",
            "accent_primary": "#34D399",
            "accent_secondary": "#10B981",
            "accent_ink": "#090D16",
            "aurora_secondary": "#38BDF8",
            "status_ok": "#34D399",
            "status_warn": "#FBBF24",
            "status_danger": "#F87171",
        },
        "surfaces": {"panel_opacity": 0.84, "backdrop_blur_px": 14, "radius_px": 10},
        "default_particle_tier": "drift",
        "splash": {
            "duration_ms": 1400,
            "respect_reduced_motion": True,
            "skippable": True,
            "keyframes": [
                {"offset": 0.0, "opacity": 0.0, "scale": 0.94},
                {"offset": 0.25, "opacity": 1.0, "scale": 1.0},
                {"offset": 0.78, "opacity": 1.0, "scale": 1.02},
                {"offset": 1.0, "opacity": 0.0, "scale": 1.05},
            ],
        },
    },
    "midnight-mint": {
        "id": "midnight-mint",
        "name_en": "Midnight Mint",
        "name_zh": "午夜薄荷",
        "polarity": "dark",
        "description": "Deep oceanic slate with cool cyan-mint aurora glow.",
        "colors": {
            "bg_canvas": "#071117",
            "bg_surface": "#0C1C24",
            "bg_elevated": "#122832",
            "border_subtle": "#1B4047",
            "text_primary": "#ECFEFF",
            "text_muted": "#93B1BE",
            "accent_primary": "#2DD4BF",
            "accent_secondary": "#14B8A6",
            "accent_ink": "#071117",
            "aurora_secondary": "#818CF8",
            "status_ok": "#2DD4BF",
            "status_warn": "#FCD34D",
            "status_danger": "#FB7185",
        },
        "surfaces": {"panel_opacity": 0.86, "backdrop_blur_px": 16, "radius_px": 12},
        "default_particle_tier": "sparse",
        "splash": {
            "duration_ms": 1200,
            "respect_reduced_motion": True,
            "skippable": True,
            "keyframes": [
                {"offset": 0.0, "opacity": 0.0, "scale": 0.96},
                {"offset": 0.3, "opacity": 1.0, "scale": 1.0},
                {"offset": 1.0, "opacity": 0.0, "scale": 1.04},
            ],
        },
    },
    "glacier-dawn": {
        "id": "glacier-dawn",
        "name_en": "Glacier Dawn (Light)",
        "name_zh": "冰川晨曦（浅色）",
        "polarity": "light",
        "description": "Crisp high-readability light variant with deep emerald accents.",
        "colors": {
            "bg_canvas": "#F4FAF8",
            "bg_surface": "#FFFFFF",
            "bg_elevated": "#EBF5F2",
            "border_subtle": "#CBDCD6",
            "text_primary": "#0F172A",
            "text_muted": "#475569",
            "accent_primary": "#047857",
            "accent_secondary": "#059669",
            "accent_ink": "#FFFFFF",
            "aurora_secondary": "#0284C7",
            "status_ok": "#047857",
            "status_warn": "#B45309",
            "status_danger": "#B91C1C",
        },
        "surfaces": {"panel_opacity": 0.94, "backdrop_blur_px": 10, "radius_px": 10},
        "default_particle_tier": "sparse",
        "splash": {
            "duration_ms": 900,
            "respect_reduced_motion": True,
            "skippable": True,
            "keyframes": [
                {"offset": 0.0, "opacity": 0.0, "scale": 0.97},
                {"offset": 0.35, "opacity": 1.0, "scale": 1.0},
                {"offset": 1.0, "opacity": 0.0, "scale": 1.02},
            ],
        },
    },
}

DEFAULT_CONTRAST_PAIRS: list[tuple[str, str, str]] = [
    ("text_primary", "bg_canvas", "Primary text on canvas"),
    ("text_primary", "bg_surface", "Primary text on surface"),
    ("text_primary", "bg_elevated", "Primary text on elevated panel"),
    ("text_muted", "bg_canvas", "Muted text on canvas"),
    ("text_muted", "bg_surface", "Muted text on surface"),
    ("accent_ink", "accent_primary", "Accent button ink on primary accent"),
    ("accent_primary", "bg_canvas", "Accent link on canvas"),
]


def parse_hex_color(value: str) -> tuple[int, int, int]:
    """Parse a #RGB or #RRGGBB hex string into an (R, G, B) integer tuple."""
    if not isinstance(value, str):
        raise ValueError(f"Color must be a hex string, got {type(value).__name__}")
    raw = value.strip()
    if not HEX_RE.match(raw):
        raise ValueError(f"Invalid hex color '{value}'. Expected #RGB or #RRGGBB.")
    digits = raw[1:]
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    """Format an (R, G, B) tuple (0..255) as uppercase #RRGGBB."""
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def _linearize_channel(channel: int) -> float:
    c = channel / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    """Compute WCAG 2.1 relative luminance in [0.0, 1.0]."""
    r, g, b = parse_hex_color(hex_color)
    return (
        0.2126 * _linearize_channel(r)
        + 0.7152 * _linearize_channel(g)
        + 0.0722 * _linearize_channel(b)
    )


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Compute exact WCAG 2.1 contrast ratio between two hex colors."""
    l1 = relative_luminance(fg_hex)
    l2 = relative_luminance(bg_hex)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def _wcag_grade(ratio: float) -> str:
    if ratio >= 7.0:
        return "AAA"
    if ratio >= 4.5:
        return "AA"
    if ratio >= 3.0:
        return "AA-large"
    return "FAIL"


def audit_wcag_contrast(colors: dict[str, str]) -> dict[str, Any]:
    """Audit foreground/background token pairs against WCAG 2.1 thresholds."""
    if not isinstance(colors, dict) or not colors:
        raise ValueError("colors must be a non-empty dict of hex token strings")

    checks: list[dict[str, Any]] = []
    for fg_key, bg_key, label in DEFAULT_CONTRAST_PAIRS:
        if fg_key not in colors or bg_key not in colors:
            continue
        ratio = contrast_ratio(colors[fg_key], colors[bg_key])
        grade = _wcag_grade(ratio)
        checks.append(
            {
                "pair": f"{fg_key}/{bg_key}",
                "label": label,
                "foreground": colors[fg_key].upper(),
                "background": colors[bg_key].upper(),
                "ratio": ratio,
                "grade": grade,
                "pass_aa": ratio >= 4.5,
                "pass_aaa": ratio >= 7.0,
            }
        )

    if not checks:
        raise ValueError("No valid foreground/background token pairs found for contrast audit.")

    min_ratio = min(c["ratio"] for c in checks)
    failed = [c["pair"] for c in checks if not c["pass_aa"]]
    return {
        "pair_count": len(checks),
        "min_ratio": min_ratio,
        "pass_aa_all": len(failed) == 0,
        "pass_aaa_all": all(c["pass_aaa"] for c in checks),
        "failed_aa_pairs": failed,
        "checks": checks,
    }


def _hls_hex(h: float, l: float, s: float) -> str:
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return rgb_to_hex((round(r * 255), round(g * 255), round(b * 255)))


def harmonize_accent_hue(base_hex: str, polarity: str = "dark") -> dict[str, Any]:
    """Generate a cohesive neon/emerald palette and accessible ink from any hex seed."""
    r, g, b = parse_hex_color(base_hex)
    h, l, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    sat = max(0.45, min(0.92, s))
    if polarity == "light":
        primary_l = min(l, 0.30)
        bright_l = min(0.45, primary_l + 0.12)
        deep_l = max(0.16, primary_l - 0.10)
    else:
        primary_l = max(0.48, min(0.62, l))
        bright_l = min(0.76, primary_l + 0.14)
        deep_l = max(0.28, primary_l - 0.18)

    primary = _hls_hex(h, primary_l, sat)
    bright = _hls_hex(h, bright_l, sat)
    deep = _hls_hex(h, deep_l, sat)
    analogous_left = _hls_hex(h - (28.0 / 360.0), primary_l, sat * 0.9)
    analogous_right = _hls_hex(h + (28.0 / 360.0), primary_l, sat * 0.9)
    complementary = _hls_hex(h + 0.5, primary_l, sat * 0.85)

    dark_ink = "#090D16"
    light_ink = "#FFFFFF"
    c_dark = contrast_ratio(dark_ink, primary)
    c_light = contrast_ratio(light_ink, primary)
    best_ink = dark_ink if c_dark >= c_light else light_ink

    return {
        "seed": rgb_to_hex((r, g, b)),
        "polarity": polarity,
        "hue_deg": round(h * 360.0, 1),
        "palette": {
            "accent_primary": primary,
            "accent_bright": bright,
            "accent_deep": deep,
            "accent_ink": best_ink,
            "analogous_left": analogous_left,
            "analogous_right": analogous_right,
            "complementary": complementary,
        },
        "ink_contrast": max(c_dark, c_light),
    }


def validate_splash_timeline(spec: dict[str, Any]) -> dict[str, Any]:
    """Validate a splash-transition animation timeline and reduced-motion compliance."""
    if not isinstance(spec, dict):
        raise ValueError("splash spec must be an object")

    issues: list[dict[str, str]] = []
    duration_ms = spec.get("duration_ms", 0)
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or duration_ms < 200 or duration_ms > 4000:
        issues.append({"severity": "ERROR", "code": "INVALID_DURATION", "detail": "duration_ms must be integer in [200, 4000]."})

    if not spec.get("respect_reduced_motion", False):
        issues.append({"severity": "ERROR", "code": "MISSING_REDUCED_MOTION", "detail": "Splash must respect prefers-reduced-motion."})

    if not spec.get("skippable", False):
        issues.append({"severity": "WARN", "code": "NOT_SKIPPABLE", "detail": "Allow click/Escape skip for splash animations."})

    keyframes = spec.get("keyframes")
    if not isinstance(keyframes, list) or len(keyframes) < 2:
        issues.append({"severity": "ERROR", "code": "INSUFFICIENT_KEYFRAMES", "detail": "At least 2 keyframes are required."})
    else:
        prev_offset = -1.0
        for idx, kf in enumerate(keyframes):
            if not isinstance(kf, dict):
                issues.append({"severity": "ERROR", "code": "INVALID_KEYFRAME", "detail": f"Keyframe #{idx} must be an object."})
                continue
            off = float(kf.get("offset", -1.0))
            if not math.isfinite(off) or off < 0.0 or off > 1.0 or off <= prev_offset:
                issues.append({"severity": "ERROR", "code": "BAD_OFFSET", "detail": f"Keyframe #{idx} offset must strictly increase within [0, 1]."})
            prev_offset = off
            op = float(kf.get("opacity", -1.0))
            if not math.isfinite(op) or op < 0.0 or op > 1.0:
                issues.append({"severity": "ERROR", "code": "BAD_OPACITY", "detail": f"Keyframe #{idx} opacity must be within [0, 1]."})
            scale = float(kf.get("scale", 1.0))
            if not math.isfinite(scale) or scale < 0.5 or scale > 1.5:
                issues.append({"severity": "WARN", "code": "EXTREME_SCALE", "detail": f"Keyframe #{idx} scale {scale} outside comfortable [0.5, 1.5]."})

    has_error = any(i["severity"] == "ERROR" for i in issues)
    return {
        "valid": not has_error,
        "duration_ms": duration_ms,
        "keyframe_count": len(keyframes) if isinstance(keyframes, list) else 0,
        "issues": issues,
    }


def generate_particle_field(tier: str = "drift", seed: int = 2026) -> dict[str, Any]:
    """Generate deterministic ambient aurora SVG orb coordinates without randomness state."""
    key = (tier or "drift").strip().lower()
    if key not in PARTICLE_TIERS:
        raise ValueError(f"Unknown particle tier '{key}'. Valid: {sorted(PARTICLE_TIERS)}")
    count = PARTICLE_TIERS[key]
    orbs: list[dict[str, Any]] = []
    # Deterministic linear congruential sequence for reproducible SVG coordinates
    cursor = (int(seed) & 0x7FFFFFFF) or 1

    def next_unit() -> float:
        nonlocal cursor
        cursor = (1103515245 * cursor + 12345) & 0x7FFFFFFF
        return cursor / 0x7FFFFFFF

    for idx in range(count):
        orbs.append(
            {
                "id": f"orb-{idx + 1}",
                "cx_pct": round(4.0 + next_unit() * 92.0, 2),
                "cy_pct": round(6.0 + next_unit() * 88.0, 2),
                "radius_px": round(1.5 + next_unit() * 3.8, 2),
                "opacity": round(0.25 + next_unit() * 0.65, 2),
                "delay_sec": round(next_unit() * 6.0, 2),
                "duration_sec": round(5.0 + next_unit() * 7.0, 2),
            }
        )

    return {"tier": key, "count": count, "seed": seed, "orbs": orbs}


def _sanitize_css_value(value: Any, label: str) -> str:
    raw = str(value).strip()
    if not raw or CSS_UNSAFE_RE.search(raw):
        raise ValueError(f"Unsafe CSS token value rejected for '{label}': {raw!r}")
    return raw


def export_theme(
    preset_id: str = "aurora-emerald",
    *,
    overrides: dict[str, str] | None = None,
    fmt: str = "css",
    particle_tier: str | None = None,
) -> dict[str, Any]:
    """Export a validated Aurora theme bundle as CSS custom properties or JSON."""
    if preset_id not in THEME_PRESETS:
        raise ValueError(f"Unknown preset '{preset_id}'. Valid: {sorted(THEME_PRESETS)}")

    theme = copy.deepcopy(THEME_PRESETS[preset_id])
    if overrides:
        for k, v in overrides.items():
            if not SAFE_TOKEN_KEY_RE.match(str(k)):
                raise ValueError(f"Invalid override token key '{k}'.")
            if k in theme["colors"]:
                theme["colors"][k] = rgb_to_hex(parse_hex_color(str(v)))
            else:
                raise ValueError(f"Unknown color token '{k}'.")

    tier = particle_tier or theme["default_particle_tier"]
    particles = generate_particle_field(tier=tier)
    contrast = audit_wcag_contrast(theme["colors"])
    splash_check = validate_splash_timeline(theme["splash"])

    css_lines = [f":root[data-theme=\"{preset_id}\"] {{"]
    for key, val in theme["colors"].items():
        css_name = key.replace("_", "-")
        css_lines.append(f"  --sa-{css_name}: {_sanitize_css_value(val, key)};")
    css_lines.append(f"  --sa-panel-opacity: {theme['surfaces']['panel_opacity']};")
    css_lines.append(f"  --sa-backdrop-blur: {theme['surfaces']['backdrop_blur_px']}px;")
    css_lines.append(f"  --sa-radius: {theme['surfaces']['radius_px']}px;")
    css_lines.append(f"  --sa-particle-count: {particles['count']};")
    css_lines.append("}")
    css_text = "\n".join(css_lines) + "\n"

    result: dict[str, Any] = {
        "plugin_id": PLUGIN_ID,
        "preset_id": preset_id,
        "format": fmt,
        "polarity": theme["polarity"],
        "particle_tier": tier,
        "particle_count": particles["count"],
        "wcag_audit": contrast,
        "splash_validation": splash_check,
    }
    if fmt == "json":
        result["bundle"] = {**theme, "particles": particles}
    else:
        result["css"] = css_text
    return result


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "theme_list_presets",
        "description": "List all Aurora theme presets and ambient particle density tiers.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "theme_audit_contrast",
        "description": "Run WCAG 2.1 relative-luminance contrast auditing on a preset or custom color map.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "preset_id": {"type": "string", "default": "aurora-emerald"},
                "colors": {"type": "object"},
            },
        },
    },
    {
        "name": "theme_harmonize_accent",
        "description": "Derive a harmonious accent palette and high-contrast ink color from a hex seed.",
        "inputSchema": {
            "type": "object",
            "required": ["base_hex"],
            "properties": {
                "base_hex": {"type": "string"},
                "polarity": {"type": "string", "enum": ["dark", "light"], "default": "dark"},
            },
        },
    },
    {
        "name": "theme_export_bundle",
        "description": "Export validated CSS custom properties or JSON theme manifest with optional overrides.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "preset_id": {"type": "string", "default": "aurora-emerald"},
                "overrides": {"type": "object"},
                "format": {"type": "string", "enum": ["css", "json"], "default": "css"},
                "particle_tier": {"type": "string", "enum": list(PARTICLE_TIERS.keys())},
            },
        },
    },
    {
        "name": "theme_validate_splash",
        "description": "Validate a splash-transition animation timeline and reduced-motion compliance.",
        "inputSchema": {
            "type": "object",
            "required": ["spec"],
            "properties": {"spec": {"type": "object"}},
        },
    },
    {
        "name": "theme_preview_particles",
        "description": "Generate deterministic SVG ambient aurora particle coordinates for a density tier.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tier": {"type": "string", "enum": list(PARTICLE_TIERS.keys()), "default": "drift"},
                "seed": {"type": "integer", "default": 2026},
            },
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments or {}
    if name == "theme_list_presets":
        return {
            "presets": [
                {
                    "id": p["id"],
                    "name_en": p["name_en"],
                    "name_zh": p["name_zh"],
                    "polarity": p["polarity"],
                    "description": p["description"],
                }
                for p in THEME_PRESETS.values()
            ],
            "particle_tiers": PARTICLE_TIERS,
        }
    if name == "theme_audit_contrast":
        if args.get("colors"):
            return audit_wcag_contrast(dict(args["colors"]))
        pid = str(args.get("preset_id", "aurora-emerald"))
        if pid not in THEME_PRESETS:
            raise ValueError(f"Unknown preset '{pid}'.")
        return audit_wcag_contrast(THEME_PRESETS[pid]["colors"])
    if name == "theme_harmonize_accent":
        return harmonize_accent_hue(str(args["base_hex"]), str(args.get("polarity", "dark")))
    if name == "theme_export_bundle":
        return export_theme(
            preset_id=str(args.get("preset_id", "aurora-emerald")),
            overrides=args.get("overrides"),
            fmt=str(args.get("format", "css")),
            particle_tier=args.get("particle_tier"),
        )
    if name == "theme_validate_splash":
        return validate_splash_timeline(dict(args["spec"]))
    if name == "theme_preview_particles":
        return generate_particle_field(str(args.get("tier", "drift")), int(args.get("seed", 2026)))
    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(description="SuperAI Aurora Theme CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of arguments.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps(TOOL_SPEC, ensure_ascii=False, indent=2))
        return 0
    if ns.tool:
        try:
            payload = json.loads(ns.args)
            if not isinstance(payload, dict):
                raise ValueError("--args must decode to a JSON object")
            result = handle_tool(ns.tool, payload)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
