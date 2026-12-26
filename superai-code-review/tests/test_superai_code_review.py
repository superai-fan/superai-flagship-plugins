"""Tests for SuperAI Code Review."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_code_review import (  # noqa: E402
    ALL_LENSES,
    PLUGIN_ID,
    TOOL_SPEC,
    build_review_scope,
    dedupe_findings,
    handle_tool,
    main,
    parse_external_report,
    parse_unified_diff,
    render_report,
    run_multi_lens_review,
)

SAMPLE_DIFF = (
    "diff --git a/src/service.py b/src/service.py\n"
    "--- a/src/service.py\n"
    "+++ b/src/service.py\n"
    "@@ -1,4 +1,11 @@\n"
    " import hashlib\n"
    "+def fetch_data(client, url, items=[]):\n"
    "+    digest = hashlib.md5(url.encode()).hexdigest()\n"
    "+    resp = client.get(url, verify=False)\n"
    "+    if resp == None:\n"
    "+        return None\n"
    "+    except:\n"
    "+        print(digest)\n"
    "     return resp\n"
)


def test_build_review_scope_variants() -> None:
    assert build_review_scope("staged")["ok"] is True
    assert build_review_scope("worktree")["ok"] is True
    assert build_review_scope("branch", ref="main")["ok"] is True
    assert build_review_scope("pr", ref="refs/pull/12/head")["ok"] is True
    assert build_review_scope("commit", ref="abc1234")["ok"] is True
    assert build_review_scope("custom", instructions="Check auth boundaries")["ok"] is True

    # Reject injection / invalid modes / empty custom
    assert build_review_scope("branch", ref="--all")["ok"] is False
    assert build_review_scope("branch", ref="a..b")["ok"] is False
    assert build_review_scope("custom", instructions="   ")["ok"] is False
    assert build_review_scope("unknown")["ok"] is False


def test_parse_unified_diff_line_mapping() -> None:
    parsed = parse_unified_diff(SAMPLE_DIFF)
    assert parsed["ok"] is True
    assert parsed["file_count"] == 1
    assert parsed["total_additions"] == 7
    assert parsed["total_deletions"] == 0
    f = parsed["files"][0]
    assert f["path"] == "src/service.py"
    lines = f["hunks"][0]["lines"]
    assert lines[0]["kind"] == "ctx" and lines[0]["new_line"] == 1
    assert lines[1]["kind"] == "add" and lines[1]["new_line"] == 2
    assert lines[2]["kind"] == "add" and lines[2]["new_line"] == 3


def test_multi_lens_review_detects_issues_and_missing_tests() -> None:
    res = run_multi_lens_review(SAMPLE_DIFF, locale="en")
    assert res["ok"] is True
    assert res["verdict"] == "block merge"
    rule_ids = {f["rule_id"] for f in res["findings"]}
    assert "sec_weak_hash" in rule_ids
    assert "sec_tls_verify_disabled" in rule_ids
    assert "logic_mutable_default" in rule_ids
    assert "logic_none_equality" in rule_ids
    assert "logic_bare_except" in rule_ids
    assert "style_debug_print" in rule_ids
    assert "tests_missing_coverage" in rule_ids


def test_multi_lens_filter_and_perf_style_rules() -> None:
    diff = (
        "diff --git a/src/worker.py b/src/worker.py\n"
        "--- a/src/worker.py\n"
        "+++ b/src/worker.py\n"
        "@@ -1,1 +1,6 @@\n"
        " def run(rows):\n"
        "+    for row in rows:\n"
        "+        for col in row:\n"
        "+            re.compile('abc')\n"
        "+            time.sleep(1)\n"
        "+    # TODO: optimize\n"
    )
    res = run_multi_lens_review(diff, lenses=["perf"], locale="zh")
    assert res["ok"] is True
    assert res["locale"] == "zh"
    assert res["lenses"] == ["perf"]
    rules = {f["rule_id"] for f in res["findings"]}
    assert "perf_nested_loop" in rules
    assert "perf_regex_in_loop" in rules
    assert "perf_sleep_in_loop" in rules
    assert "tests_missing_coverage" not in rules

    bad_lens = run_multi_lens_review(diff, lenses=["nonexistent"])
    assert bad_lens["ok"] is False


def test_dedupe_findings_keeps_highest_priority() -> None:
    items = [
        {"path": "a.py", "start": 10, "rule_id": "dup_rule", "priority": "P2", "title": "t", "confidence": 0.6},
        {"path": "a.py", "start": 10, "rule_id": "dup_rule", "priority": "P0", "title": "t", "confidence": 0.9},
        {"path": "b.py", "start": 4, "rule_id": "other", "priority": "P3", "title": "u", "confidence": 0.7},
    ]
    res = dedupe_findings(items)
    assert res["ok"] is True
    assert res["finding_count"] == 2
    assert res["verdict"] == "block merge"
    assert res["findings"][0]["priority"] == "P0"
    assert res["severity_counts"]["P0"] == 1
    assert res["severity_counts"]["P3"] == 1


def test_parse_external_report_and_bilingual_render() -> None:
    noisy = (
        "Prose before JSON with src/{a,b} braces.\n"
        + json.dumps(
            {
                "overall_correctness": "needs attention",
                "overall_explanation": "One logic issue spotted.",
                "findings": [
                    {
                        "title": "Avoid bare handler",
                        "body": "Catch explicit exception class.",
                        "priority": "P1",
                        "code_location": {"file": "src/app.py", "line": 22},
                    }
                ],
                "limitations": ["Runtime integration not executed."],
            }
        )
    )
    parsed = parse_external_report(noisy)
    assert parsed["format"] == "structured"
    assert len(parsed["findings"]) == 1

    md_en = render_report(parsed, locale="en")
    assert "## Code Review Report" in md_en
    assert "[src/app.py:22](src/app.py#L22)" in md_en
    assert "Not covered:" in md_en

    md_zh = render_report(parsed, locale="zh")
    assert "## 代码评审报告" in md_zh
    assert "未覆盖：" in md_zh

    plain = parse_external_report("Simple narrative review text.")
    assert plain["format"] == "text"
    assert "Simple narrative" in plain["summary"]


def test_tests_lens_detects_skipped_and_passes_when_covered() -> None:
    diff = (
        "diff --git a/src/mod.py b/src/mod.py\n"
        "--- a/src/mod.py\n"
        "+++ b/src/mod.py\n"
        "@@ -1,1 +1,2 @@\n"
        "+x = 1\n"
        "diff --git a/tests/test_mod.py b/tests/test_mod.py\n"
        "--- a/tests/test_mod.py\n"
        "+++ b/tests/test_mod.py\n"
        "@@ -1,1 +1,3 @@\n"
        "+@pytest.mark.skip\n"
        "+def test_placeholder(): pass\n"
    )
    res = run_multi_lens_review(diff, lenses=["tests"])
    rules = {f["rule_id"] for f in res["findings"]}
    assert "tests_skipped_case" in rules
    assert "tests_missing_coverage" not in rules


def test_tool_spec_dispatch_and_cli(capsys) -> None:
    assert PLUGIN_ID == "superai-code-review"
    assert len(ALL_LENSES) == 5
    assert len(TOOL_SPEC) == 5

    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin"] == "superai-code-review"
    assert len(listed["tools"]) == 5

    rc = main(["--tool", "review_build_scope", "--args", json.dumps({"mode": "branch", "ref": "main"})])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ref"] == "main"

    assert main(["--tool", "review_build_scope", "--args", "{bad"]) == 2
    assert handle_tool("unknown_tool", {})["ok"] is False

    rendered = handle_tool(
        "review_render_report",
        {"locale": "zh", "report": {"verdict": "patch is correct", "summary": "OK", "findings": []}},
    )
    assert rendered["ok"] is True
    assert "## 代码评审报告" in rendered["markdown"]


def test_manifest_schema_contract() -> None:
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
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
    assert manifest["id"] == "superai-code-review"
    assert manifest["slug"] == "superai-code-review"
    assert manifest["category"] == "Git 与代码评审"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-code-review"
    assert 6 <= len(manifest["intent_tags"]) <= 12


def test_ui_html_static_integrity() -> None:
    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert "scopeSelect" in html
    assert "severityFilter" in html
    assert "lensBar" in html
    assert "diffBox" in html
    assert "document.write" not in html
    assert not re.search(r"\be" + r"val\s*\(", html)
    assert "innerHTML" not in html
    assert not re.search(r"https?://", html)
