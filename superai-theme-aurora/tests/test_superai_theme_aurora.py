"""Pytest suite for superai-theme-aurora (original pure CSS/SVG theme engine)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_theme_aurora import (
    PARTICLE_TIERS,
    PLUGIN_ID,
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


def test_manifest_and_ui_hygiene() -> None:
    assert PLUGIN_ID == "superai-theme-aurora"
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
        "id", "slug", "name_en", "name_zh", "version", "category", "execution_mode",
        "compat", "license", "intent_tags", "summary_en", "summary_zh", "homepage",
        "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected
    assert manifest["id"] == PLUGIN_ID
    assert manifest["category"] == "主题与外观"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True

    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for forbidden in (
        "<script " + 'src="http',
        "<link " + 'href="http',
        "<iframe " + 'src="http',
        "document." + "write",
        "create" + "Element('script')",
        "ev" + "al(",
        "new " + "Function(",
    ):
        assert forbidden not in html
    assert "#090D16" in html and "#34D399" in html and "<svg " in html
    assert "prefers-reduced-motion" in html


def test_hex_math_and_wcag_luminance() -> None:
    assert parse_hex_color("#fff") == (255, 255, 255)
    assert parse_hex_color("#090d16") == (9, 13, 22)
    assert rgb_to_hex((52, 211, 153)) == "#34D399"
    assert relative_luminance("#FFFFFF") == pytest.approx(1.0)
    assert relative_luminance("#000000") == pytest.approx(0.0)
    assert contrast_ratio("#FFFFFF", "#000000") == pytest.approx(21.0)

    with pytest.raises(ValueError):
        parse_hex_color("not-a-color")


def test_all_presets_pass_wcag_aa() -> None:
    assert set(THEME_PRESETS.keys()) == {"aurora-emerald", "midnight-mint", "glacier-dawn"}
    for preset_id, preset in THEME_PRESETS.items():
        audit = audit_wcag_contrast(preset["colors"])
        assert audit["pass_aa_all"] is True, f"Preset {preset_id} failed AA: {audit['failed_aa_pairs']}"
        assert audit["min_ratio"] >= 4.5


def test_harmonize_accent_hue() -> None:
    dark_pal = harmonize_accent_hue("#10B981", polarity="dark")
    assert dark_pal["palette"]["accent_primary"].startswith("#")
    assert dark_pal["ink_contrast"] >= 4.5

    light_pal = harmonize_accent_hue("#34D399", polarity="light")
    assert light_pal["polarity"] == "light"
    assert light_pal["ink_contrast"] >= 4.5


def test_splash_timeline_validator() -> None:
    ok = validate_splash_timeline(THEME_PRESETS["aurora-emerald"]["splash"])
    assert ok["valid"] is True
    assert ok["keyframe_count"] == 4

    bad = validate_splash_timeline(
        {
            "duration_ms": 10000,
            "respect_reduced_motion": False,
            "skippable": False,
            "keyframes": [{"offset": 0.5, "opacity": 1.0}, {"offset": 0.2, "opacity": 1.5}],
        }
    )
    assert bad["valid"] is False
    codes = {i["code"] for i in bad["issues"]}
    assert {"INVALID_DURATION", "MISSING_REDUCED_MOTION", "BAD_OFFSET", "BAD_OPACITY"} <= codes


def test_deterministic_particle_field() -> None:
    assert PARTICLE_TIERS["off"] == 0
    f1 = generate_particle_field("drift", seed=42)
    f2 = generate_particle_field("drift", seed=42)
    assert f1 == f2
    assert f1["count"] == 28
    assert len(f1["orbs"]) == 28

    with pytest.raises(ValueError):
        generate_particle_field("storm")


def test_export_theme_css_and_json_with_override_guards() -> None:
    css_bundle = export_theme("aurora-emerald", overrides={"accent_primary": "#2dd4bf"}, fmt="css", particle_tier="luminous")
    assert "--sa-accent-primary: #2DD4BF;" in css_bundle["css"]
    assert "--sa-particle-count: 64;" in css_bundle["css"]
    assert css_bundle["wcag_audit"]["pass_aa_all"] is True

    json_bundle = export_theme("glacier-dawn", fmt="json")
    assert json_bundle["bundle"]["polarity"] == "light"
    assert json_bundle["bundle"]["particles"]["count"] == PARTICLE_TIERS["sparse"]

    with pytest.raises(ValueError):
        export_theme("aurora-emerald", overrides={"accent_primary": "red; body{display:none}"})


def test_handle_tool_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert len(TOOL_SPEC) == 6
    listed = handle_tool("theme_list_presets", {})
    assert len(listed["presets"]) == 3

    rc_list = main(["--list-tools"])
    assert rc_list == 0
    assert len(json.loads(capsys.readouterr().out)) == 6

    rc_audit = main(["--tool", "theme_audit_contrast", "--args", '{"preset_id":"glacier-dawn"}'])
    assert rc_audit == 0
    data = json.loads(capsys.readouterr().out)
    assert data["pass_aa_all"] is True

    rc_err = main(["--tool", "theme_harmonize_accent", "--args", '{"base_hex":"bad"}'])
    assert rc_err == 2
