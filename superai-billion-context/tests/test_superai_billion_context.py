"""Comprehensive pytest suite for superai-billion-context."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_billion_context import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    ContextEngine,
    estimate_tokens,
    handle_tool,
    main,
    reset_sessions,
)


@pytest.fixture(autouse=True)
def _clean_sessions() -> None:
    reset_sessions()


def _populate_long_session(engine: ContextEngine, tool_turns: int = 18) -> list[str]:
    refs: list[str] = []
    refs.append(engine.ingest_turn("system", "Rule: always preserve safety invariants.", pinned=False).ref)
    refs.append(engine.ingest_turn("user", "Analyze the latency regression in our message pipeline.").ref)
    for idx in range(tool_turns):
        content = (
            f"Log batch {idx}: inspected module pipeline/worker_{idx % 4}.py:{40 + idx}. "
            f"Decision: keep queue batching at {16 + idx}ms. "
            f"Warning: observed retry spike {idx * 3}% under load. "
            f"Extra verbose diagnostic payload for iteration {idx} repeating trace metrics and counters. "
            f"Extra verbose diagnostic payload for iteration {idx} repeating trace metrics and counters."
        )
        refs.append(engine.ingest_turn("tool", content).ref)
    refs.append(engine.ingest_turn("assistant", "Completed scan; preparing remediation plan.").ref)
    refs.append(engine.ingest_turn("user", "Summarize the root cause and next step.").ref)
    return refs


def test_plugin_manifest_schema_contract() -> None:
    manifest_path = PLUGIN_ROOT / "superai-plugin.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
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
    assert set(data.keys()) == expected_keys
    assert data["id"] == PLUGIN_ID == "superai-billion-context"
    assert data["slug"] == "superai-billion-context"
    assert data["category"] == "会话与消息"
    assert data["execution_mode"] == "hybrid"
    assert data["compat"] == ["superai", "mcp", "dsh"]
    assert data["license"] == "MIT"
    assert 6 <= len(data["intent_tags"]) <= 12
    assert len(set(data["intent_tags"])) == len(data["intent_tags"])
    assert data["homepage"] == "https://superai.fan/plugins/superai-billion-context"
    assert data["zero_trust_verified"] is True


def test_estimate_tokens_handles_empty_ascii_and_cjk() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("   \n\t  ") == 0
    assert estimate_tokens("hello world") >= 2
    cjk_count = estimate_tokens("分层增量上下文压缩引擎支持多级滚动摘要与固定轮次保护。")
    assert cjk_count >= 12


def test_hierarchical_multi_tier_compression_t1_to_t2_and_t3() -> None:
    engine = ContextEngine(
        session_id="hier",
        token_budget=400,
        recent_turns_keep=2,
        recent_token_floor=20,
        tier1_max_blocks=2,
        tier2_max_blocks=2,
        chunk_target_tokens=160,
        summary_target_ratio=0.25,
    )
    _populate_long_session(engine, tool_turns=30)
    report = engine.compress(force=True, max_tier=3)

    assert report["compressed"] is True
    assert report["active_tokens_after"] < report["active_tokens_before"]
    assert len(report["created_blocks"]) >= 4
    assert len(report["promoted_blocks"]) >= 1
    promoted_tiers = {b["tier"] for b in report["promoted_blocks"]}
    assert 2 in promoted_tiers
    assert 3 in promoted_tiers

    # Verify transitive lineage covers original message refs
    top_block = max(report["promoted_blocks"], key=lambda b: b["tier"])
    assert len(top_block["effective_refs"]) >= 4
    assert all(ref.startswith("m") for ref in top_block["effective_refs"])
    assert top_block["compression_ratio"] >= 1.0

    metrics = engine.metrics()
    assert metrics["overall_compression_ratio"] > 1.5
    assert metrics["savings_percent"] > 30.0
    assert metrics["folded_messages"] > 0


def test_pinned_system_anchor_and_recent_window_retention() -> None:
    engine = ContextEngine(
        session_id="pin-test",
        token_budget=320,
        recent_turns_keep=2,
        recent_token_floor=10,
        chunk_target_tokens=120,
    )
    sys_msg = engine.ingest_turn("system", "System invariant: never drop audit requirements.")
    first_user = engine.ingest_turn("user", "Initial objective: migrate storage safely.")
    pinned_mid = engine.ingest_turn(
        "assistant",
        "PINNED DECISION: migration window is strictly 02:00 UTC with dual verification.",
        pinned=True,
    )
    for i in range(10):
        engine.ingest_turn(
            "tool",
            f"Verbose step {i}: scanned shard {i}, temporary buffer usage nominal, repeated status line {i}. " * 3,
        )
    recent_a = engine.ingest_turn("assistant", "Most recent diagnostic summary.")
    recent_b = engine.ingest_turn("user", "Confirm final checklist.")

    engine.compress(force=True)
    rendered = engine.render_view()
    rendered_ids = {item["id"] for item in rendered}

    assert sys_msg.ref in rendered_ids
    assert first_user.ref in rendered_ids
    assert pinned_mid.ref in rendered_ids
    assert recent_a.ref in rendered_ids
    assert recent_b.ref in rendered_ids

    # Unpinning allows the previously pinned turn to be eligible for folding
    pin_update = engine.set_pinned([pinned_mid.ref], False)
    assert pin_update["updated"] == [pinned_mid.ref]
    candidates = {m.ref for m in engine.compressible_candidates()}
    assert pinned_mid.ref in candidates


def test_growth_gate_defers_when_under_budget_and_gate_unmet() -> None:
    engine = ContextEngine(session_id="gate", token_budget=5000, growth_gate_tokens=500, recent_turns_keep=1)
    engine.ingest_turn("user", "Start task.")
    engine.ingest_turn("tool", "Short output that stays below growth gate.")
    skipped = engine.compress(force=False)
    assert skipped["compressed"] is False
    assert skipped["reason"] == "growth_gate_not_reached"

    dry = engine.compress(force=True, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["compressed"] is False
    assert engine.metrics()["folded_messages"] == 0


def test_budget_enforcement_and_emergency_excerpting_preserves_pinned() -> None:
    engine = ContextEngine(session_id="budget", token_budget=180, recent_turns_keep=1, recent_token_floor=10)
    pinned = engine.ingest_turn("assistant", "CRITICAL PINNED CONSTRAINT: " + "alpha " * 30, pinned=True)
    huge_tool = engine.ingest_turn("tool", "noisy diagnostic token stream " * 80)
    engine.ingest_turn("user", "Final question?")

    report = engine.compress(token_budget=180)
    assert report["compressed"] is True
    # Pinned message content remains intact (never excerpted)
    pinned_entry = next(item for item in engine.render_view() if item["id"] == pinned.ref)
    assert "alpha " * 30 in pinned_entry["content"]
    # Either folded or emergency-trimmed the huge tool turn
    assert report["active_tokens_after"] < report["active_tokens_before"]
    assert huge_tool.ref in {m["id"] for m in engine.search_context("noisy")["results"]}


def test_tight_budget_below_pinned_tokens_emits_warning() -> None:
    engine = ContextEngine(session_id="tight", token_budget=60, recent_turns_keep=1, recent_token_floor=5)
    engine.ingest_turn("assistant", "Pinned invariant text " * 25, pinned=True)
    engine.ingest_turn("user", "Keep going.")
    report = engine.compress(token_budget=60, force=True)
    assert report["budget_satisfied"] is False
    assert len(report["warnings"]) >= 1


def test_expand_block_preview_inline_and_recursive() -> None:
    engine = ContextEngine(
        session_id="expand",
        token_budget=300,
        recent_turns_keep=2,
        recent_token_floor=10,
        tier1_max_blocks=2,
        chunk_target_tokens=100,
    )
    _populate_long_session(engine, tool_turns=16)
    report = engine.compress(force=True, max_tier=2)
    t1_id = report["created_blocks"][0]["block_id"]

    # Preview does not mutate active state
    folded_before = engine.metrics()["folded_messages"]
    preview = engine.expand_block(t1_id, mode="preview")
    assert preview["mode"] == "preview"
    assert len(preview["restored_messages"]) >= 1
    assert engine.metrics()["folded_messages"] == folded_before

    # Recursive expansion of highest tier block restores verbatim messages
    if report["promoted_blocks"]:
        t2_id = report["promoted_blocks"][0]["block_id"]
        rec = engine.expand_block(t2_id, mode="recursive")
        assert rec["mode"] == "recursive"
        assert rec["active"] is False
        assert len(rec["restored_messages"]) >= 2
        assert engine.metrics()["folded_messages"] < folded_before

        # Inline expansion on a tier-2 block restores child blocks
        engine2 = ContextEngine(
            session_id="expand-inline",
            token_budget=300,
            recent_turns_keep=2,
            recent_token_floor=10,
            tier1_max_blocks=2,
            chunk_target_tokens=100,
        )
        _populate_long_session(engine2, tool_turns=16)
        rep2 = engine2.compress(force=True, max_tier=2)
        t2_id2 = rep2["promoted_blocks"][0]["block_id"]
        inline = engine2.expand_block(t2_id2, mode="inline")
        assert len(inline["restored_blocks"]) >= 2


def test_search_across_summaries_and_folded_archive() -> None:
    engine = ContextEngine(session_id="search", token_budget=280, recent_turns_keep=2, recent_token_floor=10)
    engine.ingest_turn("user", "Investigate payment gateway timeout.")
    engine.ingest_turn("tool", "Unique needle token: ORCHID-9942 detected in billing/retry.py:88. " + "filler " * 40)
    for i in range(6):
        engine.ingest_turn("tool", f"Routine telemetry packet {i} with normal latency values. " * 12)
    engine.ingest_turn("user", "Check final status.")
    engine.compress(force=True)

    hits_all = engine.search_context("ORCHID-9942", scope="all")
    assert hits_all["total_hits"] >= 1
    msg_hit = next(h for h in hits_all["results"] if h["kind"] == "message")
    assert msg_hit["visible"] is False
    assert msg_hit["folded_in_block"] is not None

    hits_sum = engine.search_context("ORCHID-9942", scope="summaries")
    assert hits_sum["total_hits"] >= 1
    assert all(h["kind"] == "block" for h in hits_sum["results"])


def test_deterministic_replay_and_serialization_roundtrip() -> None:
    engine = ContextEngine(
        session_id="replay",
        token_budget=350,
        recent_turns_keep=2,
        recent_token_floor=15,
        chunk_target_tokens=120,
    )
    _populate_long_session(engine, tool_turns=12)
    engine.compress(force=True)

    replay = engine.replay()
    assert replay["replayed_events"] > 0
    assert replay["matches_live_active_tokens"] is True
    assert len(replay["timeline"]) == replay["replayed_events"]

    # Round-trip JSON persistence
    serialized = json.dumps(engine.to_dict(), ensure_ascii=False)
    restored = ContextEngine.from_dict(json.loads(serialized))
    assert restored.metrics()["active_tokens"] == engine.metrics()["active_tokens"]
    assert restored.metrics()["overall_compression_ratio"] == engine.metrics()["overall_compression_ratio"]
    assert restored.replay()["matches_live_active_tokens"] is True


def test_tool_spec_and_handle_tool_end_to_end() -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    names = [t["name"] for t in TOOL_SPEC]
    assert set(names) == {
        "context_ingest",
        "context_compress",
        "context_pin",
        "context_expand",
        "context_search",
        "context_metrics",
    }

    ingest_res = handle_tool(
        "context_ingest",
        {
            "session_id": "mcp-s1",
            "token_budget": 250,
            "turns": [
                {"role": "system", "content": "Be concise and accurate."},
                {"role": "user", "content": "Audit cache eviction logic."},
                {"role": "tool", "content": "Trace alpha: cache/lru.py:12 error eviction mismatch. " * 25},
                {"role": "tool", "content": "Trace beta: cache/lru.py:55 warning key collision. " * 25},
                {"role": "tool", "content": "Trace gamma: cache/lru.py:90 routine probe output. " * 25},
                {"role": "user", "content": "Provide fix recommendation."},
            ],
        },
    )
    assert ingest_res["ok"] is True
    first_tool_ref = ingest_res["ingested"][2]["ref"]

    pin_res = handle_tool("context_pin", {"session_id": "mcp-s1", "refs": [first_tool_ref], "pinned": True})
    assert pin_res["ok"] is True and pin_res["updated"] == [first_tool_ref]

    comp_res = handle_tool("context_compress", {"session_id": "mcp-s1", "force": True, "recent_turns_keep": 1})
    assert comp_res["ok"] is True and comp_res["compression"]["compressed"] is True

    block_id = comp_res["compression"]["created_blocks"][0]["block_id"]
    exp_res = handle_tool("context_expand", {"session_id": "mcp-s1", "block_id": block_id, "mode": "preview"})
    assert exp_res["ok"] is True and len(exp_res["restored_messages"]) >= 1

    search_res = handle_tool("context_search", {"session_id": "mcp-s1", "query": "eviction"})
    assert search_res["ok"] is True and search_res["total_hits"] >= 1

    met_res = handle_tool(
        "context_metrics",
        {"session_id": "mcp-s1", "include_rendered": True, "include_replay": True},
    )
    assert met_res["ok"] is True
    assert "rendered_view" in met_res["metrics"]
    assert met_res["replay"]["matches_live_active_tokens"] is True


def test_edge_and_error_cases() -> None:
    with pytest.raises(ValueError):
        ContextEngine(token_budget=0)
    with pytest.raises(ValueError):
        ContextEngine(summary_target_ratio=0.99)

    assert handle_tool("nonexistent_tool")["ok"] is False
    assert handle_tool("context_ingest", {"turns": []})["ok"] is False
    assert handle_tool("context_ingest", {"turns": [{"role": "invalid", "content": "x"}]})["ok"] is False
    assert handle_tool("context_expand", {"block_id": "blk-missing"})["ok"] is False
    assert handle_tool("context_search", {"query": "   "})["ok"] is False
    assert handle_tool("context_pin", {"refs": []})["ok"] is False


def test_cli_list_tools_and_stateful_invocation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["--list-tools"])
    assert rc == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 6

    state_file = tmp_path / "state.json"
    rc_ingest = main(
        [
            "--state-file",
            str(state_file),
            "--tool",
            "context_ingest",
            "--args",
            json.dumps(
                {
                    "session_id": "cli",
                    "token_budget": 180,
                    "turns": [
                        {"role": "user", "content": "Track deployment steps."},
                        {"role": "tool", "content": "Step log output with version 2.4.1 release notes. " * 20},
                        {"role": "user", "content": "Next action?"},
                    ],
                }
            ),
        ]
    )
    assert rc_ingest == 0
    ingest_payload = json.loads(capsys.readouterr().out)
    assert ingest_payload["ok"] is True
    assert state_file.exists()

    # Reset in-memory sessions to verify state is reloaded from disk
    reset_sessions()
    rc_metrics = main(
        [
            "--state-file",
            str(state_file),
            "--tool",
            "context_metrics",
            "--args",
            json.dumps({"session_id": "cli", "include_replay": True}),
        ]
    )
    assert rc_metrics == 0
    metrics_payload = json.loads(capsys.readouterr().out)
    assert metrics_payload["ok"] is True
    assert metrics_payload["metrics"]["total_messages"] == 3
    assert metrics_payload["replay"]["matches_live_active_tokens"] is True

    rc_bad = main(["--tool", "context_metrics", "--args", "{not-json"])
    assert rc_bad == 2
