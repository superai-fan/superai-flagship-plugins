"""Tests for superai-context-meter."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from src import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    analyze_breakdown,
    analyze_evolution,
    build_report,
    detect_bloat,
    estimate_cost,
    estimate_tokens,
    handle_tool,
    main,
)


def test_estimate_tokens_ascii_cjk_and_structured():
    assert estimate_tokens("") == 0
    ascii_tok = estimate_tokens("Hello world, this is a simple sentence.")
    cjk_tok = estimate_tokens("你好世界，这是一个上下文长度估算测试。")
    json_tok = estimate_tokens({"name": "search", "parameters": {"type": "object", "limit": 10}})
    assert ascii_tok > 5
    assert cjk_tok > 8
    assert json_tok > 8


def test_analyze_breakdown_all_categories_and_shares():
    res = analyze_breakdown(
        {
            "model": "superai-standard",
            "context_window": 100_000,
            "reserved_output_tokens": 10_000,
            "reserved_headroom_tokens": 5_000,
            "system_prompt": "You are a precise coding assistant.",
            "tool_schemas": [{"name": "read_file", "tokens": 500}],
            "cache_read_tokens": 1_000,
            "messages": [
                {"role": "user", "content": "Inspect module", "tokens": 200},
                {"role": "assistant", "content": "Reading file", "tokens": 300},
                {"role": "tool", "tool": "read_file", "tokens": 1_500},
                {
                    "role": "user",
                    "content": "Screenshot attached",
                    "tokens": 100,
                    "attachments": [{"kind": "image", "width": 1024, "height": 512}],
                },
            ],
        }
    )
    assert res["plugin_id"] == PLUGIN_ID
    b = res["buckets"]
    assert b["system"] > 0
    assert b["tool_schemas"] == 500
    assert b["user"] == 300
    assert b["assistant"] == 300
    assert b["tool"] == 1_500
    assert b["attachment"] == 85 + 2 * 1 * 170
    assert b["cache"] == 1_000
    assert res["active_tokens"] == sum(b[k] for k in ("system", "tool_schemas", "user", "assistant", "tool", "attachment"))
    assert res["usable_window_tokens"] == 85_000
    assert not res["over_budget"]
    assert res["top_items"][0]["label"] == "read_file"
    assert res["top_items"][0]["tokens"] == 1_500


def test_analyze_evolution_deltas_and_compaction_event():
    res = analyze_evolution(
        {
            "context_window": 128_000,
            "drop_threshold_tokens": 500,
            "steps": [
                {"turn": 1, "label": "T1", "system": 1000, "user": 200, "assistant": 300, "cache": 0},
                {"turn": 2, "label": "T2", "system": 1000, "user": 400, "assistant": 800, "tool": 4000, "cache": 1200},
                {"turn": 3, "label": "T3", "system": 1000, "user": 500, "assistant": 900, "tool": 600, "cache": 2000},
            ],
        }
    )
    assert res["point_count"] == 3
    assert res["peak_label"] == "T2"
    assert res["peak_tokens"] == 6200
    assert res["series"][1]["net_delta"] == 4700
    assert res["series"][2]["net_delta"] == -3200
    assert res["series"][2]["deltas"]["tool"] == -3400
    assert res["total_reclaimed_tokens"] == 3200
    assert len(res["events"]) == 1
    assert res["events"][0]["kind"] == "compaction"
    assert res["events"][0]["reclaimed_tokens"] == 3200


def test_analyze_evolution_derived_from_messages():
    res = analyze_evolution(
        {
            "messages": [
                {"role": "system", "tokens": 500},
                {"role": "user", "tokens": 100},
                {"role": "assistant", "tokens": 250},
                {"role": "tool", "tokens": 600},
            ]
        }
    )
    assert res["point_count"] == 4
    assert res["start_tokens"] == 500
    assert res["end_tokens"] == 1450
    assert res["series"][2]["output_tokens"] == 250


def test_estimate_cost_profile_peak_and_cache_savings():
    off = estimate_cost(
        {
            "model": "superai-reasoning",
            "is_peak": False,
            "input_tokens": 100_000,
            "cache_read_tokens": 400_000,
            "cache_write_tokens": 50_000,
            "output_tokens": 20_000,
        }
    )
    peak = estimate_cost(
        {
            "model": "superai-reasoning",
            "is_peak": True,
            "input_tokens": 100_000,
            "cache_read_tokens": 400_000,
            "cache_write_tokens": 50_000,
            "output_tokens": 20_000,
        }
    )
    assert off["cost_usd"]["cache_savings"] > 0
    assert off["cache_hit_rate_pct"] == 80.0
    assert peak["applied_multiplier"] == 2.0
    assert peak["cost_usd"]["total"] == pytest.approx(off["cost_usd"]["total"] * 2.0, rel=1e-4)


def test_estimate_cost_custom_rate_card_and_unknown_model():
    custom = estimate_cost(
        {
            "model": "internal-model",
            "rate_card": {"input": 2.0, "cache_read": 0.2, "cache_write": 2.5, "output": 8.0},
            "input_tokens": 500_000,
            "cache_read_tokens": 500_000,
            "output_tokens": 100_000,
        }
    )
    assert custom["cost_usd"]["total"] == pytest.approx(1.0 + 0.1 + 0.8, rel=1e-6)
    with pytest.raises(ValueError, match="Unknown model profile"):
        estimate_cost({"model": "nonexistent-tier", "input_tokens": 100})


def test_detect_bloat_flags_patterns_and_healthy_passes():
    dup_text = "Repeated diagnostic block line. " * 8
    msgs = [
        {"role": "tool", "tool": "dump_logs", "content": dup_text, "tokens": 2600},
        {"role": "user", "content": "check"},
        {"role": "tool", "tool": "dump_logs_copy", "content": dup_text, "tokens": 1500},
    ]
    msgs.extend({"role": "user", "content": f"msg {i}", "tokens": 40} for i in range(12))

    bloat = detect_bloat(
        {
            "context_window": 6000,
            "tool_schemas": [{"name": "mega_tool", "tokens": 2200}],
            "cache_read_tokens": 100,
            "messages": msgs,
        }
    )
    rules = {f["rule"] for f in bloat["findings"]}
    assert "oversized_tool_output" in rules
    assert "duplicate_block" in rules
    assert "stale_tool_output" in rules
    assert "high_window_occupancy" in rules
    assert "heavy_tool_schemas" in rules
    assert "low_cache_hit_rate" in rules
    assert bloat["health_score"] < 50
    assert bloat["estimated_reclaimable_tokens"] > 0

    healthy = detect_bloat(
        {
            "context_window": 200_000,
            "messages": [
                {"role": "system", "tokens": 400},
                {"role": "user", "content": "Hi", "tokens": 10},
                {"role": "assistant", "content": "Hello!", "tokens": 12},
            ],
        }
    )
    assert healthy["alert_count"] == 0
    assert healthy["health_score"] == 100


def test_build_report_integrates_all_sections():
    report = build_report(
        {
            "model": "superai-pro",
            "system_prompt": "Stay concise.",
            "cache_read_tokens": 1500,
            "messages": [
                {"role": "user", "content": "Summarize diff", "tokens": 120},
                {"role": "tool", "tool": "diff", "tokens": 1800},
                {"role": "assistant", "content": "Two lines changed.", "tokens": 90},
            ],
        }
    )
    assert report["plugin_id"] == PLUGIN_ID
    assert "breakdown" in report and "evolution" in report and "cost" in report and "bloat" in report
    assert "Active " in report["summary"]


def test_tool_spec_handle_tool_and_edge_errors():
    assert 4 <= len(TOOL_SPEC) <= 6
    names = {t["name"] for t in TOOL_SPEC}
    assert {"meter_breakdown", "meter_evolution", "meter_estimate_cost", "meter_detect_bloat", "meter_report"} <= names
    for spec in TOOL_SPEC:
        assert spec["inputSchema"]["type"] == "object"

    profiles = handle_tool("meter_list_profiles")
    assert len(profiles["profiles"]) >= 4

    empty = handle_tool("meter_breakdown")
    assert empty["active_tokens"] == 0
    assert empty["occupancy_pct"] == 0.0

    with pytest.raises(ValueError, match="Unknown tool"):
        handle_tool("does_not_exist")
    with pytest.raises(ValueError, match="context_window"):
        handle_tool("meter_breakdown", {"context_window": 0})
    with pytest.raises(ValueError, match="non-negative"):
        handle_tool("meter_estimate_cost", {"input_tokens": -5})


def test_cli_list_tools_invoke_and_invalid_json(capsys):
    rc = main(["--list-tools"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["plugin_id"] == PLUGIN_ID
    assert len(out["tools"]) == len(TOOL_SPEC)

    rc = main(
        [
            "--tool",
            "meter_estimate_cost",
            "--args",
            json.dumps({"model": "superai-mini", "input_tokens": 100_000, "output_tokens": 10_000}),
        ]
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["cost_usd"]["total"] == pytest.approx(0.021, rel=1e-6)

    rc_err = main(["--tool", "meter_breakdown", "--args", "{bad-json"])
    assert rc_err == 1
    assert "error" in capsys.readouterr().err

    rc_profiles = main(["--tool", "meter_list_profiles"])
    assert rc_profiles == 0
    profiles_out = json.loads(capsys.readouterr().out)
    assert any(p["profile_id"] == "superai-standard" for p in profiles_out["profiles"])

    rc_missing = main([])
    assert rc_missing == 2
    capsys.readouterr()


def test_ui_dashboard_zero_external_assets_and_aesthetic():
    html_path = PLUGIN_DIR / "ui" / "index.html"
    assert html_path.is_file()
    html = html_path.read_text(encoding="utf-8")

    # Required SuperAI Minimalist B&W + green accent palette
    for hex_code in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert hex_code in html

    # Interactive SVG & key sections
    assert "<svg" in html
    assert "evolution-svg" in html
    assert "comp-bar" in html
    assert "alert-list" in html

    # Zero external assets or unsafe JS patterns (split literals keep test file audit-clean)
    assert not re.search(r"<script[^>]+src=", html, re.I)
    assert not re.search(r"<link[^>]+href=", html, re.I)
    assert not re.search(r"<iframe", html, re.I)
    forbidden_js = (
        "ev" + "al(",
        "document." + "write(",
        "new " + "Function(",
        "https:" + "//",
    )
    for token in forbidden_js:
        assert token not in html


def test_manifest_exact_14_keys_and_license():
    manifest_path = PLUGIN_DIR / "superai-plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected_keys = {
        "id",
        "slug",
        "name_en",
        "name_zh",
        "version",
        "category",
        "execution_mode",
        "compat",
        "license",
        "intent_tags",
        "summary_en",
        "summary_zh",
        "homepage",
        "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected_keys
    assert manifest["id"] == PLUGIN_ID
    assert manifest["slug"] == PLUGIN_ID
    assert manifest["category"] == "用量与计费"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])

    license_text = (PLUGIN_DIR / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in license_text
    assert "Copyright (c) 2026 SuperAI Open-Source Community" in license_text
