"""Comprehensive pytest suite for superai-memory-graph."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src import superai_memory_graph as mod  # noqa: E402


def test_manifest_strict_v2_schema() -> None:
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
    assert data["id"] == "superai-memory-graph"
    assert data["slug"] == "superai-memory-graph"
    assert data["category"] == "记忆"
    assert data["execution_mode"] == "hybrid"
    assert data["license"] == "MIT"
    assert data["zero_trust_verified"] is True
    assert "superai" in data["compat"]
    assert 6 <= len(data["intent_tags"]) <= 12
    assert len(set(data["intent_tags"])) == len(data["intent_tags"])
    assert data["homepage"] == "https://superai.fan/plugins/superai-memory-graph"


def test_parse_chapters_and_keep_chapter_one_cohesive() -> None:
    md = (
        "# Archive\n\n"
        "## 一｜核心身份\n"
        "- first line of identity narrative\n"
        "- second line stays in same anchor star\n\n"
        "## 二｜原则\n"
        "- **2026-08-01** Always preserve plain markdown notes for longevity.\n"
        "- **2026-08-05** Keep older stars dimmed visually rather than deleting them.\n"
    )
    stars = mod.parse_markdown_document(md, "card.md")
    ch1 = [s for s in stars if s.chapter == 1]
    ch2 = [s for s in stars if s.chapter == 2]
    assert len(ch1) == 1
    assert len(ch2) == 2
    assert ch2[0].event_date == "2026-08-01"
    assert ch2[1].event_date == "2026-08-05"


def test_parse_monthly_diary_and_date_validation() -> None:
    diary_md = (
        "## 2026-09\n"
        "- **09-02**：Reviewed timeline ribbon spacing.\n"
        "- **09-02** [Retro] Verified cross-reference links with milestone card.\n"
        "- **09-10**：Added export formats for snapshots.\n"
    )
    stars = mod.parse_markdown_document(diary_md, "journal_log.md")
    assert len(stars) == 2
    assert stars[0].kind == "diary"
    assert stars[0].date == "2026-09-02"
    assert "Retro" in stars[0].text
    assert stars[1].date == "2026-09-10"
    assert mod.detect_date("2026-02-31") == ""


def test_sample_constellation_layout_is_deterministic() -> None:
    g1 = mod.build_graph(use_sample=True)
    g2 = mod.build_graph(use_sample=True)
    assert g1["graph_hash"] == g2["graph_hash"]
    assert g1["read_only"] is True
    assert g1["stats"]["cards"] >= 10
    assert g1["stats"]["journals"] >= 5
    anchor = next(s for s in g1["stars"] if s["is_anchor"])
    assert anchor["x"] == 0.0 and anchor["y"] == 0.0
    coords1 = {s["id"]: (s["x"], s["y"]) for s in g1["stars"]}
    coords2 = {s["id"]: (s["x"], s["y"]) for s in g2["stars"]}
    assert coords1 == coords2
    diaries = [s for s in g1["stars"] if s["kind"] == "diary"]
    xs = [s["x"] for s in sorted(diaries, key=lambda d: d["date"])]
    assert xs == sorted(xs)


def test_typed_edges_and_rare_shared_term_bridges() -> None:
    docs = [
        {
            "path": "memory.md",
            "content": (
                "## 1 | Core\nPrimary anchor node describing telemetry observatory architecture.\n\n"
                "## 2 | Systems\n- **2026-09-01** Configured telemetry observatory indexing pipeline for markdown notes.\n"
                "- **2026-09-02** Added deterministic coordinate solver referencing journal 09-05.\n"
            ),
        },
        {
            "path": "journal/2026-09-05.md",
            "content": "# 2026-09-05\nChecked quantum-beacon telemetry observatory latency across archives.\n",
        },
        {
            "path": "journal/2026-09-06.md",
            "content": "# 2026-09-06\nVerified quantum-beacon search output and read-only guarantees.\n",
        },
    ]
    graph = mod.build_graph(documents=docs)
    edge_types = {e["type"] for e in graph["edges"]}
    assert "day" in edge_types
    assert "ref" in edge_types
    assert "bridge" in edge_types
    assert any(b["term"] == "quantum-beacon" for b in graph["bridges"])


def test_read_only_archive_directory_scan(tmp_path: Path) -> None:
    archive = tmp_path / "archive"
    journal_dir = archive / "journal"
    backup_dir = archive / "backup"
    journal_dir.mkdir(parents=True)
    backup_dir.mkdir(parents=True)

    (archive / "card.md").write_text("## 1 | Anchor\nMain card.\n## 2 | Notes\n- First note linked to 10-01.\n", encoding="utf-8")
    (journal_dir / "2026-10-01.md").write_text("# 2026-10-01\nArchived day one.\n", encoding="utf-8")
    (backup_dir / "ignored.md").write_text("# Should be skipped\nIgnored backup.\n", encoding="utf-8")

    graph = mod.build_graph(archive_dir=str(archive))
    assert graph["source_mode"] == "archive"
    assert graph["stats"]["files"] == 2
    assert not any("ignored" in s["doc"] for s in graph["stars"])


def test_search_timeline_inspect_and_clusters() -> None:
    search_res = mod.search_graph("observatory", use_sample=True)
    assert search_res["ok"] is True
    assert search_res["total_hits"] >= 1
    assert search_res["results"][0]["excerpt"]

    empty_search = mod.search_graph("   ", use_sample=True)
    assert empty_search["ok"] is False

    timeline = mod.summarize_timeline(start_date="2026-09-01", end_date="2026-10-31", use_sample=True)
    assert timeline["ok"] is True
    assert timeline["count"] >= 3
    assert all(m["month"] in {"2026-09", "2026-10"} for m in timeline["months"])

    inspect_ok = mod.inspect_star("Core Identity", use_sample=True)
    assert inspect_ok["ok"] is True
    assert inspect_ok["star"]["is_anchor"] is True

    inspect_missing = mod.inspect_star("nonexistent-star-xyz", use_sample=True)
    assert inspect_missing["ok"] is False

    clusters = mod.summarize_clusters(top_hubs=5, use_sample=True)
    assert clusters["ok"] is True
    assert len(clusters["clusters"]) == 8
    assert len(clusters["top_hubs"]) == 5


def test_export_formats_and_invalid_format() -> None:
    json_out = mod.export_graph("json", use_sample=True)
    assert json_out["ok"] is True
    parsed = json.loads(json_out["content"])
    assert "stars" in parsed and "edges" in parsed

    md_out = mod.export_graph("markdown", use_sample=True)
    assert md_out["ok"] is True
    assert "# SuperAI Memory Graph Digest" in md_out["content"]

    mermaid_out = mod.export_graph("mermaid", use_sample=True)
    assert mermaid_out["ok"] is True
    assert mermaid_out["content"].startswith("flowchart LR")

    bad_out = mod.export_graph("yaml", use_sample=True)
    assert bad_out["ok"] is False


def test_missing_archive_directory_edge_case(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist"
    graph = mod.build_graph(archive_dir=str(missing))
    assert graph["stats"]["stars"] == 0
    assert graph["warnings"]


def test_tool_spec_handle_tool_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert mod.PLUGIN_ID == "superai-memory-graph"
    assert len(mod.TOOL_SPEC) == 6
    names = {t["name"] for t in mod.TOOL_SPEC}
    assert {"graph_build", "graph_search", "graph_timeline", "graph_inspect", "graph_clusters", "graph_export"} == names

    unknown = mod.handle_tool("no_such_tool")
    assert unknown["ok"] is False

    rc_list = mod.main(["--list-tools"])
    assert rc_list == 0
    list_payload = json.loads(capsys.readouterr().out)
    assert list_payload["plugin"] == "superai-memory-graph"

    rc_run = mod.main(["--tool", "graph_search", "--args", '{"query":"timeline","use_sample":true}'])
    assert rc_run == 0
    run_payload = json.loads(capsys.readouterr().out)
    assert run_payload["ok"] is True and run_payload["total_hits"] >= 1

    rc_bad = mod.main(["--tool", "graph_build", "--args", "[1,2,3]"])
    assert rc_bad == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_ui_html_self_contained_and_bw_palette() -> None:
    ui_path = PLUGIN_ROOT / "ui" / "index.html"
    html = ui_path.read_text(encoding="utf-8")
    lower = html.lower()
    for forbidden in (
        '<script src="http',
        '<link href="http',
        '<iframe src="http',
        "document." + "write",
        "createelement('script')",
        'createelement("script")',
        "ev" + "al(",
        "new " + "function(",
    ):
        assert forbidden not in lower, f"Forbidden UI pattern found: {forbidden}"
    for token in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert token in html
    assert "constellation-svg" in html
    assert "ribbon-track" in html
    assert "detail-drawer" in html
