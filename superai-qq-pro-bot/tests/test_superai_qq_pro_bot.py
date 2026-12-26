"""Comprehensive pytest suite for superai-qq-pro-bot."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_qq_pro_bot import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    PersonaProfile,
    ProBotEngine,
    ProactiveSlot,
    build_onebot_action,
    encode_segments,
    handle_tool,
    in_quiet_hours,
    main,
    parse_segments,
    reset_engine,
)


@pytest.fixture(autouse=True)
def _reset() -> None:
    reset_engine()


def test_manifest_exact_14_keys_and_identity() -> None:
    data = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
        "id", "slug", "name_en", "name_zh", "version", "category",
        "execution_mode", "compat", "license", "intent_tags",
        "summary_en", "summary_zh", "homepage", "zero_trust_verified",
    }
    assert set(data.keys()) == expected
    assert data["id"] == PLUGIN_ID == "superai-qq-pro-bot"
    assert data["slug"] == "superai-qq-pro-bot"
    assert data["category"] == "身份与通信"
    assert data["execution_mode"] == "local_bridge"
    assert data["compat"] == ["superai", "mcp", "dsh"]
    assert data["license"] == "MIT"
    assert 6 <= len(data["intent_tags"]) <= 12
    assert len(set(data["intent_tags"])) == len(data["intent_tags"])
    assert data["homepage"] == "https://superai.fan/plugins/superai-qq-pro-bot"
    assert data["zero_trust_verified"] is True


def test_onebot_segment_codec_and_action_builder() -> None:
    raw = "[CQ:at,qq=self] hello [CQ:face,id=12] world"
    segs = parse_segments(raw)
    assert segs[0] == {"type": "at", "data": {"qq": "self"}}
    assert segs[1]["type"] == "text"
    assert encode_segments(segs) == raw

    act = build_onebot_action("send_group_msg", {"group_id": "group-demo-01", "message": "hi"}, echo="e-1")
    assert act["action"] == "send_group_msg" and act["echo"] == "e-1"
    with pytest.raises(ValueError):
        build_onebot_action("unsupported_action", {})


def test_extension_module_registry_and_sandbox_permissions() -> None:
    eng = ProBotEngine()
    # High-risk permission requires explicit approval
    with pytest.raises(ValueError, match="approve_high_risk"):
        eng.register_module(
            module_id="mod-risky",
            name="Risky Mod",
            hooks=["before_send"],
            permissions=["send_message"],
        )

    ok_mod = eng.register_module(
        module_id="mod-custom-split",
        name="Custom Split",
        hooks=["reply_split", "before_send"],
        permissions=["read_events", "send_message"],
        priority=15,
        approve_high_risk=True,
    )
    assert ok_mod["source"] == "user"
    before_hooks = eng.active_hooks("before_send")
    assert before_hooks[0]["module_id"] == "mod-custom-split"

    eng.set_module_enabled("mod-custom-split", False)
    assert all(m["module_id"] != "mod-custom-split" for m in eng.active_hooks("before_send"))


def test_multi_persona_blender_and_custom_registration() -> None:
    eng = ProBotEngine()
    eng.register_persona(
        PersonaProfile(
            persona_id="doc-guide",
            name="Doc Guide",
            tone="structured",
            warmth=0.5,
            verbosity=0.8,
            humor=0.1,
            wake_words=["docs"],
            interests=["manuals"],
            traits=["clear"],
        )
    )
    blended = eng.blend_personas({"calm-mentor": 3.0, "witty-companion": 1.0})
    assert blended["dominant_persona"] == "calm-mentor"
    assert abs(blended["weights"]["calm-mentor"] - 0.75) < 1e-4
    assert "mentor" in blended["wake_words"] and "buddy" in blended["wake_words"]
    assert 0.0 <= blended["metrics"]["warmth"] <= 1.0


def test_quiet_hours_moderation_allowlist_and_safe_default() -> None:
    assert in_quiet_hours(2, [1, 8]) is True
    assert in_quiet_hours(14, [1, 8]) is False
    assert in_quiet_hours(23, [22, 6]) is True

    eng = ProBotEngine()
    assert eng.policy.enabled is False and eng.policy.dry_run is True

    # Non-allowlisted group blocked
    blocked_grp = eng.process_event({"message_type": "group", "group_id": "group-other-99", "message": "hello"})
    assert blocked_grp["reply"] is False and blocked_grp["reason"] == "group_not_allowlisted"

    # Moderation blocks forbidden terms
    mod_hit = eng.process_event({"message_type": "group", "group_id": "group-demo-01", "message": "click spam-link now"})
    assert mod_hit["reply"] is False and mod_hit["reason"] == "blocked_term"

    # Mentioned during quiet hours still triggers must-reply in dry-run mode
    res = eng.process_event(
        {"message_type": "group", "group_id": "group-demo-01", "user_id": "user-owner-01", "message": "[CQ:at,qq=self] status?"},
        hour=3,
    )
    assert res["reply"] is True and res["mode"] == "must"
    assert res["dry_run"] is True and res["dispatched"] is False

    # Topic interject suppressed during quiet hours
    qh = eng.process_event(
        {"message_type": "group", "group_id": "group-demo-01", "user_id": "user-guest-02", "message": "talking about python"},
        hour=3,
    )
    assert qh["reply"] is False and qh["reason"] == "quiet_hours"


def test_rate_limit_burst_brake_and_model_routing_priority() -> None:
    eng = ProBotEngine()
    eng.policy.enabled = True
    eng.policy.dry_run = False
    eng.policy.burst_max = 2
    eng.policy.cooldown_sec = 0
    eng.policy.private_default_model = "priv-default"
    eng.policy.private_models["user-owner-01"] = "priv-owner"
    eng.policy.group_default_model = "grp-default"
    eng.policy.group_models["group-demo-01"] = "grp-vip"

    assert eng.resolve_model("private", "user-owner-01") == "priv-owner"
    assert eng.resolve_model("private", "user-guest-02") == "priv-default"
    assert eng.resolve_model("group", "group-demo-01") == "grp-vip"
    assert eng.resolve_model("group", "group-other-02") == "grp-default"

    r1 = eng.process_event({"message_type": "group", "group_id": "group-demo-01", "user_id": "user-guest-02", "message": "python tips"}, now_ts=100)
    r2 = eng.process_event({"message_type": "group", "group_id": "group-demo-01", "user_id": "user-guest-02", "message": "python design"}, now_ts=105)
    r3 = eng.process_event({"message_type": "group", "group_id": "group-demo-01", "user_id": "user-guest-02", "message": "python again"}, now_ts=110)
    assert r1["dispatched"] is True and r2["dispatched"] is True
    assert r3["reply"] is False and r3["reason"] == "burst_brake_active"


def test_proactive_scheduler_respects_quiet_hours_and_interval() -> None:
    eng = ProBotEngine()
    eng.upsert_schedule(
        ProactiveSlot(
            slot_id="slot-evening",
            label="Evening Summary",
            target_scope="private",
            target_id="user-owner-01",
            interval_minutes=60,
            prompt_hint="Summarize completed items.",
        )
    )
    quiet = eng.evaluate_schedules(hour=2, current_minute=100)
    assert quiet["due"] == []

    active = eng.evaluate_schedules(hour=19, current_minute=100)
    assert any(s["slot_id"] == "slot-evening" for s in active["due"])

    repeat = eng.evaluate_schedules(hour=19, current_minute=120)
    assert all(s["slot_id"] != "slot-evening" for s in repeat["due"])


def test_tool_spec_and_handle_tool_end_to_end() -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    assert {t["name"] for t in TOOL_SPEC} == {
        "probot_module_manage",
        "probot_persona_blend",
        "probot_event_process",
        "probot_policy_update",
        "probot_scheduler_manage",
        "probot_audit_console",
    }

    assert handle_tool("probot_module_manage", {"action": "list"})["ok"] is True
    assert handle_tool("probot_persona_blend", {"action": "blend", "weights": {"calm-mentor": 0.6, "strict-reviewer": 0.4}})["ok"] is True
    assert handle_tool("probot_policy_update", {"quiet_hours": [2, 7]})["ok"] is True
    ev_res = handle_tool("probot_event_process", {"event": {"message_type": "private", "user_id": "user-owner-01", "message": "hi"}})
    assert ev_res["ok"] is True and ev_res["reply"] is True
    assert handle_tool("probot_scheduler_manage", {"action": "evaluate", "hour": 10, "current_minute": 2000})["ok"] is True
    audit = handle_tool("probot_audit_console", {"audit_limit": 10})
    assert audit["ok"] is True and audit["audit_count"] >= 2
    assert handle_tool("unknown_tool")["ok"] is False


def test_cli_list_tools_and_stateful_invocation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 6

    state_file = tmp_path / "probot.json"
    assert main([
        "--state-file", str(state_file),
        "--tool", "probot_event_process",
        "--args", json.dumps({"event": {"message_type": "private", "user_id": "user-owner-01", "message": "check status"}}),
    ]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    reset_engine()
    assert main([
        "--state-file", str(state_file),
        "--tool", "probot_audit_console",
        "--args", "{}",
    ]) == 0
    snap = json.loads(capsys.readouterr().out)
    assert snap["ok"] is True and snap["outbound_queue_size"] == 1
    assert main(["--tool", "probot_audit_console", "--args", "{broken"]) == 2


def test_ui_index_minimalist_bw_and_zero_external_assets() -> None:
    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for token in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert token in html.upper() or token.lower() in html.lower()
    assert not re.search(r"<script[^>]+src=", html, re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=", html, re.IGNORECASE)
    assert not re.search(r"<iframe\b", html, re.IGNORECASE)
    assert not re.search(r"\be" + r"val\s*\(", html)
    assert ("document." + "write") not in html
    assert not re.search(r"https?://", html)
    assert "tab-modules" in html and "tab-persona" in html and "tab-audit" in html
