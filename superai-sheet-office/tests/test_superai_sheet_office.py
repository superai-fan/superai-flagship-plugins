"""Unit and contract tests for superai-sheet-office."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    FormulaError,
    SheetOfficeEngine,
    col_to_index,
    handle_tool,
    index_to_col,
    main,
    parse_cell_ref,
)

EXPECTED_MANIFEST_KEYS = {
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


def test_manifest_matches_v2_schema() -> None:
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    assert set(manifest.keys()) == EXPECTED_MANIFEST_KEYS
    assert manifest["id"] == PLUGIN_ID == "superai-sheet-office"
    assert manifest["slug"] == "superai-sheet-office"
    assert manifest["category"] == "文档与渲染"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-sheet-office"
    assert manifest["zero_trust_verified"] is True


def test_cell_ref_and_column_helpers() -> None:
    assert col_to_index("A") == 1
    assert col_to_index("Z") == 26
    assert col_to_index("AA") == 27
    assert index_to_col(27) == "AA"
    assert parse_cell_ref("Budget!$C$12") == ("Budget", 3, 12)
    with pytest.raises(FormulaError):
        parse_cell_ref("invalid-ref")


def test_safe_formula_evaluator_functions_and_cross_sheet() -> None:
    engine = SheetOfficeEngine()
    assert engine.evaluate_formula("=SUM(B2:B5)", sheet="Budget")["value"] == 22500
    assert engine.evaluate_formula("=AVG(B2:B5)", sheet="Budget")["value"] == 5625
    assert engine.evaluate_formula("=MIN(B2:B5)", sheet="Budget")["value"] == 2800
    assert engine.evaluate_formula("=MAX(B2:B5)", sheet="Budget")["value"] == 12000
    assert engine.evaluate_formula("=COUNT(B2:B5)", sheet="Budget")["value"] == 4
    assert engine.evaluate_formula('=IF(C3>B3,"Over","OK")', sheet="Budget")["value"] == "Over"
    assert engine.evaluate_formula("=ABS(-42)+ROUND(3.14159,2)", sheet="Budget")["value"] == 45.14
    assert engine.evaluate_formula('=CONCAT("Q4","-OK")', sheet="Budget")["value"] == "Q4-OK"

    summary = engine.inspect_workbook(scope="trunk", sheet="Summary")
    assert summary["sheets"]["Summary"]["cells"]["B2"]["value"] == 22500
    assert summary["sheets"]["Summary"]["cells"]["B3"]["value"] == 21950
    assert summary["sheets"]["Summary"]["cells"]["B4"]["value"] == -550


def test_formula_error_detection_div_zero_cycle_and_unknown_fn() -> None:
    engine = SheetOfficeEngine()
    div_err = engine.evaluate_formula("=10/0", sheet="Budget")
    assert div_err["ok"] is False and div_err["error"] == "#DIV/0!"

    bad_fn = engine.evaluate_formula("=NO_SUCH_FUNC(1)", sheet="Budget")
    assert bad_fn["ok"] is False and bad_fn["error"] == "#NAME?"

    wt = engine.create_worktree("cycle-test")
    engine.edit_cells(wt["worktree_id"], "Budget", {"D2": "=D3+1", "D3": "=D2+1"})
    insp = engine.inspect_workbook(scope=wt["worktree_id"], sheet="Budget")
    assert insp["sheets"]["Budget"]["cells"]["D2"]["error"] == "#CYCLE!"


def test_worktree_lifecycle_diff_and_persistence(tmp_path: Path) -> None:
    state_file = tmp_path / "office_state.json"
    engine = SheetOfficeEngine(state_path=state_file)
    wt = engine.create_worktree("budget-rev-2")
    wid = wt["worktree_id"]

    engine.edit_cells(wid, "Budget", {"C3": 4200, "A9": "Contingency", "B9": 1000})
    diff = engine.diff_worktree(wid, compare_against="trunk")
    assert diff["summary"]["modified"] >= 1
    assert diff["summary"]["added"] >= 2
    assert any(c["sheet"] == "Budget" and c["cell"] == "C3" and c["after_value"] == 4200 for c in diff["changes"])

    # Cannot merge without explicit confirm=True
    denied = engine.manage_worktree("merge", worktree_id=wid, confirm=False)
    assert denied["ok"] is False and denied["error"] == "approval_required"

    assert engine.manage_worktree("ready", worktree_id=wid)["state"] == "ready"
    assert engine.edit_cells(wid, "Budget", {"C3": 4100})["ok"] is False
    assert engine.manage_worktree("reopen", worktree_id=wid)["state"] == "draft"
    assert engine.manage_worktree("merge", worktree_id=wid, confirm=True)["state"] == "merged"
    assert engine.inspect_workbook("trunk", "Budget")["sheets"]["Budget"]["cells"]["C3"]["value"] == 4200
    assert state_file.exists()

    reloaded = SheetOfficeEngine(state_path=state_file)
    assert reloaded.inspect_workbook("trunk", "Budget")["version"] == 2

    # Discard workflow
    wt2 = reloaded.create_worktree("to-discard")
    reloaded.edit_cells(wt2["worktree_id"], "Budget", {"C3": 9999})
    assert reloaded.manage_worktree("discard", worktree_id=wt2["worktree_id"], confirm=True)["state"] == "discarded"
    assert reloaded.inspect_workbook("trunk", "Budget")["sheets"]["Budget"]["cells"]["C3"]["value"] == 4200


def test_review_comments_and_exports() -> None:
    engine = SheetOfficeEngine()
    added = engine.add_comment("Budget", "C3", "Please verify storage invoice.", author="qa", severity="warning")
    cid = added["comment"]["id"]
    assert engine.inspect_workbook()["open_comments"] == 1
    resolved = engine.resolve_comment(cid)
    assert resolved["comment"]["resolved"] is True
    assert engine.inspect_workbook()["open_comments"] == 0

    csv_out = engine.export_sheet("csv", sheet="Summary")
    assert csv_out["ok"] is True and "Total Planned,22500" in csv_out["content"]
    md_out = engine.export_sheet("markdown", sheet="Summary")
    assert "| Metric | Value |" in md_out["content"]
    json_out = engine.export_sheet("json", sheet="Summary")
    parsed = json.loads(json_out["content"])
    assert len(parsed["rows"]) == 4


def test_tool_spec_handle_tool_and_errors() -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    assert {t["name"] for t in TOOL_SPEC} == {
        "office_inspect_workbook",
        "office_eval_formula",
        "office_manage_worktree",
        "office_edit_cells",
        "office_diff_worktree",
        "office_review_and_export",
    }
    assert handle_tool("office_inspect_workbook", {"scope": "trunk"})["scope"] == "trunk"
    assert handle_tool("office_eval_formula", {"formula": "=2+3*4"})["value"] == 14
    wt_list = handle_tool("office_manage_worktree", {"action": "list"})
    assert wt_list["ok"] is True and len(wt_list["worktrees"]) >= 1
    wid = wt_list["worktrees"][0]["id"]
    assert handle_tool("office_diff_worktree", {"worktree_id": wid})["total_changes"] >= 1
    assert handle_tool("office_review_and_export", {"action": "export", "format": "csv", "sheet": "Budget"})["ok"] is True

    with pytest.raises(ValueError):
        handle_tool("office_unknown", {})
    with pytest.raises(KeyError):
        handle_tool("office_inspect_workbook", {"scope": "wt-missing"})
    with pytest.raises(ValueError):
        handle_tool("office_review_and_export", {"action": "export", "format": "xml"})


def test_cli_list_tools_invoke_and_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID and len(listed["tools"]) == 6

    assert main(["--tool", "office_eval_formula", "--args", '{"formula":"=SUM(B2:B5)","sheet":"Budget"}']) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["value"] == 22500

    assert main(["--tool", "office_eval_formula", "--args", "{broken"]) == 2
    assert main(["--tool", "office_unknown", "--args", "{}"]) == 1


def test_ui_html_self_contained_and_aesthetic() -> None:
    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert not re.search(r"<script[^>]+src=", html, re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=", html, re.IGNORECASE)
    assert "<iframe" not in html.lower()
    assert "".join(("ev", "al", "(")) not in html
    assert "".join(("document", ".", "write", "(")) not in html

    urls = set(re.findall(r"https?://[^\s\"'<>)]+", html))
    assert urls.issubset({
        "https://superai.fan",
        "https://superai.fan/plugins/superai-sheet-office",
        "https://github.com/superai-fan",
    })


def test_clean_room_source_has_no_network_or_dynamic_exec() -> None:
    src_text = (PLUGIN_ROOT / "src" / "superai_sheet_office.py").read_text(encoding="utf-8")
    for mod in ("requests", "urllib", "httpx", "aiohttp", "socket"):
        assert not re.search(rf"^\s*(?:import|from)\s+{mod}\b", src_text, re.MULTILINE)
    dyn_pat = r"\b" + "".join(("ev", "al")) + r"\s*\(|\b" + "".join(("ex", "ec")) + r"\s*\(|" + "".join(("__", "import", "__")) + r"\s*\("
    assert not re.search(dyn_pat, src_text)
    assert "".join(("except ", "Exception", ": pass")) not in src_text
