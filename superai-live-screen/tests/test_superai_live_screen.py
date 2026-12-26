"""Tests for superai-live-screen."""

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
    gate_keyframes,
    handle_tool,
    main,
    pack_contact_sheet,
    parse_region,
    run_pipeline,
    score_frame_pair,
    tune_thresholds,
)


def _solid_rgb(w: int, h: int, color: tuple[int, int, int]) -> dict:
    return {"width": w, "height": h, "rgb": list(color) * (w * h)}


def test_score_frame_pair_identical_hue_shift_and_dark_gain():
    same = score_frame_pair(
        {
            "prev_frame": _solid_rgb(8, 8, (120, 120, 120)),
            "cur_frame": _solid_rgb(8, 8, (120, 120, 120)),
        }
    )
    assert same["raw_score"] == 0.0
    assert same["mad"] == 0.0
    assert same["ssim"] == pytest.approx(1.0, rel=1e-4)
    assert not same["is_cut"]
    assert same["is_noise"]

    # Equiluminant red -> green shift: luminance MAD is small, HSV detects strong change
    color_shift = score_frame_pair(
        {
            "prev_frame": _solid_rgb(8, 8, (180, 40, 40)),
            "cur_frame": _solid_rgb(8, 8, (40, 180, 40)),
            "cut_threshold": 12.0,
        }
    )
    assert color_shift["raw_score"] > 20.0
    assert color_shift["is_cut"]

    # Dark scene boost triggers when raw >= noise_floor and brightness < REF_LUMA
    dark_diff = score_frame_pair(
        {
            "prev_frame": _solid_rgb(8, 8, (20, 20, 20)),
            "cur_frame": _solid_rgb(8, 8, (45, 45, 45)),
            "normalize": True,
        }
    )
    assert dark_diff["brightness_gain"] > 1.5
    assert dark_diff["normalized_score"] > dark_diff["raw_score"]


def test_score_frame_pair_letterbox_and_grayscale_2d():
    prev = [[0] * 6] + [[100] * 6 for _ in range(4)] + [[0] * 6]
    cur = [[0] * 6] + [[140] * 6 for _ in range(4)] + [[0] * 6]
    res = score_frame_pair({"prev_frame": {"luma": prev}, "cur_frame": {"luma": cur}})
    assert res["letterbox_fraction"] == pytest.approx(2 / 6, abs=0.01)
    assert res["normalized_score"] > res["raw_score"]
    assert res["ssim"] < 1.0


def test_gate_keyframes_cuts_cooldown_heartbeat_and_dedup():
    # Pixel frames where F2 is identical to F1 (duplicate), F3 changes strongly (cut)
    f1 = _solid_rgb(4, 4, (50, 50, 50))
    f2 = _solid_rgb(4, 4, (50, 50, 50))
    f3 = _solid_rgb(4, 4, (220, 40, 40))
    f4 = _solid_rgb(4, 4, (220, 40, 40))
    frames = [
        {"label": "F1", "timestamp": 0.0, **f1},
        {"label": "F2", "timestamp": 0.6, **f2},
        {"label": "F3", "timestamp": 1.2, **f3},
        {"label": "F4", "timestamp": 1.4, **f4},  # cooldown
        {"label": "F5", "timestamp": 7.0, **f4},  # heartbeat
    ]
    res = gate_keyframes({"frames": frames, "cut_threshold": 12.0, "min_gap_sec": 0.5, "heartbeat_sec": 5.0})
    kept_reasons = [(k["label"], k["reason"]) for k in res["kept"]]
    assert ("F1", "initial") in kept_reasons
    assert ("F3", "cut") in kept_reasons
    assert ("F5", "heartbeat") in kept_reasons
    assert res["dropped_breakdown"]["cooldown"] >= 1
    assert res["reduction_pct"] > 0


def test_gate_keyframes_density_tier_escalation():
    frames = [{"label": f"F{i}", "timestamp": i * 0.25, "score": 25.0} for i in range(12)]
    res = gate_keyframes(
        {
            "frames": frames,
            "cut_threshold": 10.0,
            "min_gap_sec": 0.2,
            "fps": 4.0,
            "tier_curve": "perceptual",
        }
    )
    assert res["kept_count"] >= 8
    assert max(k["tier"] for k in res["kept"]) >= 3


def test_parse_region_portrait_landscape_and_errors():
    portrait = parse_region({"region": "10,20,1080,1920", "quality": "high"})
    assert portrait["orientation"] == "portrait"
    assert portrait["cell_height"] == 1280
    assert portrait["cell_width"] == 720
    assert portrait["single_frame_token_est"] > 85

    landscape = parse_region({"region": "0 0 1920 1080", "quality": "standard"})
    assert landscape["orientation"] == "landscape"
    assert landscape["cell_width"] == 1066

    with pytest.raises(ValueError, match="expected 4"):
        parse_region({"region": "0,0,100"})
    with pytest.raises(ValueError, match="w/h must be > 0"):
        parse_region({"region": "0,0,0,100"})
    with pytest.raises(ValueError, match="Unknown quality"):
        parse_region({"region": "0,0,100,100", "quality": "mega"})


def test_pack_contact_sheet_grid_and_shelf_modes():
    items = [{"label": f"K{i + 1}", "tier": 2 if i < 4 else 3, "timestamp": i} for i in range(6)]
    shelf = pack_contact_sheet({"frames": items, "mode": "shelf", "canvas_width": 1280, "canvas_height": 720})
    assert shelf["page_count"] >= 1
    assert shelf["total_tiles"] == 6
    assert 0 < shelf["avg_fill_pct"] <= 100.0

    grid = pack_contact_sheet({"frames": items[:4], "mode": "grid", "canvas_width": 1280, "canvas_height": 720})
    assert grid["page_count"] == 1
    assert grid["pages"][0]["cols"] == 2
    assert grid["pages"][0]["rows"] == 2
    assert grid["pages"][0]["fill_pct"] == 100.0

    empty = pack_contact_sheet({"frames": [], "mode": "grid"})
    assert empty["page_count"] == 0


def test_tune_thresholds_and_run_pipeline():
    scores = [0, 1, 2, 15, 1, 0.5, 22, 3, 1, 10, 0.4, 28, 2, 1, 0.8, 17]
    frames = [{"label": f"F{i + 1}", "timestamp": i * 0.6, "score": s} for i, s in enumerate(scores)]

    tuned = tune_thresholds({"frames": frames, "target_keep_ratio": 0.25})
    assert tuned["recommended"] is not None
    assert len(tuned["sweep"]) >= 5

    pipe = run_pipeline({"frames": frames, "cut_threshold": 12.0, "layout_mode": "shelf"})
    assert pipe["plugin_id"] == PLUGIN_ID
    assert pipe["token_efficiency"]["savings_pct"] > 50.0
    assert "Kept " in pipe["summary"]


def test_tool_spec_handle_tool_and_validation_errors():
    assert 4 <= len(TOOL_SPEC) <= 6
    names = {t["name"] for t in TOOL_SPEC}
    assert {
        "screen_diff_frames",
        "screen_gate_keyframes",
        "screen_pack_sheet",
        "screen_tune_thresholds",
        "screen_parse_region",
        "screen_run_pipeline",
    } == names

    res = handle_tool("screen_parse_region", {"region": "0,0,640,480"})
    assert res["orientation"] == "landscape"

    with pytest.raises(ValueError, match="Unknown tool"):
        handle_tool("bad_tool")
    with pytest.raises(ValueError, match="dimensions must match"):
        handle_tool(
            "screen_diff_frames",
            {"prev_frame": _solid_rgb(2, 2, (0, 0, 0)), "cur_frame": _solid_rgb(3, 3, (0, 0, 0))},
        )


def test_cli_list_tools_invoke_and_errors(capsys):
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID
    assert len(listed["tools"]) == 6

    rc = main(["--tool", "screen_parse_region", "--args", '{"region":"0,0,1080,1920","quality":"low"}'])
    assert rc == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["cell_height"] == 800

    assert main(["--tool", "screen_parse_region", "--args", "{broken"]) == 1
    assert "error" in capsys.readouterr().err

    assert main([]) == 2
    capsys.readouterr()


def test_ui_dashboard_aesthetic_and_zero_external_assets():
    html_path = PLUGIN_DIR / "ui" / "index.html"
    assert html_path.is_file()
    html = html_path.read_text(encoding="utf-8")

    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html

    assert "delta-svg" in html
    assert "sheet-svg" in html
    assert "cut-slider" in html
    assert not re.search(r"<script[^>]+src=", html, re.I)
    assert not re.search(r"<link[^>]+href=", html, re.I)
    assert not re.search(r"<iframe", html, re.I)
    for tok in ("ev" + "al(", "document." + "write(", "new " + "Function(", "https:" + "//"):
        assert tok not in html


def test_manifest_exact_14_keys_and_license():
    manifest = json.loads((PLUGIN_DIR / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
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
    assert set(manifest.keys()) == expected
    assert manifest["id"] == PLUGIN_ID
    assert manifest["slug"] == PLUGIN_ID
    assert manifest["category"] == "视觉与多模态"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12

    lic = (PLUGIN_DIR / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in lic
    assert "Copyright (c) 2026 SuperAI Open-Source Community" in lic
