"""Tests for superai-forge-orchestrator plugin."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from src.superai_forge_orchestrator import (
    DEFAULT_CONCURRENCY,
    MAX_CONCURRENCY,
    PLUGIN_ID,
    TOOL_SPEC,
    ActivationPool,
    ForgeOrchestrator,
    evaluate_watermark,
    fingerprint_error,
    handle_tool,
    main,
    plan_gc,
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
    assert manifest["id"] == PLUGIN_ID == "superai-forge-orchestrator"
    assert manifest["category"] == "AGI 架构探索"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])


def test_activation_pool_bounds_and_dedup() -> None:
    assert DEFAULT_CONCURRENCY == 6
    assert MAX_CONCURRENCY == 30
    pool = ActivationPool(limit=99)
    assert pool.limit == 30
    pool.set_limit(2)
    assert pool.acquire("w1")["accepted"] is True
    assert pool.acquire("w1")["code"] == "E_ALREADY_ACTIVE"
    assert pool.acquire("w2")["accepted"] is True
    assert pool.acquire("w3")["code"] == "E_CAPACITY_FULL"
    assert pool.release("w1") is True
    assert pool.acquire("w3")["accepted"] is True


def test_relay_epoch_handoff_and_stale_guard() -> None:
    orch = ForgeOrchestrator()
    orch.relay_enqueue("t1", "First request", goal="Build orchestrator")
    orch.relay_enqueue("t1", "Second request")
    ep1 = orch.relay_begin("t1", "ctrl-1")
    assert ep1["ok"] is True and ep1["epoch"] == 1
    assert len(ep1["messages"]) == 2

    stale = orch.relay_commit("t1", 99, {"summary": "nope"})
    assert stale["ok"] is False and stale["code"] == "E_STALE_EPOCH"

    committed = orch.relay_commit("t1", 1, {"summary": "Acked msg 1", "acknowledged_through": 1})
    assert committed["ok"] is True
    assert committed["remaining_inbox"] == 1

    ep2 = orch.relay_begin("t1", "ctrl-2")
    assert ep2["epoch"] == 2
    assert len(orch.teams["t1"]["relay"]["controllers"]) == 1


def test_review_gated_workboard_and_pause() -> None:
    orch = ForgeOrchestrator()
    orch.control("t1", "concurrency", 2)
    orch.work_add("t1", "T1", "Task 1", scope="src/a.py")
    orch.work_add("t1", "T2", "Task 2", scope="src/b.py")
    orch.control("t1", "pause")
    assert orch.work_dispatch("t1", "T1", "w1")["code"] == "E_PAUSED"
    orch.control("t1", "resume")

    assert orch.work_dispatch("t1", "T1", "w1")["ok"] is True
    rep = orch.work_report("t1", "T1", "Done locally")
    assert rep["task"]["status"] == "review"
    rev = orch.work_review("t1", "T1", approved=True, note="Verified")
    assert rev["task"]["status"] == "completed"

    # Reject path files an incident automatically
    orch.work_dispatch("t1", "T2", "w2")
    orch.work_report("t1", "T2", "Needs fix")
    rej = orch.work_review("t1", "T2", approved=False, note="Missing test coverage")
    assert rej["task"]["status"] == "failed"
    assert len(orch.teams["t1"]["incidents"]) == 1


def test_watermark_thresholds_and_cooldown_compaction() -> None:
    low = evaluate_watermark(80000, 200000, now_sec=1000.0)
    assert low["action"] == "ok"
    mid = evaluate_watermark(140000, 200000, now_sec=1000.0)
    assert mid["action"] == "compact_now" and mid["compact_eligible"] is True
    cool = evaluate_watermark(140000, 200000, last_compact_at=900.0, now_sec=1000.0)
    assert cool["action"] == "compact_cooldown" and cool["compact_eligible"] is False
    high = evaluate_watermark(180000, 200000, now_sec=1000.0)
    assert high["action"] == "handoff_required" and high["handoff_recommended"] is True

    orch = ForgeOrchestrator()
    res1 = orch.update_watermark("t1", "lead", "lead-1", used_tokens=150000, auto_compact=True, now_sec=1000.0)
    assert res1["compacted"] is True and res1["meter"]["watermark_pct"] < 65.0
    res2 = orch.update_watermark("t1", "lead", "lead-1", used_tokens=150000, auto_compact=True, now_sec=1050.0)
    assert res2["compacted"] is False and res2["meter"]["action"] == "compact_cooldown"


def test_gc_planner_respects_grace_and_keep_terminal() -> None:
    team = {
        "relay": {
            "controller_id": "live-ctrl",
            "work": [
                {"child_id": f"w-{i}", "status": "completed", "ended_at": 100.0 + i, "gc": {}}
                for i in range(25)
            ] + [{"child_id": "w-review", "status": "review", "ended_at": 10.0, "gc": {}}],
            "controllers": [{"child_id": "live-ctrl", "ended_at": 10.0, "gc": {}}],
        }
    }
    plan = plan_gc(team, now_sec=5000.0, drain_grace_sec=120.0, archive_grace_sec=1800.0, keep_terminal=20)
    assert plan["terminal_total"] == 26
    assert "live-ctrl" not in plan["drain"]
    assert "w-review" not in plan["drain"]
    assert len(plan["drain"]) == 5
    assert len(plan["archive"]) == 5


def test_reap_timeouts_and_persistence(tmp_path: Path) -> None:
    orch = ForgeOrchestrator(store_dir=tmp_path)
    orch.work_add("team-p", "T1", "Slow worker")
    orch.work_dispatch("team-p", "T1", "w-slow")
    orch.teams["team-p"]["relay"]["work"][0]["started_at"] = 1.0
    reap_res = orch.control("team-p", "reap", now_sec=5000.0)
    assert reap_res["reaped_tasks"] == ["T1"]

    reloaded = ForgeOrchestrator(store_dir=tmp_path)
    assert reloaded.teams["team-p"]["relay"]["work"][0]["status"] == "failed"


def test_incident_dedup_reopen_and_lessons_selection() -> None:
    fp1 = fingerprint_error("timeout", "Worker 12 failed at alpha/beta/gamma.py id=1234abcd")
    fp2 = fingerprint_error("timeout", "Worker 99 failed at x/y/z.py id=deadbeef")
    assert fp1 == fp2

    orch = ForgeOrchestrator()
    i1 = orch.record_incident("t1", "timeout", "Worker 12 timed out")["incident"]
    i2 = orch.record_incident("t1", "timeout", "Worker 99 timed out")["incident"]
    assert i1["id"] == i2["id"] and i2["count"] == 2

    orch.resolve_incident("t1", i1["id"], "fixed", note="Added retry")
    i3 = orch.record_incident("t1", "timeout", "Worker 5 timed out")["incident"]
    assert i3["status"] == "open" and i3["reopened"] == 1

    # Exceed MAX_REPAIR_ATTEMPTS (3) -> escalates to needs_human
    for _ in range(4):
        last = orch.resolve_incident("t1", i1["id"], "fixing")["incident"]
    assert last["status"] == "needs_human"

    orch.add_lesson("t1", fp1, "Worker missed timeout fence", "Reap stale slots after 25m", ["pool.py"])
    orch.add_lesson("t1", "other:fp", "Unrelated issue", "Ignore", ["misc.py"])
    picked = orch.select_lessons("t1", query="timeout fence", fingerprint=fp1, limit=3)
    assert len(picked["lessons"]) == 1
    assert "Reap stale slots" in picked["text"]


def test_tool_spec_handle_tool_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert {t["name"] for t in TOOL_SPEC} == {
        "forge_relay",
        "forge_workboard",
        "forge_control",
        "forge_compact",
        "forge_incident",
        "forge_lessons",
    }
    store = str(tmp_path)
    assert handle_tool("forge_control", {"team_id": "mcp", "action": "concurrency", "value": 10, "store_dir": store})["concurrency"] == 10
    assert handle_tool("forge_relay", {"team_id": "mcp", "op": "enqueue", "message": "go", "store_dir": store})["ok"] is True
    assert handle_tool("forge_workboard", {"team_id": "mcp", "op": "add", "task_id": "T1", "subject": "Check", "store_dir": store})["ok"] is True
    assert handle_tool("forge_compact", {"team_id": "mcp", "used_tokens": 100000, "store_dir": store})["ok"] is True
    assert handle_tool("forge_incident", {"team_id": "mcp", "op": "list", "store_dir": store})["ok"] is True
    assert handle_tool("forge_lessons", {"team_id": "mcp", "op": "select", "query": "test", "store_dir": store})["ok"] is True
    assert handle_tool("unknown_tool")["code"] == "E_UNKNOWN_TOOL"

    assert main(["--list-tools"]) == 0
    assert json.loads(capsys.readouterr().out)["plugin_id"] == PLUGIN_ID
    assert main(["--tool", "forge_control", "--args", "{bad"]) == 1


def test_ui_minimalist_and_zero_external_assets() -> None:
    html = (PLUGIN_DIR / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert "limitSlider" in html and 'max="30"' in html
    assert not re.search(r"<script[^>]+src=", html, flags=re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=", html, flags=re.IGNORECASE)
    assert not re.search(r"<iframe\b", html, flags=re.IGNORECASE)
    assert ("ev" + "al" + "(") not in html
    assert ("document." + "write") not in html
    assert "https://" not in html
    assert "http://" not in html
