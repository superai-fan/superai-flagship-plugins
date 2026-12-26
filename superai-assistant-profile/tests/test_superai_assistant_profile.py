"""Tests for superai-assistant-profile plugin."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from src.superai_assistant_profile import (
    BUILTIN_PRESETS,
    PLUGIN_ID,
    TOOL_SPEC,
    AssistantProfileManager,
    handle_tool,
    main,
    parse_memory_markdown,
    render_memory_markdown,
)


def test_manifest_schema_contract() -> None:
    manifest = json.loads((PLUGIN_DIR / "superai-plugin.json").read_text(encoding="utf-8"))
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
    assert set(manifest.keys()) == expected
    assert manifest["id"] == PLUGIN_ID == "superai-assistant-profile"
    assert manifest["category"] == "身份与通信"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])


def test_profile_presets_and_char_warning() -> None:
    mgr = AssistantProfileManager()
    assert len(BUILTIN_PRESETS) == 3
    assert mgr.apply_preset("default-1")["profile"]["name"] == "Nova"
    assert mgr.save_custom_preset("my-style", "My Style")["ok"] is True
    assert mgr.save_custom_preset("default-1", "Nope")["code"] == "E_BUILTIN_LOCKED"
    mgr.update_profile(persona="x" * 2050)
    assert mgr.get_profile()["persona_over_warn"] is True
    assert mgr.delete_custom_preset("my-style")["ok"] is True


def test_prompt_segments_minimal_subagent_and_native_fallback() -> None:
    mgr = AssistantProfileManager()
    mgr.memory_add("Prefer ISO-8601 UTC timestamps.")

    std = mgr.render_prompt_segments(mode="standard", is_subagent=False)
    assert [s["id"] for s in std["segments"]] == ["persona:prefix", "memory:assistant"]
    assert std["segments"][0]["order"] == 0
    assert std["segments"][0]["complete"] is False
    assert std["segments"][1]["order"] == 500
    assert std["preserves_history_prefix"] is True

    minimal = mgr.render_prompt_segments(mode="minimal", is_subagent=False)
    assert minimal["segments"][0]["complete"] is True

    sub = mgr.render_prompt_segments(mode="standard", is_subagent=True)
    assert [s["id"] for s in sub["segments"]] == ["memory:assistant"]

    mgr.update_profile(name="", language="", persona="")
    empty = mgr.render_prompt_segments()
    assert all(s["id"] != "persona:prefix" for s in empty["segments"])


def test_memory_vault_dedup_auto_gate_and_markdown_roundtrip() -> None:
    mgr = AssistantProfileManager()
    assert mgr.memory_add("Auto note", require_auto=True)["code"] == "E_AUTO_MEMORY_DISABLED"
    mgr.update_profile(memory_enabled=True, auto_memory=True)
    assert mgr.memory_add("Prefer concise evidence based answers", require_auto=True, ts="2026-01-01 10:00")["ok"] is True
    dup = mgr.memory_add("Prefer concise evidence based answers!", ts="2026-01-02 12:00")
    assert dup["deduplicated"] is True
    assert dup["total"] == 1
    assert dup["entry"]["ts"] == "2026-01-02 12:00"

    md = render_memory_markdown(mgr.state["memory"])
    parsed = parse_memory_markdown(md)
    assert len(parsed) == 1 and "evidence based" in parsed[0]["text"]
    assert mgr.memory_delete(0)["ok"] is True
    assert mgr.memory_delete(99)["code"] == "E_INDEX_OUT_OF_RANGE"


def test_fail_closed_distillation() -> None:
    mgr = AssistantProfileManager()
    no_facts = mgr.distill_messages([{"role": "user", "content": "Hello! Nice weather today."}])
    assert no_facts["ok"] is False and no_facts["code"] == "E_NO_USABLE_FACTS"
    assert mgr.memory_list()["total"] == 0

    good = mgr.distill_messages(
        [
            {"role": "user", "content": "I prefer concise bullet points with metrics. Always keep logs in UTC."},
            {"role": "user", "content": "Remember never to skip tests.", "selected": False},
        ]
    )
    assert good["ok"] is True
    assert good["added_count"] == 2


def test_safe_session_cleanup_and_persistence(tmp_path: Path) -> None:
    mgr = AssistantProfileManager(store_dir=tmp_path)
    mgr.register_session("proj-a", "s-run", "Live", status="running", size_kb=300)
    mgr.register_session("proj-a", "s-idle", "Done", status="idle", size_kb=120)

    assert mgr.delete_session("proj-a", "s-run")["code"] == "E_SESSION_RUNNING"
    assert mgr.delete_session("../bad", "s-idle")["code"] == "E_INVALID_LAYOUT"

    dry = mgr.delete_session("proj-a", "s-idle", dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True and dry["freed_kb"] == 120
    assert (tmp_path / "sessions" / "proj-a" / "s-idle").exists()

    removed = mgr.delete_session("proj-a", "s-idle")
    assert removed["ok"] is True
    assert not (tmp_path / "sessions" / "proj-a" / "s-idle").exists()

    reloaded = AssistantProfileManager(store_dir=tmp_path)
    assert "proj-a/s-run" in reloaded.state["sessions"]
    assert "proj-a/s-idle" not in reloaded.state["sessions"]


def test_tool_spec_handle_tool_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert {t["name"] for t in TOOL_SPEC} == {
        "profile_manage",
        "profile_render",
        "memory_vault",
        "memory_distill",
        "session_list",
        "session_cleanup",
    }
    store = str(tmp_path)
    assert handle_tool("profile_manage", {"op": "update", "name": "Sol", "store_dir": store})["profile"]["name"] == "Sol"
    assert handle_tool("profile_render", {"mode": "minimal", "store_dir": store})["ok"] is True
    assert handle_tool("memory_vault", {"op": "add", "fact": "Always run pytest before handoff.", "store_dir": store})["ok"] is True
    assert handle_tool("memory_distill", {"messages": [{"content": "Remember our deadline is Friday."}], "store_dir": store})["ok"] is True
    assert handle_tool("session_list", {"op": "register", "project": "p1", "session_id": "s1", "status": "idle", "store_dir": store})["ok"] is True
    assert handle_tool("session_cleanup", {"project": "p1", "session_id": "s1", "store_dir": store})["ok"] is True
    assert handle_tool("unknown")["code"] == "E_UNKNOWN_TOOL"

    assert main(["--list-tools"]) == 0
    assert json.loads(capsys.readouterr().out)["plugin_id"] == PLUGIN_ID
    assert main(["--tool", "profile_manage", "--args", "{bad"]) == 1


def test_ui_minimalist_and_zero_external_assets() -> None:
    html = (PLUGIN_DIR / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert not re.search(r"<script[^>]+src=", html, flags=re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=", html, flags=re.IGNORECASE)
    assert not re.search(r"<iframe\b", html, flags=re.IGNORECASE)
    assert ("ev" + "al" + "(") not in html
    assert ("document." + "write") not in html
    assert "https://" not in html
    assert "http://" not in html
