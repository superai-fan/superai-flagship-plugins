"""Tests for superai-persona-switcher plugin."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_persona_switcher import (
    NONE_PERSONA,
    PERSONA_ORDER,
    PERSONA_SECTION,
    PLUGIN_ID,
    TOOL_SPEC,
    PersonaSwitcherEngine,
    handle_tool,
    main,
    parse_role_markdown,
)


def test_parse_role_markdown_strips_forbidden_fields() -> None:
    doc = """---
id: Coach-Alpha
name: Alpha Coach
description: Encouraging mentor
tone: warm
tools: [shell, fs]
denyTools: [web]
model: custom-model
skillsDir: ./skills
---

Speak warmly and break problems into tiny steps.
"""
    parsed = parse_role_markdown(doc)
    assert parsed["ok"] is True
    assert parsed["role"]["id"] == "coach-alpha"
    assert parsed["role"]["tone"] == "warm"
    assert "tiny steps" in parsed["role"]["body"]
    assert set(parsed["ignored_fields"]) == {"tools", "denyTools", "model", "skillsDir"}

    assert parse_role_markdown("---\nid: empty\n---\n")["ok"] is False
    assert parse_role_markdown("---\nid: broken")["ok"] is False


def test_per_session_isolation_and_capability_invariance() -> None:
    engine = PersonaSwitcherEngine()
    base_probe = handle_tool("persona_probe", {"session_id": "s1"}, engine=engine)
    base_digest = base_probe["capabilities_digest"]

    sw = handle_tool(
        "persona_session_switch",
        {"session_id": "s1", "role_id": "reviewer-sharp"},
        engine=engine,
    )
    assert sw["ok"] is True
    assert sw["role_id"] == "reviewer-sharp"
    assert sw["source"] == "session_bound"
    assert sw["capabilities_unchanged"] is True
    assert sw["capabilities_digest"] == base_digest
    assert sw["section"]["section_name"] == PERSONA_SECTION
    assert sw["section"]["order"] == PERSONA_ORDER

    other = handle_tool("persona_session_switch", {"action": "get", "session_id": "s2"}, engine=engine)
    assert other["role_id"] is None
    assert other["section"]["text"] == NONE_PERSONA


def test_explicit_none_blocks_default_role_drift() -> None:
    engine = PersonaSwitcherEngine()
    engine.session_switch({"action": "set_default", "role_id": "mentor-calm"})

    # Fresh session inherits default_role
    fresh = engine.session_switch({"action": "get", "session_id": "new-chat"})
    assert fresh["role_id"] == "mentor-calm"
    assert fresh["source"] == "default_role"

    # Explicit clear records role_id=None and blocks default_role from re-claiming
    cleared = engine.session_switch({"action": "clear", "session_id": "new-chat"})
    assert cleared["ok"] is True
    assert cleared["role_id"] is None
    assert cleared["source"] == "explicit_none"
    assert cleared["section"]["text"] == NONE_PERSONA

    after = engine.probe({"session_id": "new-chat"})
    assert after["active_role"] is None
    assert after["explicit_none_active"] is True


def test_role_library_crud_and_search() -> None:
    engine = PersonaSwitcherEngine()
    created = handle_tool(
        "persona_role_manage",
        {
            "action": "create",
            "id": "socratic-guide",
            "name": "Socratic Guide",
            "tone": "calm",
            "body": "Guide with thoughtful questions.",
            "tools": ["ignored_tool"],
        },
        engine=engine,
    )
    assert created["ok"] is True
    assert created["ignored_fields"] == ["tools"]

    listed = handle_tool("persona_role_list", {"query": "socratic"}, engine=engine)
    assert listed["count"] == 1

    engine.session_switch({"session_id": "s9", "role_id": "socratic-guide"})
    engine.session_switch({"action": "set_default", "role_id": "socratic-guide"})

    deleted = engine.role_manage({"action": "delete", "id": "socratic-guide"})
    assert deleted["ok"] is True
    assert engine.default_role is None
    assert engine.session_switch({"action": "get", "session_id": "s9"})["role_id"] is None


def test_mascot_visibility_conditions_and_prefs() -> None:
    engine = PersonaSwitcherEngine()
    engine.session_switch({"session_id": "s-m", "role_id": "mentor-calm"})

    vis1 = handle_tool("persona_mascot_bind", {"action": "status", "session_id": "s-m"}, engine=engine)
    assert vis1["visible"] is True

    # Unbind emblem -> hidden
    engine.mascot_bind({"action": "unbind", "role_id": "mentor-calm"})
    assert engine.mascot_bind({"action": "status", "session_id": "s-m"})["visible"] is False

    # Rebind + disable master switch -> hidden
    engine.mascot_bind({"action": "bind", "role_id": "mentor-calm", "shape": "wave", "label": "Wave"})
    prefs = engine.mascot_bind({"action": "prefs", "enabled": False, "scale": 9.9, "animation": "off"})
    assert prefs["mascot_prefs"]["scale"] == 2.5
    assert prefs["mascot_prefs"]["animation"] == "off"
    assert engine.mascot_bind({"action": "status", "session_id": "s-m"})["visible"] is False


def test_edge_cases_and_errors() -> None:
    engine = PersonaSwitcherEngine()
    assert handle_tool("unknown_tool", {}, engine=engine)["ok"] is False
    assert engine.role_manage({"action": "create", "id": "bad", "body": "   "})["ok"] is False
    assert engine.role_manage({"action": "get", "id": "missing"})["ok"] is False
    assert engine.session_switch({"session_id": "x", "role_id": "missing"})["ok"] is False
    assert engine.mascot_bind({"action": "bind", "role_id": "mentor-calm", "shape": "invalid"})["ok"] is False
    assert engine.mascot_bind({"action": "prefs", "animation": "invalid"})["ok"] is False


def test_snapshot_persistence_roundtrip(tmp_path: Path) -> None:
    store = tmp_path / "persona_state.json"
    e1 = PersonaSwitcherEngine(storage_path=store)
    e1.session_switch({"session_id": "chat-42", "role_id": "analyst-terse"})
    e1.session_switch({"action": "clear", "session_id": "chat-99"})

    e2 = PersonaSwitcherEngine(storage_path=store)
    assert e2.session_switch({"action": "get", "session_id": "chat-42"})["role_id"] == "analyst-terse"
    assert e2.session_switch({"action": "get", "session_id": "chat-99"})["source"] == "explicit_none"


def test_tool_spec_cli_and_ui_compliance(tmp_path: Path, capsys) -> None:
    assert PLUGIN_ID == "superai-persona-switcher"
    assert 4 <= len(TOOL_SPEC) <= 6

    assert main(["--list-tools"]) == 0
    assert json.loads(capsys.readouterr().out)["plugin_id"] == PLUGIN_ID

    store = tmp_path / "cli_ps.json"
    assert main(["--store", str(store), "--tool", "persona_status", "--args", "{}"]) == 0
    assert json.loads(capsys.readouterr().out)["role_count"] == 4

    assert main(["--tool", "persona_status", "--args", "{invalid"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False

    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected_keys = {
        "id", "slug", "name_en", "name_zh", "version", "category", "execution_mode",
        "compat", "license", "intent_tags", "summary_en", "summary_zh", "homepage", "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected_keys
    assert manifest["category"] == "身份与通信"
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
