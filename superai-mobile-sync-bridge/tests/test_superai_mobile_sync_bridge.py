"""Comprehensive pytest suite for superai-mobile-sync-bridge."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_mobile_sync_bridge import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    MobileSyncBridge,
    decode_ws_envelope,
    encode_sse_event,
    encode_ws_envelope,
    handle_tool,
    main,
    parse_sse_event,
    reset_bridge,
)


@pytest.fixture(autouse=True)
def _reset() -> None:
    reset_bridge()


def test_manifest_exact_14_keys_and_identity() -> None:
    data = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
        "id", "slug", "name_en", "name_zh", "version", "category",
        "execution_mode", "compat", "license", "intent_tags",
        "summary_en", "summary_zh", "homepage", "zero_trust_verified",
    }
    assert set(data.keys()) == expected
    assert data["id"] == PLUGIN_ID == "superai-mobile-sync-bridge"
    assert data["slug"] == "superai-mobile-sync-bridge"
    assert data["category"] == "远程与移动端"
    assert data["execution_mode"] == "local_bridge"
    assert data["compat"] == ["superai", "mcp", "dsh"]
    assert data["license"] == "MIT"
    assert 6 <= len(data["intent_tags"]) <= 12
    assert len(set(data["intent_tags"])) == len(data["intent_tags"])
    assert data["homepage"] == "https://superai.fan/plugins/superai-mobile-sync-bridge"
    assert data["zero_trust_verified"] is True


def test_sse_and_ws_frame_codecs() -> None:
    raw_sse = encode_sse_event(42, "sync_update", {"channel": "session", "turn": 3})
    parsed = parse_sse_event(raw_sse)
    assert parsed["id"] == 42
    assert parsed["event"] == "sync_update"
    assert parsed["data"] == {"channel": "session", "turn": 3}

    with pytest.raises(ValueError):
        encode_sse_event(1, "bad\nevent", {})

    raw_ws = encode_ws_envelope(7, "status", {"ready": True})
    decoded = decode_ws_envelope(raw_ws)
    assert decoded["seq"] == 7 and decoded["channel"] == "status" and decoded["payload"]["ready"] is True


def test_pairing_token_rotation_and_grace_window() -> None:
    bridge = MobileSyncBridge()
    tok1 = bridge.issue_pairing_token_for_test()

    assert bridge.verify_pairing_token(tok1, now_ts=100)["matched"] == "current"
    assert bridge.verify_pairing_token("wrong-token", now_ts=100)["valid"] is False

    meta = bridge.rotate_token(now_ts=100, grace_window_sec=30)
    assert meta["generation"] == 2 and meta["grace_active"] is True
    assert "preview" in meta and tok1 not in meta["preview"]

    # Grace token works within window, expires after window
    assert bridge.verify_pairing_token(tok1, now_ts=120)["matched"] == "grace"
    assert bridge.verify_pairing_token(tok1, now_ts=135)["valid"] is False

    tok2 = bridge.issue_pairing_token_for_test()
    assert bridge.verify_pairing_token(tok2, now_ts=135)["matched"] == "current"


def test_proxy_route_policy_origin_allowlist_and_rate_limit() -> None:
    bridge = MobileSyncBridge(rate_limit_max=2, rate_limit_window_sec=60.0)
    tok = bridge.issue_pairing_token_for_test()

    with pytest.raises(ValueError, match="bare"):
        bridge.set_allowed_origins(["*"])

    # Valid entry route performs pairing-to-session token exchange and strips hop-by-hop headers
    ok = bridge.evaluate_proxy_request(
        raw_path=f"/connect?token={tok}",
        origin_host="phone.mesh.example",
        headers={"connection": "keep-alive", "sec-fetch-site": "cross-site", "x-client": "mobile"},
        now_ts=1000,
    )
    assert ok["allowed"] is True
    assert ok["token_exchanged"] is True
    assert tok not in ok["rewritten_path"]
    assert "connection" not in ok["upstream_headers"]
    assert ok["upstream_headers"]["sec-fetch-site"] == "same-origin"

    # Disallowed origin and path traversal blocked
    bad_orig = bridge.evaluate_proxy_request("/api/state", "evil.example.org", now_ts=1001)
    assert bad_orig["allowed"] is False and bad_orig["reason"] == "origin_denied"
    bad_path = bridge.evaluate_proxy_request("/api/../secret", "phone.mesh.example", now_ts=1002)
    assert bad_path["allowed"] is False and bad_path["reason"] == "path_traversal_blocked"

    # Second allowed request passes, third hits rate limit
    r2 = bridge.evaluate_proxy_request("/api/state", "phone.mesh.example", now_ts=1003)
    assert r2["allowed"] is True
    r3 = bridge.evaluate_proxy_request("/api/state", "phone.mesh.example", now_ts=1004)
    assert r3["allowed"] is False and r3["reason"] == "rate_limited"


def test_replay_buffer_cursor_recovery_and_expiry() -> None:
    bridge = MobileSyncBridge(replay_capacity=4)
    tok = bridge.issue_pairing_token_for_test()
    bridge.pair_device("dev-1", "Phone", "phone.mesh.example", tok, now_ts=10)

    for i in range(6):
        bridge.publish_event("session", "update", {"step": i}, now_ts=15)

    # Ring buffer kept IDs 3, 4, 5, 6 -> cursor 0 is expired
    expired = bridge.resume_from_cursor(0, device_id="dev-1")
    assert expired["cursor_expired"] is True
    assert expired["reset_required"] is True
    assert [e["event_id"] for e in expired["events"]] == [3, 4, 5, 6]

    fresh = bridge.resume_from_cursor(4)
    assert fresh["cursor_expired"] is False
    assert [e["event_id"] for e in fresh["events"]] == [5, 6]


def test_heartbeat_liveness_transitions() -> None:
    bridge = MobileSyncBridge()
    tok = bridge.issue_pairing_token_for_test()
    bridge.pair_device("dev-a", "Tablet", "tablet.mesh.example", tok, transport="lan", now_ts=100)

    assert bridge.status_summary(now_ts=105)["devices"][0]["status"] == "online"
    assert bridge.status_summary(now_ts=125)["devices"][0]["status"] == "stale"
    assert bridge.status_summary(now_ts=160)["devices"][0]["status"] == "offline"

    hb = bridge.record_heartbeat("dev-a", now_ts=165, cursor=3)
    assert hb["status"] == "online" and hb["heartbeat_count"] == 2 and hb["last_cursor"] == 3


def test_tool_spec_and_handle_tool_end_to_end() -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    assert {t["name"] for t in TOOL_SPEC} == {
        "bridge_pair_device",
        "bridge_route_check",
        "bridge_publish_event",
        "bridge_resume_sync",
        "bridge_heartbeat",
        "bridge_status",
    }

    rot = handle_tool("bridge_pair_device", {"action": "rotate", "grace_window_sec": 10})
    assert rot["ok"] is True and rot["token"]["generation"] == 2

    pub = handle_tool("bridge_publish_event", {"channel": "session", "payload": {"msg": "ok"}})
    assert pub["ok"] is True and "id: 1" in pub["sse_frame"]

    rep = handle_tool("bridge_resume_sync", {"last_cursor": 0})
    assert rep["ok"] is True and rep["replayed_count"] == 1

    st = handle_tool("bridge_status", {})
    assert st["ok"] is True and st["latest_cursor"] == 1

    assert handle_tool("unknown_tool")["ok"] is False
    assert handle_tool("bridge_pair_device", {"device_id": "x", "origin_host": "bad.org", "token": "bad"})["ok"] is False


def test_cli_list_tools_and_stateful_invocation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 6

    state_file = tmp_path / "bridge.json"
    assert main([
        "--state-file", str(state_file),
        "--tool", "bridge_publish_event",
        "--args", json.dumps({"channel": "session", "payload": {"seq": 1}}),
    ]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    reset_bridge()
    assert main([
        "--state-file", str(state_file),
        "--tool", "bridge_status",
        "--args", "{}",
    ]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["ok"] is True and st["latest_cursor"] == 1
    assert main(["--tool", "bridge_status", "--args", "{bad"]) == 2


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
    assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", html)
    assert "deviceList" in html and "streamInspector" in html
