"""Tests for superai-agent-teams plugin."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_agent_teams import (
    PLUGIN_ID,
    TOOL_SPEC,
    AgentTeamsEngine,
    handle_tool,
    main,
)


def test_staged_create_approve_and_schedule_delivery_profile() -> None:
    engine = AgentTeamsEngine()
    created = handle_tool(
        "agent_team_create",
        {"name": "Launch Squad", "goal": "Deliver v1 cleanly", "profile": "delivery", "approval": "required"},
        engine=engine,
    )
    assert created["ok"] is True
    tid = created["team"]["team_id"]
    assert created["team"]["phase"] == "staged"
    assert len(created["team"]["members"]) == 3
    assert len(created["team"]["tasks"]) == 3
    assert created["team"]["dag_layers"] == [["t1"], ["t2"], ["t3"]]

    # Cannot schedule before approval
    blocked = handle_tool("agent_team_schedule", {"team_id": tid, "action": "kick"}, engine=engine)
    assert blocked["ok"] is False

    approved = handle_tool("agent_team_schedule", {"team_id": tid, "action": "approve"}, engine=engine)
    assert approved["ok"] is True
    assert approved["phase"] == "running"
    assert len(approved["dispatched"]) == 1
    assert approved["dispatched"][0]["task_id"] == "t1"
    assert approved["dispatched"][0]["member"] == "architect"


def test_attempt_fencing_and_reassignment_revocation() -> None:
    engine = AgentTeamsEngine()
    engine.create_team({"name": "Alpha", "goal": "Fence test", "approval": "automatic"})
    engine.member_ops({"action": "add", "name": "dev-a", "role": "Engineer"})
    engine.member_ops({"action": "add", "name": "dev-b", "role": "Engineer"})
    t = engine.task_ops({"action": "create", "subject": "Build API", "assignee": "dev-a"})["task"]

    dispatched = engine.schedule_ops({"action": "kick"})["dispatched"]
    old_att = dispatched[0]["attempt_id"]

    # Wrong attempt_id rejected
    bad = engine.task_ops({"action": "update", "task_id": t["task_id"], "status": "completed", "attempt_id": "att-stale"})
    assert bad["ok"] is False
    assert bad["error"] == "attempt_id_mismatch"

    # Reassign revokes old attempt
    reassigned = engine.task_ops({"action": "reassign", "task_id": t["task_id"], "assignee": "dev-b"})
    assert reassigned["ok"] is True
    assert reassigned["revoked_attempt_id"] == old_att

    ticket2 = engine.schedule_ops({"action": "claim", "task_id": t["task_id"], "member": "dev-b"})["ticket"]
    assert ticket2["attempt"] == 2
    assert ticket2["attempt_id"] != old_att

    ok = engine.task_ops(
        {"action": "update", "task_id": t["task_id"], "status": "completed", "attempt_id": ticket2["attempt_id"], "output": "Done"}
    )
    assert ok["ok"] is True
    assert ok["task"]["status"] == "completed"


def test_quality_gate_verdicts_block_downstream_on_fail() -> None:
    engine = AgentTeamsEngine()
    engine.create_team({"name": "GateTeam", "goal": "Check gates", "profile": "delivery", "approval": "automatic"})

    req_ticket = engine.schedule_ops({"action": "kick"})["dispatched"][0]
    # Gate requires verdict='pass'
    no_verdict = engine.task_ops(
        {"action": "update", "task_id": "t1", "status": "completed", "attempt_id": req_ticket["attempt_id"]}
    )
    assert no_verdict["ok"] is False

    # needs_revision turns gate into failed and blocks downstream
    rev = engine.task_ops(
        {
            "action": "update",
            "task_id": "t1",
            "status": "completed",
            "attempt_id": req_ticket["attempt_id"],
            "verdict": "needs_revision",
            "findings": [{"id": "REQ-001", "severity": "high", "problem": "Missing SLA", "required_fix": "Add target"}],
        }
    )
    assert rev["ok"] is True
    assert rev["task"]["status"] == "failed"
    assert rev["task"]["findings"][0]["id"] == "REQ-001"
    assert engine.schedule_ops({"action": "kick"})["dispatched_count"] == 0


def test_collect_dependency_outputs_and_tool_policy_guard() -> None:
    engine = AgentTeamsEngine()
    engine.create_team({"name": "Deps", "goal": "Collect outputs", "approval": "automatic"})
    m = engine.member_ops({"action": "add", "name": "eng", "tool_policy": "researcher"})["member"]
    assert "agent_team_status" in m["tool_filter"]["allow"]
    assert "agent_team_create" in m["tool_filter"]["deny"]
    assert engine.member_ops({"action": "add", "name": "bad", "tool_policy": "missing"})["ok"] is False

    engine.task_ops({"action": "create", "subject": "Step 1", "assignee": "eng"})
    engine.task_ops({"action": "create", "subject": "Step 2", "assignee": "eng", "dependencies": ["t1"]})
    tk1 = engine.schedule_ops({"action": "kick"})["dispatched"][0]
    engine.task_ops({"action": "update", "task_id": "t1", "status": "completed", "attempt_id": tk1["attempt_id"], "output": "Found spec"})

    deps = engine.schedule_ops({"action": "collect_deps", "task_id": "t2"})
    assert deps["ok"] is True
    assert deps["dependencies"][0]["output"] == "Found spec"


def test_generation_scoped_mailbox_and_halt_resume() -> None:
    engine = AgentTeamsEngine()
    engine.create_team({"name": "Mail", "goal": "Mailbox test", "approval": "automatic"})
    engine.member_ops({"action": "add", "name": "worker"})
    engine.task_ops({"action": "create", "subject": "Task", "assignee": "worker"})
    tk = engine.schedule_ops({"action": "kick"})["dispatched"][0]

    handle_tool(
        "agent_team_message",
        {"action": "send", "sender": "captain", "recipient": "worker", "content": "Active hint", "task_id": "t1", "attempt_id": tk["attempt_id"]},
        engine=engine,
    )
    handle_tool(
        "agent_team_message",
        {"action": "send", "sender": "captain", "recipient": "worker", "content": "Old hint", "task_id": "t1", "attempt_id": "att-old"},
        engine=engine,
    )
    cur = handle_tool("agent_team_message", {"action": "read", "recipient": "worker", "current_only": True, "mark_read": True}, engine=engine)
    assert cur["count"] == 1
    assert cur["messages"][0]["content"] == "Active hint"
    assert cur["messages"][0]["read"] is True

    halted = engine.schedule_ops({"action": "halt"})
    assert halted["halted"] is True
    assert engine.task_ops({"action": "list"})["tasks"][0]["status"] == "cancelled"
    resumed = engine.schedule_ops({"action": "resume"})
    assert resumed["halted"] is False


def test_error_and_member_remove_edge_cases() -> None:
    engine = AgentTeamsEngine()
    assert handle_tool("unknown_tool", {}, engine=engine)["ok"] is False
    assert engine.create_team({"name": "", "goal": ""})["ok"] is False
    engine.create_team({"name": "Edge", "goal": "Edge tests", "approval": "automatic"})
    assert engine.member_ops({"action": "add", "name": "captain"})["ok"] is False
    assert engine.task_ops({"action": "create", "subject": "Bad dep", "dependencies": ["missing"]})["ok"] is False

    engine.member_ops({"action": "add", "name": "temp"})
    engine.task_ops({"action": "create", "subject": "T", "assignee": "temp"})
    engine.schedule_ops({"action": "kick"})
    rem = engine.member_ops({"action": "remove", "name": "temp"})
    assert rem["ok"] is True
    assert engine.task_ops({"action": "list"})["tasks"][0]["status"] == "pending"


def test_snapshot_persistence_roundtrip(tmp_path: Path) -> None:
    store = tmp_path / "teams.json"
    e1 = AgentTeamsEngine(storage_path=store)
    e1.create_team({"name": "PersistTeam", "goal": "Save state", "profile": "research"})
    e2 = AgentTeamsEngine(storage_path=store)
    st = e2.status({"team_id": "persistteam"})
    assert st["ok"] is True
    assert st["name"] == "PersistTeam"
    assert len(st["members"]) == 3


def test_tool_spec_cli_and_ui_compliance(tmp_path: Path, capsys) -> None:
    assert PLUGIN_ID == "superai-agent-teams"
    assert 4 <= len(TOOL_SPEC) <= 6

    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID

    store = tmp_path / "cli_teams.json"
    assert main(["--store", str(store), "--tool", "agent_team_status", "--args", "{}"]) == 0
    assert json.loads(capsys.readouterr().out)["team_count"] == 0

    assert main(["--tool", "agent_team_status", "--args", "{bad"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False

    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected_keys = {
        "id", "slug", "name_en", "name_zh", "version", "category", "execution_mode",
        "compat", "license", "intent_tags", "summary_en", "summary_zh", "homepage", "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected_keys
    assert manifest["category"] == "AGI 架构探索"
    assert manifest["execution_mode"] == "hybrid"

    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for token in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert token in html
    low = html.lower()
    assert not re.search(r"<script[^>]+src=", low)
    assert not re.search(r"<link[^>]+href=", low)
    assert "<iframe" not in low
    assert "document.write" not in low
    assert not re.search(r"\beval\s*\(", low)
    low_no_svg = low.replace("http://www.w3.org/2000/svg", "")
    assert "http://" not in low_no_svg
    assert "https://" not in low_no_svg
