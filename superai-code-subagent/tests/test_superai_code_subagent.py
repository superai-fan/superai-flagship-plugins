"""Comprehensive pytest suite for superai-code-subagent."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_code_subagent import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    ProviderConfig,
    SubagentCoordinator,
    evaluate_tool_policy,
    frame_text_task,
    handle_tool,
    main,
    reset_coordinator,
    scrub_environment,
    summarize_diff,
)


@pytest.fixture(autouse=True)
def _reset() -> None:
    reset_coordinator()


def test_manifest_exact_14_keys_and_identity() -> None:
    data = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
        "id", "slug", "name_en", "name_zh", "version", "category",
        "execution_mode", "compat", "license", "intent_tags",
        "summary_en", "summary_zh", "homepage", "zero_trust_verified",
    }
    assert set(data.keys()) == expected
    assert data["id"] == PLUGIN_ID == "superai-code-subagent"
    assert data["slug"] == "superai-code-subagent"
    assert data["category"] == "开发与运行时"
    assert data["execution_mode"] == "local_bridge"
    assert data["compat"] == ["superai", "mcp", "dsh"]
    assert data["license"] == "MIT"
    assert 6 <= len(data["intent_tags"]) <= 12
    assert len(set(data["intent_tags"])) == len(data["intent_tags"])
    assert data["homepage"] == "https://superai.fan/plugins/superai-code-subagent"
    assert data["zero_trust_verified"] is True


def test_environment_scrubbing_and_tombstones() -> None:
    # Synthetic test placeholder names only (no real secrets)
    ambient = {
        "LANG": "en_US.UTF-8",
        "SERVICE_API_KEY": "placeholder-one",
        "CI_ACCESS_TOKEN": "placeholder-two",
        "APP_MODE": "local",
    }
    overlay = {"SERVICE_API_KEY": "explicit-override", "CUSTOM_FLAG": "1"}
    res = scrub_environment(ambient, overlay)
    assert "SERVICE_API_KEY" in res["scrubbed_keys"]
    assert "CI_ACCESS_TOKEN" in res["scrubbed_keys"]
    assert "CI_ACCESS_TOKEN" in res["tombstone_keys"]
    assert "SERVICE_API_KEY" not in res["tombstone_keys"]
    assert res["redacted_env"]["SERVICE_API_KEY"] == "•••"
    assert res["redacted_env"]["CUSTOM_FLAG"] == "1"


def test_task_framing_rejects_empty_and_non_text_blocks() -> None:
    assert frame_text_task([{"type": "text", "text": "Line A"}, {"type": "text", "text": "Line B"}]) == "Line A\nLine B"
    with pytest.raises(ValueError):
        frame_text_task("   ")
    with pytest.raises(ValueError):
        frame_text_task([{"type": "image", "text": "nope"}])
    with pytest.raises(ValueError):
        frame_text_task([])


def test_permission_modes_allowlist_and_bypass_guard() -> None:
    # bypassPermissions must fail closed without explicit acknowledgement
    with pytest.raises(ValueError, match="acknowledge_bypass"):
        ProviderConfig(provider_name="unsafe", permission_mode="bypassPermissions")

    plan_cfg = ProviderConfig(provider_name="planner", permission_mode="plan")
    assert evaluate_tool_policy(plan_cfg, "read_file")["allowed"] is True
    assert evaluate_tool_policy(plan_cfg, "write_file")["allowed"] is False
    assert evaluate_tool_policy(plan_cfg, "ask_user")["allowed"] is False

    dont_ask = ProviderConfig(provider_name="safe", permission_mode="dontAsk")
    assert evaluate_tool_policy(dont_ask, "read_file")["allowed"] is True
    assert evaluate_tool_policy(dont_ask, "run_checks")["allowed"] is True
    assert evaluate_tool_policy(dont_ask, "edit_file")["allowed"] is False
    assert evaluate_tool_policy(dont_ask, "read_file", "../escape")["allowed"] is False

    accept = ProviderConfig(provider_name="editor", permission_mode="acceptEdits", denylist=["write_file"])
    assert evaluate_tool_policy(accept, "edit_file")["allowed"] is True
    assert evaluate_tool_policy(accept, "write_file")["allowed"] is False

    auto = ProviderConfig(provider_name="auto", permission_mode="auto")
    assert evaluate_tool_policy(auto, "run_tests")["allowed"] is True
    assert evaluate_tool_policy(auto, "unknown_tool")["allowed"] is False


def test_strict_result_acceptance_and_trace_isolation() -> None:
    coord = SubagentCoordinator()
    sample_diff = "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,3 @@\n-old\n+new\n+extra\n"
    out = coord.execute_run(
        task="Refactor helper function.",
        scripted_events=[
            {"type": "tool_call", "tool": "read_file", "tokens": 20},
            {"type": "tool_call", "tool": "edit_file", "tokens": 30, "diff": sample_diff},
            {"type": "result", "subtype": "success", "is_error": False, "result": "Refactor complete.", "tokens": 15, "diff": sample_diff},
        ],
    )
    assert out["run"]["stop_reason"] == "completed"
    assert out["run"]["permission_denials"] == 1  # default dontAsk denied edit_file
    assert out["parent_notice"]["answer"] == "Refactor complete."
    assert "trace_event_count" not in out["parent_notice"]
    assert out["run"]["diff_summary"]["files_changed"] == ["app.py"]
    assert out["run"]["diff_summary"]["lines_added"] == 2
    assert out["run"]["diff_summary"]["lines_removed"] == 1


def test_budget_guards_missing_result_and_empty_result() -> None:
    coord = SubagentCoordinator()
    coord.register_provider(ProviderConfig(provider_name="tight", max_turns=2, max_tokens=100))

    over_turn = coord.execute_run(
        task="Run loops",
        provider_name="tight",
        scripted_events=[
            {"type": "turn", "tokens": 10},
            {"type": "turn", "tokens": 10},
            {"type": "turn", "tokens": 10},
        ],
    )
    assert over_turn["run"]["stop_reason"] == "error"
    assert over_turn["run"]["diagnostic"]["stage"] == "budget-guard"
    assert over_turn["run"]["diagnostic"]["category"] == "turn_cap_exceeded"

    over_tok = coord.execute_run(
        task="Large output",
        provider_name="tight",
        scripted_events=[{"type": "turn", "tokens": 250}],
    )
    assert over_tok["run"]["diagnostic"]["category"] == "token_cap_exceeded"

    no_res = coord.execute_run(task="Truncated stream", scripted_events=[{"type": "turn", "tokens": 10}])
    assert no_res["run"]["diagnostic"]["category"] == "missing_terminal_result"

    empty_res = coord.execute_run(
        task="Blank answer",
        scripted_events=[{"type": "result", "subtype": "success", "is_error": False, "result": "   "}],
    )
    assert empty_res["run"]["diagnostic"]["category"] == "empty_result"


def test_cancellation_wins_and_disposal_quiescence() -> None:
    coord = SubagentCoordinator()
    res = coord.execute_run(
        task="Cancel mid-stream",
        scripted_events=[
            {"type": "turn", "tokens": 10},
            {"type": "turn", "cancelled": True},
            {"type": "result", "subtype": "success", "is_error": False, "result": "Should not win"},
        ],
    )
    assert res["run"]["stop_reason"] == "aborted"
    assert res["run"]["diagnostic"] is None
    assert res["run"]["disposal"]["quiescent"] is True

    # Cancel a completed run cleanly via API
    ok = coord.execute_run(task="Done task")
    cancelled = coord.cancel_run(ok["run"]["run_id"])
    assert cancelled["run"]["stop_reason"] == "aborted"
    assert cancelled["parent_notice"]["stop_reason"] == "aborted"


def test_diff_summarizer_flags_traversal() -> None:
    summary = summarize_diff("--- a/x\n+++ b/../outside.py\n@@ -1 +1 @@\n-a\n+b\n")
    assert summary["file_count"] == 1
    assert summary["hunks"] == 1
    assert len(summary["warnings"]) == 1


def test_tool_spec_and_handle_tool_end_to_end() -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    assert {t["name"] for t in TOOL_SPEC} == {
        "subagent_provider_register",
        "subagent_frame_task",
        "subagent_check_permission",
        "subagent_run",
        "subagent_cancel",
        "subagent_status",
    }

    reg = handle_tool("subagent_provider_register", {"provider_name": "reviewer", "permission_mode": "plan", "max_turns": 5})
    assert reg["ok"] is True

    framed = handle_tool("subagent_frame_task", {"provider_name": "reviewer", "task": "Review architecture"})
    assert framed["ok"] is True and framed["framed"]["ask_user_enabled"] is False

    perm = handle_tool("subagent_check_permission", {"provider_name": "reviewer", "tool_name": "write_file"})
    assert perm["ok"] is True and perm["allowed"] is False

    run = handle_tool("subagent_run", {"provider_name": "reviewer", "task": "Inspect error handling"})
    assert run["ok"] is True and run["parent_notice"]["stop_reason"] == "completed"

    st = handle_tool("subagent_status", {})
    assert st["ok"] is True and st["total_runs"] == 1

    assert handle_tool("unknown_tool")["ok"] is False
    assert handle_tool("subagent_cancel", {"run_id": "missing"})["ok"] is False


def test_cli_list_tools_and_stateful_persistence(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 6

    state_file = tmp_path / "runs.json"
    assert main([
        "--state-file", str(state_file),
        "--tool", "subagent_run",
        "--args", json.dumps({"task": "Verify build output"}),
    ]) == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["ok"] is True and state_file.exists()

    reset_coordinator()
    assert main([
        "--state-file", str(state_file),
        "--tool", "subagent_status",
        "--args", "{}",
    ]) == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["ok"] is True and out2["total_runs"] == 1

    assert main(["--tool", "subagent_status", "--args", "{bad"]) == 2
