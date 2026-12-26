"""Tests for superai-cognitive-memory plugin."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from src.superai_cognitive_memory import (
    PLUGIN_ID,
    TOOL_SPEC,
    CognitiveMemoryGraph,
    evaluate_write_gate,
    handle_tool,
    main,
    parse_markdown_node,
    render_markdown_node,
)


def test_manifest_schema_contract() -> None:
    manifest = json.loads((PLUGIN_DIR / "superai-plugin.json").read_text(encoding="utf-8"))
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
    assert manifest["id"] == PLUGIN_ID == "superai-cognitive-memory"
    assert manifest["slug"] == "superai-cognitive-memory"
    assert manifest["category"] == "记忆"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])


def test_layered_write_gate_and_anti_self_certification() -> None:
    assert evaluate_write_gate("contextual", mode="enforce")["decision"] == "allow"

    deny_kn = evaluate_write_gate("knowledge", author="writer-a", reviewers=[], mode="enforce")
    assert deny_kn["decision"] == "deny"
    assert deny_kn["code"] == "E_REVIEW_REQUIRED"

    warn_kn = evaluate_write_gate("knowledge", author="writer-a", reviewers=[], mode="warn")
    assert warn_kn["decision"] == "warn"

    no_chan = evaluate_write_gate("structural", author="writer-a", reviewers=["reflect", "verify"], mode="enforce", available_channels=[])
    assert no_chan["decision"] == "deny"
    assert no_chan["code"] == "E_NO_REVIEW_CHANNEL"

    self_cert = evaluate_write_gate("knowledge", author="agent-x", reviewers=["agent-x", "reflect"], mode="enforce")
    assert self_cert["decision"] == "deny"
    assert self_cert["code"] == "E_SELF_CERTIFY"

    allow_self = evaluate_write_gate("self", author="writer-a", reviewers=["reflect", "verify", "human"], mode="enforce")
    assert allow_self["decision"] == "allow"


def test_markdown_roundtrip_and_persistence(tmp_path: Path) -> None:
    graph = CognitiveMemoryGraph(store_dir=tmp_path)
    res = graph.write_node(
        node_id="kn-roundtrip",
        title="Cognitive Card Format",
        layer="knowledge",
        content="Six-element cards store structured rules in Markdown.",
        effective_condition="When archiving durable lessons",
        non_applicable_condition="Transient scratch notes",
        sub_functions=["frontmatter", "content_hash"],
        execution_steps=["Validate gate", "Persist markdown"],
        verification_method="Roundtrip parser test",
        tags=["markdown", "schema", "知识卡片"],
        reviewers=["reflect"],
    )
    assert res["ok"] is True
    assert res["committed"] is True

    raw_md = render_markdown_node(graph.nodes["kn-roundtrip"])
    parsed = parse_markdown_node(raw_md)
    assert parsed.node_id == "kn-roundtrip"
    assert parsed.effective_condition == "When archiving durable lessons"
    assert parsed.non_applicable_condition == "Transient scratch notes"
    assert parsed.sub_functions == ["frontmatter", "content_hash"]
    assert parsed.content_hash == res["content_hash"]

    reloaded = CognitiveMemoryGraph(store_dir=tmp_path)
    assert "kn-roundtrip" in reloaded.nodes
    assert reloaded.nodes["kn-roundtrip"].title == "Cognitive Card Format"


def test_path_traversal_and_invalid_node_id_rejected(tmp_path: Path) -> None:
    graph = CognitiveMemoryGraph(store_dir=tmp_path)
    with pytest.raises(ValueError):
        graph.write_node(node_id="../escape", title="Bad", content="Nope")
    with pytest.raises(ValueError):
        graph.write_node(node_id="dir/node", title="Bad", content="Nope")


def test_doubt_propagation_cycle_safe() -> None:
    graph = CognitiveMemoryGraph()
    graph.write_node(node_id="a", title="A", content="Root", layer="contextual", verification_state="verified")
    graph.write_node(node_id="b", title="B", content="Mid", layer="contextual", depends_on=["a"], verification_state="verified")
    graph.write_node(node_id="c", title="C", content="Leaf", layer="contextual", depends_on=["b"], verification_state="verified")
    graph.link_nodes("a", "c", relation="depends_on")  # cycle a -> c -> b -> a

    res = graph.set_verification_state("a", "doubted", reason="upstream change")
    assert res["ok"] is True
    assert set(res["doubted_dependents"]) == {"b", "c"}
    assert graph.nodes["b"].verification_state == "doubted"
    assert graph.nodes["c"].verification_state == "doubted"


def test_recall_bm25_negative_temporal_budget_and_blindspot() -> None:
    graph = CognitiveMemoryGraph()
    graph.write_node(
        node_id="kn-release",
        title="Release Window Policy",
        layer="knowledge",
        content="Our weekly release window is every Wednesday. Deployments run in maintenance hours. " * 4,
        effective_condition="release window schedule",
        non_applicable_condition="emergency incident freeze",
        tags=["release", "发布窗口"],
        effective_from="2026-01-01",
        effective_until="2026-12-31",
        verification_state="verified",
        reviewers=["reflect"],
    )
    graph.write_node(
        node_id="anchor-id",
        title="Hidden Anchor",
        layer="anchor",
        content="release window identity anchor",
        reviewers=["reflect", "verify", "human"],
    )

    hit = graph.recall("release window schedule", budget_tokens=45, as_of="2026-06-15")
    assert hit["recall_state"] == "ACCEPT"
    assert hit["tokens_used"] <= 45
    ids = [p["node_id"] for p in hit["pack"]]
    assert "kn-release" in ids
    assert "anchor-id" not in ids  # protected identity excluded by default

    neg = graph.recall("emergency incident freeze release window", as_of="2026-06-15")
    rel_item = next(p for p in neg["pack"] if p["node_id"] == "kn-release")
    assert rel_item["state"] == "REJECT"
    assert rel_item["reason"] == "matched_non_applicable_condition"

    early = graph.recall("release window schedule", as_of="2025-12-01")
    early_item = next(p for p in early["pack"] if p["node_id"] == "kn-release")
    assert early_item["state"] == "DEFER"
    assert early_item["reason"] == "not_yet_effective"

    miss = graph.recall("unrelated quantum toaster recipe")
    assert miss["recall_state"] == "BLINDSPOT"
    assert miss["blindspot_recorded"] is True


def test_flywheel_grounding_and_promotion() -> None:
    graph = CognitiveMemoryGraph()
    candidates = [
        {
            "node_id": "km-good",
            "title": "Grounded Fact",
            "source_text": "Backups run daily at midnight and skip manual sandbox resets.",
            "effective_condition": "backups run daily",
            "non_applicable_condition": "manual sandbox resets",
            "tags": ["backup"],
        },
        {
            "node_id": "km-hallucinated",
            "title": "Bad Grounding",
            "source_text": "Keep docs concise.",
            "effective_condition": "orbit transfer burn schedule",
            "non_applicable_condition": "lunar eclipse",
        },
        {
            "node_id": "km-conflict",
            "title": "Self Contradictory",
            "source_text": "Use typed schemas for validation.",
            "effective_condition": "typed schemas validation",
            "non_applicable_condition": "typed schemas validation",
        },
    ]
    report = graph.flywheel_consolidate(candidates, apply=True, min_grounding=0.8)
    assert report["scanned"] == 3
    assert report["accepted"] == 1
    assert report["rejected"] == 2
    assert report["promoted_ids"] == ["km-good"]
    assert "km-good" in graph.nodes
    assert graph.nodes["km-good"].layer == "knowledge"
    assert graph.nodes["km-good"].verification_state == "verified"


def test_recursive_reflection_dynamics_and_calibration() -> None:
    graph = CognitiveMemoryGraph()
    graph.write_node(node_id="u1", title="Gap", layer="unresolved", content="Open issue")
    graph.write_node(node_id="c1", title="A", layer="contextual", content="Option A")
    graph.write_node(node_id="c2", title="B", layer="contextual", content="Option B")
    graph.link_nodes("c1", "c2", relation="contradicts", note="conflicting advice")

    # Fewer than 5 samples -> honest insufficient_data
    r_small = graph.reflect(depth=3)
    assert r_small["depth"] == 3
    assert len(r_small["pass_log"]) == 3
    assert r_small["calibration"]["status"] == "insufficient_data"
    assert len(r_small["integrity"]["contradictions"]) == 1
    assert "u1" in r_small["blindspots"]["unresolved_nodes"]

    # Add 5 trace entries with converging gaps
    for g in (0.9, 0.7, 0.5, 0.3, 0.05):
        graph.reflection_trace.append({"query": "q", "gap": g, "recall_state": "ACCEPT", "expected_conf": 0.6, "verified_hit": True})
    r_full = graph.reflect(depth=2)
    assert r_full["calibration"]["status"] == "underconfident"
    assert r_full["trace"]["posture"] in {"approaching", "stable", "avoiding"}


def test_protected_forget_rules() -> None:
    graph = CognitiveMemoryGraph()
    graph.write_node(
        node_id="self-01",
        title="Self",
        layer="self",
        content="Identity",
        reviewers=["reflect", "verify", "human"],
    )
    graph.write_node(node_id="ctx-01", title="Temp", layer="contextual", content="Scratch")

    assert graph.forget_node("self-01", confirm=True)["code"] == "E_PROTECTED"
    assert graph.forget_node("ctx-01", confirm=False)["code"] == "E_CONFIRM_REQUIRED"
    assert graph.forget_node("ctx-01", confirm=True)["ok"] is True
    assert "ctx-01" not in graph.nodes


def test_tool_spec_and_handle_tool_roundtrip(tmp_path: Path) -> None:
    names = {t["name"] for t in TOOL_SPEC}
    assert names == {
        "memory_write",
        "memory_link",
        "memory_recall",
        "memory_flywheel",
        "memory_reflect",
        "memory_graph",
    }
    store = str(tmp_path)
    w = handle_tool(
        "memory_write",
        {
            "node_id": "ctx-mcp",
            "title": "MCP Recall Check",
            "content": "Deterministic recall preserves provenance metadata.",
            "effective_condition": "provenance metadata recall",
            "non_applicable_condition": "raw log dump",
            "store_dir": store,
        },
    )
    assert w["ok"] is True
    r = handle_tool("memory_recall", {"query": "provenance metadata", "store_dir": store})
    assert r["recall_state"] == "ACCEPT"
    md = handle_tool("memory_graph", {"op": "markdown", "node_id": "ctx-mcp", "store_dir": store})
    assert md["ok"] is True and "## Effective Condition" in md["markdown"]
    assert handle_tool("nonexistent_tool")["code"] == "E_UNKNOWN_TOOL"


def test_cli_list_tools_and_tool_invocation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID
    assert len(listed["tools"]) == 6

    store = str(tmp_path)
    rc = main(
        [
            "--tool",
            "memory_write",
            "--store-dir",
            store,
            "--args",
            json.dumps({"node_id": "cli-01", "title": "CLI Node", "content": "Stored via CLI"}),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["committed"] is True

    assert main(["--tool", "memory_graph", "--args", "{bad-json"]) == 1


def test_ui_minimalist_aesthetic_and_zero_external_assets() -> None:
    html = (PLUGIN_DIR / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert not re.search(r"<script[^>]+src=", html, flags=re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=", html, flags=re.IGNORECASE)
    assert not re.search(r"<iframe\b", html, flags=re.IGNORECASE)
    forbidden_fn = "ev" + "al" + "("
    assert forbidden_fn not in html
    assert "document." + "write" not in html
    assert "https://" not in html
    without_svg_ns = html.replace("http://www.w3.org/2000/svg", "")
    assert "http://" not in without_svg_ns
