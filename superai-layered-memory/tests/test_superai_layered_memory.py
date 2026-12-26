"""Tests for superai-layered-memory plugin."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_layered_memory import (
    LAYERS,
    PLUGIN_ID,
    STRATEGIES,
    TOOL_SPEC,
    LayeredMemoryEngine,
    handle_tool,
    main,
    redact_secrets,
)


def test_store_and_recall_across_layers() -> None:
    engine = LayeredMemoryEngine()
    w = handle_tool(
        "layered_memory_store",
        {
            "layer": "working",
            "title": "Concise Style",
            "content": "Always provide concise bullet summaries with [[verification]].",
            "tags": ["style"],
            "importance": 0.95,
        },
        engine=engine,
    )
    assert w["ok"] is True
    assert w["entry"]["layer"] == "working"
    assert "verification" in w["entry"]["entities"]

    e = handle_tool(
        "layered_memory_store",
        {
            "layer": "episodic",
            "title": "架构评审记录",
            "content": "讨论了分层记忆与上下文视图的确定性摘要方案 #架构",
            "tags": ["meeting"],
            "importance": 0.8,
        },
        engine=engine,
    )
    assert e["ok"] is True

    res_en = handle_tool("layered_memory_recall", {"query": "concise summaries", "layers": ["working"]}, engine=engine)
    assert res_en["ok"] is True
    assert res_en["total_matches"] == 1
    assert res_en["results"][0]["id"] == w["entry"]["id"]

    res_zh = handle_tool("layered_memory_recall", {"query": "上下文视图"}, engine=engine)
    assert res_zh["ok"] is True
    assert res_zh["results"][0]["id"] == e["entry"]["id"]


def test_secret_redaction_and_revision_fencing() -> None:
    fake_secret = "password=" + "ExamplePassValue987654"
    redacted, count = redact_secrets(f"Config uses {fake_secret}")
    assert count == 1
    assert "[REDACTED]" in redacted
    assert "ExamplePassValue987654" not in redacted

    engine = LayeredMemoryEngine()
    first = handle_tool(
        "layered_memory_store",
        {"layer": "semantic", "title": "Auth Note", "content": f"Note: {fake_secret}"},
        engine=engine,
    )
    assert first["ok"] is True
    assert first["secrets_redacted"] == 1
    assert "ExamplePassValue987654" not in first["entry"]["content"]

    stale = handle_tool(
        "layered_memory_store",
        {
            "layer": "semantic",
            "title": "Stale Update",
            "content": "Should be rejected",
            "expected_revision": "semantic-r0",
        },
        engine=engine,
    )
    assert stale["ok"] is False
    assert stale["error"] == "revision_mismatch"


def test_archive_and_delete_entry_cleans_links() -> None:
    engine = LayeredMemoryEngine()
    a = engine.store({"layer": "episodic", "title": "Event A", "content": "Initial investigation"})
    b = engine.store({"layer": "semantic", "title": "Fact B", "content": "Confirmed root cause"})
    lnk = engine.link({"source_id": a["entry"]["id"], "target_id": b["entry"]["id"], "relation": "supports"})
    assert lnk["ok"] is True

    recalled = engine.recall({"query": "investigation", "include_related": True})
    assert any(item["id"] == b["entry"]["id"] for item in recalled["related"])

    arch = engine.store({"operation": "archive", "entry_id": a["entry"]["id"]})
    assert arch["ok"] is True
    assert engine.recall({"query": "investigation"})["total_matches"] == 0
    assert engine.recall({"query": "investigation", "include_archived": True})["total_matches"] == 1

    deleted = engine.store({"operation": "delete", "entry_id": a["entry"]["id"]})
    assert deleted["ok"] is True
    assert engine.link({"operation": "list"})["count"] == 0


def test_compose_view_strategies_and_extensions() -> None:
    engine = LayeredMemoryEngine()
    for layer in LAYERS:
        engine.store(
            {
                "layer": layer,
                "title": f"{layer} item",
                "content": f"Durable sample content for the {layer} memory layer. " * 6,
                "importance": 0.85,
            }
        )

    layered = engine.compose_view({"strategy": "layered", "extensions": ["auto_capture", "unknown_ext"]})
    assert layered["ok"] is True
    assert layered["immutable"] is True
    assert layered["resident_layers"] == ["working"]
    assert len(layered["routes"]) == 4
    assert "capture" in layered["guidance"]
    assert any(d["code"] == "unknown_extension" for d in layered["diagnostics"])

    layered_again = engine.compose_view({"strategy": "layered", "extensions": ["auto_capture", "unknown_ext"]})
    assert layered["digest"] == layered_again["digest"]

    general = engine.compose_view({"strategy": "general", "budget": {"max_projection_characters": 1600}})
    assert set(general["resident_layers"]) == set(LAYERS)
    assert general["budget_usage"]["projection_characters_used"] <= 1600

    light = engine.compose_view({"strategy": "light_context", "budget": {"max_projection_characters": 4000}})
    assert light["budget_usage"]["max_projection_characters"] <= 900
    assert len(light["routes"]) <= 2

    capped = engine.compose_view({"strategy": "layered", "extensions": ["budget_cap"], "budget_cap_chars": 300})
    assert capped["budget_usage"]["max_projection_characters"] <= 300

    scoped = engine.compose_view(
        {"strategy": "scoped", "selected_layers": ["semantic", "procedural"], "writable_layers": ["semantic"]}
    )
    assert scoped["selected_layers"] == ["semantic", "procedural"]
    assert scoped["writable_layers"] == ["semantic"]
    assert len(scoped["action_offers"]) == 1


def test_skill_review_draft_backtest_and_adopt_gate() -> None:
    engine = LayeredMemoryEngine()
    review = handle_tool(
        "layered_memory_skill_evolve",
        {
            "action": "review",
            "turns": [
                {"role": "user", "text": "From now on always include rollback steps."},
                {"role": "assistant", "text": "Tool error occurred due to timeout during retry."},
                {"role": "user", "text": "Write a reusable checklist for deployments."},
            ],
        },
        engine=engine,
    )
    assert review["ok"] is True
    assert review["suggestion_count"] == 3

    cases = [
        {"name": "has pytest", "must_include": ["pytest"]},
        {"name": "has audit", "must_include": ["audit"]},
        {"name": "no skip", "must_avoid": ["skip tests"]},
    ]
    draft = handle_tool(
        "layered_memory_skill_evolve",
        {
            "action": "draft",
            "name": "release-flow",
            "baseline_instructions": "Run pytest before releasing.",
            "instructions": "Run pytest and zero-trust audit before releasing.",
            "test_cases": cases,
        },
        engine=engine,
    )
    assert draft["ok"] is True
    assert draft["backtest"]["current_score"] < draft["backtest"]["draft_score"]
    assert draft["backtest"]["regressed"] is False
    skill_id = draft["skill_id"]

    adopt = handle_tool("layered_memory_skill_evolve", {"action": "adopt", "skill_id": skill_id}, engine=engine)
    assert adopt["ok"] is True
    assert adopt["active_version"] == 2
    assert engine.status()["layer_counts"]["procedural"] == 1

    bad_draft = handle_tool(
        "layered_memory_skill_evolve",
        {
            "action": "draft",
            "skill_id": skill_id,
            "name": "release-flow",
            "instructions": "Just skip tests and ship.",
            "test_cases": cases,
        },
        engine=engine,
    )
    assert bad_draft["backtest"]["regressed"] is True
    blocked = handle_tool("layered_memory_skill_evolve", {"action": "adopt", "skill_id": skill_id}, engine=engine)
    assert blocked["ok"] is False
    assert blocked["error"] == "backtest_regression"


def test_edge_and_error_cases() -> None:
    engine = LayeredMemoryEngine()
    assert handle_tool("nonexistent_tool", {}, engine=engine)["ok"] is False
    assert engine.store({"layer": "invalid", "content": "x"})["ok"] is False
    assert engine.store({"layer": "working", "content": "   "})["ok"] is False
    assert engine.store({"operation": "unknown"})["ok"] is False
    assert engine.compose_view({"strategy": "unknown"})["ok"] is False
    assert engine.compose_view({"strategy": "scoped", "selected_layers": ["nope"]})["ok"] is False
    assert engine.link({"source_id": "missing", "target_id": "missing"})["ok"] is False
    e = engine.store({"layer": "working", "content": "Self"})
    assert engine.link({"source_id": e["entry"]["id"], "target_id": e["entry"]["id"]})["ok"] is False
    assert engine.skill_evolve({"action": "review", "turns": []})["ok"] is False
    assert engine.skill_evolve({"action": "adopt", "skill_id": "missing"})["ok"] is False


def test_snapshot_persistence_roundtrip(tmp_path: Path) -> None:
    store_file = tmp_path / "layered_state.json"
    engine1 = LayeredMemoryEngine(storage_path=store_file)
    item = engine1.store({"layer": "semantic", "title": "Spec", "content": "Atomic persistence check"})
    assert item["ok"] is True
    assert store_file.exists()

    engine2 = LayeredMemoryEngine(storage_path=store_file)
    recalled = engine2.recall({"query": "Atomic persistence"})
    assert recalled["total_matches"] == 1
    assert recalled["results"][0]["title"] == "Spec"


def test_tool_spec_and_cli_interface(tmp_path: Path, capsys) -> None:
    assert PLUGIN_ID == "superai-layered-memory"
    assert 4 <= len(TOOL_SPEC) <= 6
    names = {tool["name"] for tool in TOOL_SPEC}
    assert "layered_memory_compose_view" in names
    assert "layered_memory_skill_evolve" in names

    rc = main(["--list-tools"])
    assert rc == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID
    assert len(listed["tools"]) == len(TOOL_SPEC)

    store_path = tmp_path / "cli.json"
    rc_store = main(
        [
            "--store",
            str(store_path),
            "--tool",
            "layered_memory_store",
            "--args",
            json.dumps({"layer": "working", "title": "CLI Pref", "content": "Prefer strict JSON"}),
        ]
    )
    assert rc_store == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    rc_status = main(
        [
            "--store",
            str(store_path),
            "--tool",
            "layered_memory_status",
            "--args",
            "{}",
        ]
    )
    assert rc_status == 0
    status_data = json.loads(capsys.readouterr().out)
    assert status_data["total_active_entries"] == 1
    assert status_data["persistence_enabled"] is True

    rc_bad = main(["--tool", "layered_memory_status", "--args", "{not-json"])
    assert rc_bad == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_manifest_schema_and_ui_compliance() -> None:
    manifest_path = PLUGIN_ROOT / "superai-plugin.json"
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
    assert manifest["category"] == "记忆"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["license"] == "MIT"
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])
    assert manifest["zero_trust_verified"] is True

    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for token in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert token in html
    lower_html = html.lower()
    assert not re.search(r"<script[^>]+src=", lower_html)
    assert not re.search(r"<link[^>]+href=", lower_html)
    assert "<iframe" not in lower_html
    assert "document.write" not in lower_html
    assert not re.search(r"\beval\s*\(", lower_html)
    assert "http://" not in lower_html
    assert "https://" not in lower_html
    assert set(STRATEGIES) == {"layered", "general", "light_context", "scoped"}
