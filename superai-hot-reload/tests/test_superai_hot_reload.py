"""Tests for superai-hot-reload."""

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
    check_session_guard,
    execute_reload,
    handle_tool,
    main,
    manage_snapshots,
    plan_reload_dag,
    probe_health,
    validate_origin,
)


def _sample_modules() -> list[dict]:
    return [
        {"id": "core", "version": "1.0.0", "revision": "r1", "depends_on": []},
        {"id": "store", "version": "1.1.0", "revision": "r2", "depends_on": ["core"]},
        {"id": "ui", "version": "2.0.0", "revision": "r3", "depends_on": ["store"]},
        {"id": "old-addon", "version": "0.5.0", "revision": "r1", "status": "removed"},
    ]


def test_plan_reload_dag_order_cycle_and_missing():
    plan = plan_reload_dag({"modules": _sample_modules()})
    assert plan["rehearsal_ok"]
    assert plan["reload_order"] == ["core", "store", "ui"]
    assert plan["teardown_order"] == ["ui", "store", "core"]
    assert plan["left_out"] == ["old-addon"]

    # Targeted downstream expansion
    targeted = plan_reload_dag({"modules": _sample_modules(), "target_ids": ["store"]})
    assert targeted["reload_order"] == ["store", "ui"]

    # Cycle detection
    cyclic = plan_reload_dag(
        {
            "modules": [
                {"id": "a", "depends_on": ["b"]},
                {"id": "b", "depends_on": ["a"]},
            ]
        }
    )
    assert not cyclic["rehearsal_ok"]
    assert cyclic["cycle_nodes"] == ["a", "b"]

    # Missing dependency & broken required module
    broken = plan_reload_dag(
        {
            "modules": [
                {"id": "x", "depends_on": ["missing-mod"], "status": "broken", "required": True},
            ]
        }
    )
    assert not broken["rehearsal_ok"]
    assert broken["broken_required"] == ["x"]
    assert broken["missing_dependencies"] == [{"module": "x", "missing": "missing-mod"}]


def test_validate_origin_loopback_allowlist_and_rejects():
    assert validate_origin({"origin": "http://localhost:3000"})["allowed"]
    assert validate_origin({"origin": "https://studio.local"})["allowed"]

    ok_wild = validate_origin({"origin": "https://app.internal.example", "trusted_hosts": ["*.internal.example"]})
    assert ok_wild["allowed"]

    ok_port = validate_origin({"origin": "https://proxy.lan:8443", "trusted_hosts": ["proxy.lan:8443"]})
    assert ok_port["allowed"]
    bad_port = validate_origin({"origin": "https://proxy.lan:9999", "trusted_hosts": ["proxy.lan:8443"]})
    assert not bad_port["allowed"]

    # Bare '*' must be ignored and reported
    bare_star = validate_origin({"origin": "https://untrusted.example", "trusted_hosts": ["*"]})
    assert not bare_star["allowed"]
    assert bare_star["rejected_patterns"]

    # Cross-origin and missing header rejected
    assert not validate_origin({"origin": "http://localhost:3000", "same_origin": False})["allowed"]
    assert not validate_origin({"origin": "http://localhost:3000", "has_reload_header": False})["allowed"]


def test_check_session_guard_human_and_agent_rules():
    ok_human = check_session_guard(
        {"initiator": "human", "running_turns": 2, "running_terminals": 1, "draft_chars": 120}
    )
    assert ok_human["allowed"]
    assert ok_human["preserved_state"]["running_turns"] == 2
    assert ok_human["effective_actions"]["rebuild_interface"] is True

    # Agent blocked by default and by active subagents
    blocked_agent = check_session_guard(
        {"initiator": "agent", "allow_agent_reload": False, "running_subagents": 2}
    )
    assert not blocked_agent["allowed"]
    codes = {b["code"] for b in blocked_agent["blockers"]}
    assert {"agent_disabled", "subagents_active"} <= codes

    # Allowed agent swaps code only, does not rebuild UI
    ok_agent = check_session_guard({"initiator": "agent", "allow_agent_reload": True, "rebuild_interface": True})
    assert ok_agent["allowed"]
    assert ok_agent["effective_actions"]["swap_plugin_code"] is True
    assert ok_agent["effective_actions"]["rebuild_interface"] is False

    # UI blockers: unsaved changes, draft attachments, open modal, unreadable flags
    blocked_ui = check_session_guard(
        {"unsaved_changes": True, "draft_attachments": 1, "open_modal": True, "flags_readable": False}
    )
    ui_codes = {b["code"] for b in blocked_ui["blockers"]}
    assert {"unsaved_changes", "draft_attachments", "modal_open", "flags_unreadable"} <= ui_codes


def test_probe_health_tiers():
    good = probe_health({"event_loop_lag_ms": 10, "memory_mb": 140, "baseline_memory_mb": 120, "frame_p95_ms": 14})
    assert good["status"] == "healthy"
    assert good["health_score"] == 100

    warn = probe_health({"event_loop_lag_ms": 80, "memory_mb": 240, "baseline_memory_mb": 120, "frame_p95_ms": 32})
    assert warn["status"] == "degraded"

    crit = probe_health(
        {"event_loop_lag_ms": 210, "memory_mb": 420, "baseline_memory_mb": 120, "frame_p95_ms": 65, "error_count": 6}
    )
    assert crit["status"] == "critical"
    assert crit["health_score"] < 50


def test_snapshots_and_rollback_lifecycle():
    manage_snapshots({"action": "reset"})
    created = manage_snapshots({"action": "create", "modules": _sample_modules(), "note": "baseline"})
    snap_id = created["snapshot"]["snapshot_id"]
    listed = manage_snapshots({"action": "list"})
    assert listed["snapshot_count"] == 1

    rb = manage_snapshots({"action": "rollback", "snapshot_id": snap_id})
    assert rb["restored_snapshot_id"] == snap_id
    assert rb["page_generation"] == 2

    with pytest.raises(ValueError, match="not found"):
        manage_snapshots({"action": "rollback", "snapshot_id": "missing-snap"})


def test_execute_reload_success_blocked_and_auto_rollback():
    manage_snapshots({"action": "reset"})
    ok = execute_reload({"modules": _sample_modules(), "health_probe": {"event_loop_lag_ms": 12}})
    assert ok["status"] == "reloaded"
    assert not ok["rolled_back"]
    assert ok["reloaded_modules"] == ["core", "store", "ui"]

    rb = execute_reload({"modules": _sample_modules(), "simulate_probe_failure": True})
    assert rb["status"] == "rolled_back"
    assert rb["rolled_back"] is True

    blocked = execute_reload({"modules": _sample_modules(), "guard": {"unsaved_changes": True}})
    assert blocked["status"] == "blocked"
    assert not blocked["rolled_back"]


def test_tool_spec_handle_tool_and_errors():
    assert 4 <= len(TOOL_SPEC) <= 6
    names = {t["name"] for t in TOOL_SPEC}
    assert {
        "reload_plan_dag",
        "reload_check_guard",
        "reload_execute",
        "reload_snapshot_rollback",
        "reload_health_probe",
        "reload_validate_origin",
    } == names

    res = handle_tool("reload_health_probe", {"event_loop_lag_ms": 5})
    assert res["status"] == "healthy"

    with pytest.raises(ValueError, match="Unknown tool"):
        handle_tool("unknown_tool")
    with pytest.raises(ValueError, match="JSON object"):
        handle_tool("reload_health_probe", "not-a-dict")  # type: ignore[arg-type]


def test_cli_list_tools_invoke_and_errors(capsys):
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID
    assert len(listed["tools"]) == 6

    rc = main(["--tool", "reload_validate_origin", "--args", '{"origin":"http://localhost:8080"}'])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["allowed"] is True

    assert main(["--tool", "reload_health_probe", "--args", "{bad"]) == 1
    assert "error" in capsys.readouterr().err

    assert main([]) == 2
    capsys.readouterr()


def test_ui_dashboard_aesthetic_and_zero_external_assets():
    html = (PLUGIN_DIR / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert "dag-svg" in html
    assert "latency-svg" in html
    assert "reload-btn" in html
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
    assert manifest["category"] == "开发与运行时"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12

    lic = (PLUGIN_DIR / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in lic
    assert "Copyright (c) 2026 SuperAI Open-Source Community" in lic
