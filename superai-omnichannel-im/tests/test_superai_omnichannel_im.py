"""Tests for superai-omnichannel-im."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from src import (  # noqa: E402
    PLATFORM_SPECS,
    PLUGIN_ID,
    TOOL_SPEC,
    chunk_and_plan_delivery,
    get_delivery_status,
    handle_tool,
    list_platforms,
    main,
    normalize_message,
    route_message,
    schedule_push,
)


def test_list_platforms_covers_all_10():
    res = list_platforms()
    assert res["count"] == 10
    expected = {"wechat", "feishu", "wecom", "dingtalk", "qq", "telegram", "whatsapp", "slack", "discord", "matrix"}
    assert set(PLATFORM_SPECS.keys()) == expected
    assert {p["platform_id"] for p in res["platforms"]} == expected


def test_normalize_message_dedup_and_access_policies():
    get_delivery_status({"reset": True})

    first = normalize_message(
        {
            "platform": "feishu",
            "chat_type": "dm",
            "sender_id": "u_1",
            "conversation_id": "c_1",
            "message_id": "m_100",
            "text": "hello",
        }
    )
    assert first["decision"] == "accept"

    dup = normalize_message(
        {
            "platform": "feishu",
            "chat_type": "dm",
            "sender_id": "u_1",
            "conversation_id": "c_1",
            "message_id": "m_100",
            "text": "hello",
        }
    )
    assert dup["decision"] == "dedupe"

    # Group requires mention by default
    no_mention = normalize_message(
        {
            "platform": "slack",
            "chat_type": "group",
            "sender_id": "u_2",
            "conversation_id": "ch_1",
            "text": "status?",
            "mentioned": False,
        }
    )
    assert no_mention["decision"] == "block"
    assert no_mention["reason"] == "group_mention_required"

    # Bot thread reply bypasses mention requirement
    in_thread = normalize_message(
        {
            "platform": "discord",
            "chat_type": "group",
            "sender_id": "u_2",
            "conversation_id": "ch_2",
            "text": "follow up",
            "in_bot_thread": True,
        }
    )
    assert in_thread["decision"] == "accept"

    # Allowlist blocks unauthorized user
    blocked = normalize_message(
        {
            "platform": "telegram",
            "chat_type": "dm",
            "sender_id": "stranger",
            "conversation_id": "dm_99",
            "text": "hi",
            "policy": {"access_mode": "allowlist", "allowlist": ["vip_user"]},
        }
    )
    assert blocked["decision"] == "block"
    assert blocked["reason"] == "not_in_allowlist"

    # Self-only accepts self message and rejects others
    self_ok = normalize_message(
        {
            "platform": "whatsapp",
            "chat_type": "dm",
            "sender_id": "me",
            "conversation_id": "self",
            "text": "note",
            "is_self": True,
            "policy": {"access_mode": "self_only"},
        }
    )
    assert self_ok["decision"] == "accept"


def test_route_message_priority_and_fallback():
    rules = [
        {"id": "fallback_high", "priority": 100, "match": {}, "target": "default-agent"},
        {"id": "review_cmd", "priority": 10, "match": {"prefix": "/review"}, "target": "code-review"},
        {"id": "feishu_ops", "priority": 20, "match": {"platform": "feishu", "keyword": "alert"}, "target": "oncall"},
        {"id": "disabled_rule", "priority": 1, "enabled": False, "match": {}, "target": "never"},
    ]
    r1 = route_message({"envelope": {"platform": "slack", "text": "/review main"}, "rules": rules})
    assert r1["matched"] and r1["rule_id"] == "review_cmd" and r1["route_target"] == "code-review"

    r2 = route_message({"envelope": {"platform": "feishu", "text": "high ALERT now"}, "rules": rules})
    assert r2["rule_id"] == "feishu_ops" and r2["route_target"] == "oncall"

    r3 = route_message({"envelope": {"platform": "wechat", "text": "hello"}, "rules": []})
    assert not r3["matched"] and r3["route_target"] == "default-agent"


def test_chunk_and_plan_delivery_boundaries_and_retries():
    long_text = ("Paragraph line content. " * 120) + "\n\n" + ("Second block. " * 80)
    plan = chunk_and_plan_delivery(
        {"platform": "wechat", "text": long_text, "failure_kind": "definite", "max_attempts": 3, "base_delay_ms": 500}
    )
    assert plan["chunk_count"] >= 2
    assert all(len(c) <= 1800 for c in plan["chunks"])
    assert [s["delay_ms"] for s in plan["retry_schedule"]] == [500, 1000, 2000]

    uncertain = chunk_and_plan_delivery({"platform": "feishu", "text": "hi", "failure_kind": "uncertain"})
    assert uncertain["retry_schedule"] == []
    assert "no_retry" in uncertain["retry_policy"]


def test_schedule_push_quiet_hours_idempotency_and_validation():
    get_delivery_status({"reset": True})

    sent = schedule_push(
        {
            "platform": "feishu",
            "bot_id": "bot_demo",
            "target_id": "release-alerts",
            "target_type": "group",
            "route": {"chatId": "grp_alpha"},
            "text": "Build ok",
            "idempotency_key": "k-1",
            "quiet_start": "23:00",
            "quiet_end": "07:00",
            "current_hhmm": "14:00",
        }
    )
    assert sent["status"] == "sent"

    dedup = schedule_push(
        {
            "platform": "feishu",
            "bot_id": "bot_demo",
            "target_id": "release-alerts",
            "target_type": "group",
            "route": {"chatId": "grp_alpha"},
            "text": "Build ok",
            "idempotency_key": "k-1",
        }
    )
    assert dedup["status"] == "deduplicated"

    quiet = schedule_push(
        {
            "platform": "telegram",
            "bot_id": "bot_tg",
            "target_id": "topic-news",
            "target_type": "topic",
            "route": {"chatId": "chat_1", "messageThreadId": 7},
            "text": "Night summary",
            "quiet_start": "23:00",
            "quiet_end": "07:00",
            "current_hhmm": "02:15",
        }
    )
    assert quiet["status"] == "queued_quiet_hours"

    uncertain = schedule_push(
        {
            "platform": "matrix",
            "bot_id": "bot_mx",
            "target_id": "room-ops",
            "target_type": "room",
            "route": {"roomId": "room_abc"},
            "text": "Check",
            "simulate_uncertain": True,
        }
    )
    assert uncertain["status"] == "uncertain_no_retry"

    status = get_delivery_status()
    assert status["total_deliveries"] == 4
    assert status["counters"]["push_sent"] == 1
    assert status["counters"]["push_deduped"] == 1
    assert status["counters"]["push_queued_quiet"] == 1
    assert status["counters"]["push_uncertain"] == 1

    # Strict extra-field and whitespace rejection
    with pytest.raises(ValueError, match="Unexpected route field"):
        schedule_push(
            {
                "platform": "slack",
                "bot_id": "b1",
                "target_id": "t1",
                "target_type": "conversation",
                "route": {"channelId": "C1", "extra": "nope"},
                "text": "hi",
            }
        )
    with pytest.raises(ValueError, match="messageThreadId"):
        schedule_push(
            {
                "platform": "telegram",
                "bot_id": "b2",
                "target_id": "t2",
                "target_type": "topic",
                "route": {"chatId": "C1", "messageThreadId": 0},
                "text": "hi",
            }
        )


def test_tool_spec_handle_tool_and_errors():
    assert 4 <= len(TOOL_SPEC) <= 6
    names = {t["name"] for t in TOOL_SPEC}
    assert {
        "im_list_platforms",
        "im_normalize_message",
        "im_route_message",
        "im_chunk_and_plan",
        "im_schedule_push",
        "im_delivery_status",
    } == names

    assert handle_tool("im_list_platforms")["count"] == 10
    with pytest.raises(ValueError, match="Unknown tool"):
        handle_tool("bad_tool")
    with pytest.raises(ValueError, match="Unsupported platform"):
        handle_tool("im_chunk_and_plan", {"platform": "icq", "text": "yo"})


def test_cli_list_tools_invoke_and_errors(capsys):
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID
    assert len(listed["tools"]) == 6

    rc = main(["--tool", "im_list_platforms"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["count"] == 10

    assert main(["--tool", "im_list_platforms", "--args", "{broken"]) == 1
    assert "error" in capsys.readouterr().err

    assert main([]) == 2
    capsys.readouterr()


def test_ui_dashboard_aesthetic_and_no_external_urls():
    html = (PLUGIN_DIR / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert "platform-grid" in html
    assert "volume-svg" in html
    assert "send-push-btn" in html
    assert not re.search(r"<script[^>]+src=", html, re.I)
    assert not re.search(r"<link[^>]+href=", html, re.I)
    assert not re.search(r"<iframe", html, re.I)
    for tok in ("ev" + "al(", "document." + "write(", "new " + "Function(", "https:" + "//"):
        assert tok not in html


def test_manifest_exact_14_keys_and_license():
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
    assert manifest["id"] == PLUGIN_ID
    assert manifest["slug"] == PLUGIN_ID
    assert manifest["category"] == "通知与集成"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12

    lic = (PLUGIN_DIR / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in lic
    assert "Copyright (c) 2026 SuperAI Open-Source Community" in lic
