"""Tests for superai-win-computer-use plugin."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from src.superai_win_computer_use import (
    PLUGIN_ID,
    RUNTIME_ID_TTL_SEC,
    SUPPORTED_ACTIONS,
    TOOL_SPEC,
    WinComputerUseEngine,
    build_action_envelope,
    classify_window_safety,
    handle_tool,
    main,
    map_image_to_screen,
    match_ocr_boxes,
    plan_capture_region,
    scale_point,
)


def test_manifest_schema_contract() -> None:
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
    assert manifest["id"] == PLUGIN_ID == "superai-win-computer-use"
    assert manifest["category"] == "WSL 与 Windows 互操作"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])


def test_dpi_scaling_and_image_to_screen() -> None:
    scaled = scale_point(500, 300, source_scale=1.0, target_scale=1.5)
    assert scaled["x"] == 750 and scaled["y"] == 450

    clamped = scale_point(9999, 9999, source_scale=1.0, target_scale=1.0, clamp=True)
    assert clamped["x"] == 1919 and clamped["y"] == 1079

    mapped = map_image_to_screen(200, 100, {"x": 100, "y": 50, "width": 800, "height": 600}, image_scale=0.5)
    assert mapped["screen_x"] == 500 and mapped["screen_y"] == 250


def test_uia_observe_filters_caps_and_ttl_cache(tmp_path: Path) -> None:
    tree = [
        {
            "runtime_id": "win-root",
            "role": "window",
            "name": "Editor",
            "children": [
                {"runtime_id": "btn-save", "role": "button", "name": "Save File", "automation_id": "saveBtn", "enabled": True},
                {"runtime_id": "btn-off", "role": "button", "name": "Save As", "enabled": False},
            ],
        }
    ]
    engine = WinComputerUseEngine(store_dir=tmp_path)
    res = engine.observe_tree(tree, role="button", name_contains="save", enabled_only=True, now_sec=100.0)
    assert res["ok"] is True
    assert res["match_count"] == 1
    assert res["matches"][0]["runtime_id"] == "btn-save"
    assert res["verification"] == "observed"

    # Fresh runtime ID allowed
    act_ok = engine.execute_action("click", element_id="btn-save", window_title="Editor", now_sec=150.0)
    assert act_ok["ok"] is True and act_ok["envelope"]["quiet_lease"] is True

    # Stale runtime ID rejected after TTL
    act_stale = engine.execute_action("click", element_id="btn-save", window_title="Editor", now_sec=100.0 + RUNTIME_ID_TTL_SEC + 5.0)
    assert act_stale["ok"] is False and act_stale["code"] == "E_STALE_ELEMENT_ID"


def test_ocr_matching_and_capture_region_planner() -> None:
    boxes = [
        {"text": "Confirm Order", "confidence": 0.92, "x": 100, "y": 200, "width": 80, "height": 20},
        {"text": "Confirm Order", "confidence": 0.30, "x": 0, "y": 0, "width": 40, "height": 10},
    ]
    res = match_ocr_boxes(boxes, "confirm", min_confidence=0.6)
    assert res["verification"] == "observed"
    assert res["match_count"] == 1
    assert res["matches"][0]["center"] == {"x": 140, "y": 210}

    miss = match_ocr_boxes(boxes, "nonexistent", min_confidence=0.6)
    assert miss["verification"] == "inconclusive" and miss["match_count"] == 0

    cap = plan_capture_region("crop", crop={"x": 0, "y": 0, "width": 1600, "height": 900}, max_dim=800, tile_size=400)
    assert cap["image_scale"] == 0.5
    assert cap["output_size"] == {"width": 800, "height": 450}
    assert len(cap["tiles"]) == 12


def test_safety_gate_blocked_confirm_and_action_validation() -> None:
    assert classify_window_safety("Password Manager Vault")["tier"] == "blocked"
    assert classify_window_safety("Online Banking Checkout")["tier"] == "confirm"
    assert classify_window_safety("Code Editor")["tier"] == "allow"

    blocked = build_action_envelope("click", x=10, y=10, window_title="Security Prompt UAC")
    assert blocked["ok"] is False and blocked["code"] == "E_BLOCKED_WINDOW"

    needs_conf = build_action_envelope("click", x=10, y=10, window_title="Account Billing Settings")
    assert needs_conf["ok"] is False and needs_conf["code"] == "E_CONFIRM_REQUIRED"

    with_conf = build_action_envelope("click", x=10, y=10, window_title="Account Billing Settings", confirm=True)
    assert with_conf["ok"] is True

    assert build_action_envelope("hotkey", hotkey="ctrl+s")["envelope"]["hotkey"] == ["CTRL", "S"]
    assert build_action_envelope("click")["code"] == "E_MISSING_TARGET"
    assert build_action_envelope("type", text="")["code"] == "E_EMPTY_TEXT"
    assert build_action_envelope("teleport")["code"] == "E_UNSUPPORTED_ACTION"
    assert len(SUPPORTED_ACTIONS) >= 9


def test_rate_limit_and_persistence(tmp_path: Path) -> None:
    engine = WinComputerUseEngine(store_dir=tmp_path, rate_limit_per_min=2)
    assert engine.execute_action("click", x=10, y=10, now_sec=100.0)["ok"] is True
    assert engine.execute_action("click", x=20, y=20, now_sec=101.0)["ok"] is True
    limited = engine.execute_action("click", x=30, y=30, now_sec=102.0)
    assert limited["ok"] is False and limited["code"] == "E_RATE_LIMITED"

    reloaded = WinComputerUseEngine(store_dir=tmp_path)
    assert reloaded.status()["ledger_entries"] == 2


def test_tool_spec_handle_tool_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert {t["name"] for t in TOOL_SPEC} == {
        "wcu_observe",
        "wcu_ocr_match",
        "wcu_scale_coords",
        "wcu_plan_capture",
        "wcu_action",
        "wcu_ledger",
    }
    store = str(tmp_path)
    assert handle_tool("wcu_observe", {"elements": [{"role": "button", "name": "OK"}], "store_dir": store})["ok"] is True
    assert handle_tool("wcu_ocr_match", {"boxes": [{"text": "OK", "confidence": 0.9, "x": 1, "y": 2, "width": 10, "height": 10}], "query": "OK"})["ok"] is True
    assert handle_tool("wcu_scale_coords", {"x": 100, "y": 100, "target_scale": 1.25})["x"] == 125
    assert handle_tool("wcu_plan_capture", {"mode": "full_screen"})["ok"] is True
    assert handle_tool("wcu_action", {"action": "click", "x": 50, "y": 50, "store_dir": store})["ok"] is True
    assert handle_tool("wcu_ledger", {"store_dir": store})["ledger_entries"] == 1
    assert handle_tool("unknown")["code"] == "E_UNKNOWN_TOOL"

    assert main(["--list-tools"]) == 0
    assert json.loads(capsys.readouterr().out)["plugin_id"] == PLUGIN_ID
    assert main(["--tool", "wcu_action", "--args", "{broken"]) == 1


def test_no_ui_and_zero_forbidden_imports() -> None:
    assert not (PLUGIN_DIR / "ui" / "index.html").exists()
    source = (PLUGIN_DIR / "src" / "superai_win_computer_use.py").read_text(encoding="utf-8")
    for mod in ("import sub" + "process", "import c" + "types", "import ur" + "llib", "import req" + "uests", "import soc" + "ket"):
        assert mod not in source
