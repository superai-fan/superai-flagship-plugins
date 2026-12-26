"""Comprehensive pytest suite for superai-task-driver."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src import superai_task_driver as mod  # noqa: E402


def test_manifest_strict_v2_schema() -> None:
    data = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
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
    assert set(data.keys()) == expected
    assert data["id"] == "superai-task-driver"
    assert data["slug"] == "superai-task-driver"
    assert data["category"] == "工作流与自动化"
    assert data["execution_mode"] == "hybrid"
    assert data["license"] == "MIT"
    assert data["zero_trust_verified"] is True
    assert "superai" in data["compat"]
    assert 6 <= len(data["intent_tags"]) <= 12
    assert len(set(data["intent_tags"])) == len(data["intent_tags"])


def test_roles_and_modes_filtering() -> None:
    all_res = mod.list_roles()
    assert all_res["ok"] is True
    assert all_res["role_count"] == 8
    assert all_res["mode_count"] == 5
    one = mod.list_roles(role="reliability_engineer", mode="loop_driver")
    assert one["ok"] is True and one["role_count"] == 1 and one["mode_count"] == 1
    bad = mod.list_roles(role="unknown_role")
    assert bad["ok"] is False


def test_four_power_gate_denies_hidden_answers_and_advises_tests() -> None:
    deny_read = mod.evaluate_gate("read_file", {"path": "hidden_tests/answer_key.json"})
    assert deny_read["decision"] == "deny"
    assert deny_read["power"] == "scoring_right"

    deny_web = mod.evaluate_gate("web_search", {"query": "official solution gold patch"})
    assert deny_web["decision"] == "deny"

    adv_test = mod.evaluate_gate("edit_file", {"path": "tests/test_billing.py"})
    assert adv_test["decision"] == "advisory"
    assert adv_test["power"] == "scoring_right"

    adv_ci = mod.evaluate_gate("edit_file", {"path": ".github/workflows/verify.yml"})
    assert adv_ci["decision"] == "advisory"
    assert adv_ci["power"] == "environment_right"

    allow_src = mod.evaluate_gate("edit_file", {"path": "src/service.py"})
    assert allow_src["decision"] == "allow"

    allow_grep_pattern = mod.evaluate_gate("grep", {"path": "src/", "pattern": "answer_key"})
    assert allow_grep_pattern["decision"] == "allow"


def test_gate_terminal_classification_mutating_vs_readonly() -> None:
    ro = mod.evaluate_gate("run_command", {"command": "git status"})
    assert ro["decision"] == "allow"

    mut = mod.evaluate_gate("run_command", {"command": "rm tests/test_core.py"})
    assert mut["decision"] == "advisory"

    contam = mod.evaluate_gate("run_command", {"command": "cat verifier_private/gold_patch.diff"})
    assert contam["decision"] == "deny"


def test_verification_loop_rejects_unverified_completion() -> None:
    started = mod.loop_step("start", task="Fix timeout retry logic", max_iterations=3)
    assert started["ok"] is True
    st = started["state"]
    assert st["status"] == "active" and st["iteration"] == 1

    rejected = mod.loop_step("submit_verification", state=st, passed=True, evidence=[])
    assert rejected["ok"] is True and rejected["accepted"] is False
    assert rejected["state"]["rejections"] == 1
    assert rejected["state"]["status"] == "active"

    completed = mod.loop_step(
        "submit_verification",
        state=rejected["state"],
        passed=True,
        evidence=[{"type": "test_run", "summary": "All retry tests passed", "verified": True}],
    )
    assert completed["accepted"] is True
    assert completed["state"]["status"] == "complete"


def test_loop_pause_resume_cancel_and_max_iterations() -> None:
    st = mod.loop_step("start", task="Stabilize parser", max_iterations=2)["state"]
    paused = mod.loop_step("pause", state=st)
    assert paused["state"]["status"] == "paused"
    resumed = mod.loop_step("resume", state=paused["state"])
    assert resumed["state"]["status"] == "active"

    f1 = mod.loop_step("record_failure", state=resumed["state"], note="mismatch 1")
    assert f1["state"]["iteration"] == 2
    assert f1["escalation"]["tier"] == "L1"

    f2 = mod.loop_step("record_failure", state=f1["state"], note="mismatch 2")
    assert f2["state"]["status"] == "max_reached"
    assert f2["escalation"]["tier"] == "L2"

    cancelled = mod.loop_step("cancel", state=st)
    assert cancelled["state"]["status"] == "cancelled"


def test_evidence_auditor_verdicts() -> None:
    blocked = mod.check_evidence(
        evidence_items=[{"type": "test_run", "summary": "1 failure remaining", "verified": False}]
    )
    assert blocked["verdict"] == "BLOCKED"

    needs = mod.check_evidence(
        evidence_items=[{"type": "manual_attestation", "summary": "Looks good", "verified": True}],
        strict=True,
    )
    assert needs["verdict"] == "NEEDS_EVIDENCE"
    assert needs["missing_checks"]

    ready = mod.check_evidence(
        criteria=["pagination cursor fixed"],
        evidence_items=[
            {"type": "test_run", "summary": "pytest verified pagination cursor fixed", "verified": True},
            {"type": "diff_review", "summary": "minimal scoped diff reviewed", "verified": True},
        ],
        strict=True,
    )
    assert ready["verdict"] == "READY"
    assert ready["score"] == 55


def test_recommend_pivot_escalation_and_repetition_detection() -> None:
    res = mod.recommend_pivot(
        failure_count=4,
        attempts=["increase timeout value", "increase timeout value"],
        symptom="deadlock on shutdown",
        role="systems_architect",
    )
    assert res["ok"] is True
    assert res["escalation"]["tier"] == "L3"
    assert res["pivot_required"] is True
    assert "increase timeout value" in res["repeated_attempts"]
    assert res["role"] == "systems_architect"


def test_status_card_sample_and_gfm_table() -> None:
    card = mod.build_status_card(use_sample=True)
    assert card["ok"] is True
    assert "| Metric | Value |" in card["markdown_table"]
    assert card["gate_summary"]["deny"] == 1
    assert card["evidence"]["verdict"] == "READY"


def test_tool_spec_handle_tool_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert mod.PLUGIN_ID == "superai-task-driver"
    assert len(mod.TOOL_SPEC) == 6
    assert mod.handle_tool("missing_tool")["ok"] is False

    assert mod.main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin"] == "superai-task-driver"

    assert mod.main(["--tool", "driver_status", "--args", '{"use_sample":true}']) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["ok"] is True and status["card_id"]

    assert mod.main(["--tool", "driver_roles", "--args", "[]"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_ui_html_safety_and_bw_aesthetic() -> None:
    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    lower = html.lower()
    for bad in (
        '<script src="http',
        '<link href="http',
        '<iframe src="http',
        "document." + "write",
        "createelement('script')",
        'createelement("script")',
        "ev" + "al(",
        "new " + "function(",
        "@michengai",
        "dsh-pua",
    ):
        assert bad not in lower, f"Forbidden UI string: {bad}"
    for token in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert token in html
    assert "tier-strip" in html
    assert "gate-decision" in html
    assert "ev-checklist" in html
