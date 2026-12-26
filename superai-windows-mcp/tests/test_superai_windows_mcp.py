"""Tests for superai-windows-mcp plugin."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_windows_mcp import (
    PLUGIN_ID,
    TOOL_SPEC,
    WindowsMcpBridgeEngine,
    decode_jsonrpc_message,
    encode_jsonrpc_request,
    handle_tool,
    main,
)


def test_safe_default_switch_and_lazy_revelation() -> None:
    engine = WindowsMcpBridgeEngine()
    doc = handle_tool("win_mcp_doctor", {}, engine=engine)
    assert doc["desktop_enabled"] is False
    assert doc["lazy_tools"] is True

    # Denied while master switch is OFF
    denied_off = handle_tool("win_mcp_dispatch", {"tool_name": "snapshot", "session_id": "s1"}, engine=engine)
    assert denied_off["ok"] is False
    assert denied_off["error"] == "desktop_disabled"
    assert handle_tool("win_mcp_catalog", {"action": "reveal", "session_id": "s1"}, engine=engine)["ok"] is False

    # Enable switch; still denied until revealed
    handle_tool("win_mcp_policy", {"desktop_enabled": True}, engine=engine)
    not_rev = handle_tool("win_mcp_dispatch", {"tool_name": "snapshot", "session_id": "s1"}, engine=engine)
    assert not_rev["ok"] is False
    assert not_rev["error"] == "tool_not_revealed"

    rev = handle_tool("win_mcp_catalog", {"action": "reveal", "session_id": "s1", "query": "snapshot"}, engine=engine)
    assert rev["ok"] is True
    assert "snapshot" in rev["revealed_now"]

    ok = handle_tool("win_mcp_dispatch", {"tool_name": "snapshot", "session_id": "s1"}, engine=engine)
    assert ok["ok"] is True
    assert ok["simulated"] is True
    assert ok["adapter"] == "ui-tree-adapter"


def test_exclusions_pinned_tool_and_risk_gate() -> None:
    engine = WindowsMcpBridgeEngine()
    handle_tool("win_mcp_policy", {"desktop_enabled": True, "lazy_tools": False}, engine=engine)

    # control_status cannot be excluded
    pin_err = handle_tool("win_mcp_catalog", {"action": "exclude", "tool_name": "control_status"}, engine=engine)
    assert pin_err["ok"] is False

    # app_launch excluded by default
    excl = handle_tool("win_mcp_dispatch", {"tool_name": "app_launch"}, engine=engine)
    assert excl["ok"] is False
    assert excl["error"] == "tool_excluded"

    # Include app_launch -> still blocked by medium ceiling
    handle_tool("win_mcp_catalog", {"action": "include", "tool_name": "app_launch"}, engine=engine)
    risk_blk = handle_tool("win_mcp_dispatch", {"tool_name": "app_launch"}, engine=engine)
    assert risk_blk["ok"] is False
    assert risk_blk["error"] == "risk_tier_exceeded"

    # Raise ceiling -> still needs confirmed=True
    handle_tool("win_mcp_policy", {"max_risk_tier": "high"}, engine=engine)
    confirm_blk = handle_tool("win_mcp_dispatch", {"tool_name": "app_launch"}, engine=engine)
    assert confirm_blk["ok"] is False
    assert confirm_blk["error"] == "confirmation_required"

    allowed = handle_tool("win_mcp_dispatch", {"tool_name": "app_launch", "confirmed": True}, engine=engine)
    assert allowed["ok"] is True


def test_rate_limiter_sliding_window() -> None:
    now_t = [100.0]
    engine = WindowsMcpBridgeEngine(clock=lambda: now_t[0])
    handle_tool("win_mcp_policy", {"desktop_enabled": True, "lazy_tools": False, "max_calls_per_minute": 2}, engine=engine)

    assert handle_tool("win_mcp_dispatch", {"tool_name": "snapshot"}, engine=engine)["ok"] is True
    now_t[0] += 5.0
    assert handle_tool("win_mcp_dispatch", {"tool_name": "screenshot"}, engine=engine)["ok"] is True

    limited = handle_tool("win_mcp_dispatch", {"tool_name": "display_inventory"}, engine=engine)
    assert limited["ok"] is False
    assert limited["error"] == "rate_limited"

    # Advance beyond 60s window
    now_t[0] += 61.0
    assert handle_tool("win_mcp_dispatch", {"tool_name": "display_inventory"}, engine=engine)["ok"] is True


def test_jsonrpc_codec_roundtrip_and_errors() -> None:
    enc = encode_jsonrpc_request("tools/call", {"name": "snapshot"}, req_id=7)
    assert enc["ok"] is True
    dec = decode_jsonrpc_message(enc["wire"])
    assert dec["ok"] is True
    assert dec["kind"] == "request"
    assert dec["message"]["id"] == 7

    assert encode_jsonrpc_request("unknown/method")["ok"] is False
    assert decode_jsonrpc_message("")["error"]["code"] == -32700
    assert decode_jsonrpc_message("{bad")["error"]["code"] == -32700
    assert decode_jsonrpc_message('{"jsonrpc":"1.0","method":"ping"}')["error"]["code"] == -32600
    assert decode_jsonrpc_message('{"jsonrpc":"2.0","method":"bad"}')["error"]["code"] == -32601
    assert decode_jsonrpc_message('{"jsonrpc":"2.0","id":1,"result":{}}')["kind"] == "response"


def test_retry_plan_transient_vs_fatal() -> None:
    engine = WindowsMcpBridgeEngine()
    tr = handle_tool("win_mcp_retry_plan", {"error_code": "bridge_timeout", "max_retries": 3, "backoff_ms": 200}, engine=engine)
    assert tr["ok"] is True
    assert tr["retryable"] is True
    assert [s["delay_ms"] for s in tr["schedule"]] == [200, 400, 800]
    assert tr["total_wait_ms"] == 1400

    fatal = handle_tool("win_mcp_retry_plan", {"error_code": "permission_denied"}, engine=engine)
    assert fatal["retryable"] is False
    assert fatal["schedule"] == []


def test_sensitive_args_redaction_and_policy_clamping() -> None:
    engine = WindowsMcpBridgeEngine()
    pol = handle_tool(
        "win_mcp_policy",
        {"desktop_enabled": True, "lazy_tools": False, "screenshot_scale": 5.0, "max_tree_elements": 99999, "max_calls_per_minute": 999},
        engine=engine,
    )
    assert pol["policy"]["screenshot_scale"] == 1.0
    assert pol["policy"]["max_tree_elements"] == 2000
    assert pol["policy"]["max_calls_per_minute"] == 300

    secret_phrase = "PrivateNoteSampleToken999"
    res = handle_tool(
        "win_mcp_dispatch",
        {"tool_name": "type_text", "arguments": {"text": secret_phrase}},
        engine=engine,
    )
    assert res["ok"] is True
    assert res["args_redacted"] is True
    assert secret_phrase not in json.dumps(engine.audit_log)


def test_snapshot_persistence_and_edge_cases(tmp_path: Path) -> None:
    store = tmp_path / "win_mcp_state.json"
    e1 = WindowsMcpBridgeEngine(storage_path=store)
    e1.policy_ops({"desktop_enabled": True})
    e1.catalog_ops({"action": "reveal", "session_id": "s-p", "names": ["snapshot"]})

    e2 = WindowsMcpBridgeEngine(storage_path=store)
    assert e2.policy["desktop_enabled"] is True
    assert "snapshot" in e2.revealed_by_session["s-p"]
    assert handle_tool("unknown_tool", {}, engine=e2)["ok"] is False
    assert e2.dispatch({"tool_name": "no_such_tool"})["error"] == "unknown_tool"


def test_tool_spec_cli_and_manifest_schema(tmp_path: Path, capsys) -> None:
    assert PLUGIN_ID == "superai-windows-mcp"
    assert 4 <= len(TOOL_SPEC) <= 6

    assert main(["--list-tools"]) == 0
    assert json.loads(capsys.readouterr().out)["plugin_id"] == PLUGIN_ID

    store = tmp_path / "cli_wmcp.json"
    assert main(["--store", str(store), "--tool", "win_mcp_doctor", "--args", "{}"]) == 0
    assert json.loads(capsys.readouterr().out)["desktop_enabled"] is False

    assert main(["--tool", "win_mcp_doctor", "--args", "{invalid"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False

    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected_keys = {
        "id", "slug", "name_en", "name_zh", "version", "category", "execution_mode",
        "compat", "license", "intent_tags", "summary_en", "summary_zh", "homepage", "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected_keys
    assert manifest["category"] == "WSL 与 Windows 互操作"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["zero_trust_verified"] is True
