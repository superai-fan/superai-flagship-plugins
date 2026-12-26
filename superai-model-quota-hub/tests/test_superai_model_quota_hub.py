"""Tests for SuperAI Model Quota Hub."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_model_quota_hub import (  # noqa: E402
    MODEL_CATALOG,
    PLUGIN_ID,
    TOOL_SPEC,
    QuotaHubStore,
    autofill_capabilities,
    format_composer_pill,
    handle_tool,
    main,
    redact_diagnostic,
)


def test_capability_autofill_and_free_badge() -> None:
    free = autofill_capabilities({"id": "pulse-lite-text", "modality": "text", "cost_multiplier": 0.0})
    assert free["vision"] is True
    assert free["thinking_level"] == "low"
    assert free["is_free"] is True
    assert free["price_badge"] == "free"
    assert free["modalities"] == ["text", "image"]

    pro = autofill_capabilities({"id": "custom-pro-model", "modality": "text", "cost_multiplier": 1.5})
    assert pro["thinking_level"] == "high"
    assert pro["is_free"] is False
    assert pro["price_badge"] == "x1.50"

    vid = autofill_capabilities({"id": "motion-clip", "modality": "video", "cost_multiplier": 2.0})
    assert vid["vision"] is False
    assert vid["thinking_level"] == "none"


def test_default_off_toggles_block_usage(tmp_path: Path) -> None:
    store = QuotaHubStore(tmp_path / "quota.json")
    assert store.toggles == {"text_enabled": False, "image_enabled": False, "video_enabled": False}

    blocked = store.record_usage(modality="text", tokens=100, now=1000.0)
    assert blocked["ok"] is False
    assert blocked["code"] == "MODALITY_DISABLED"

    store.configure(text_enabled=True, image_enabled=True, video_enabled=False)
    ok_text = store.record_usage(modality="text", tokens=250, now=1000.0)
    assert ok_text["ok"] is True
    assert ok_text["cumulative"]["total_requests"] == 1
    assert ok_text["cumulative"]["total_tokens"] == 250

    still_blocked = store.record_usage(modality="video", now=1001.0)
    assert still_blocked["ok"] is False
    assert still_blocked["code"] == "MODALITY_DISABLED"


def test_four_sliding_windows_and_pruning(tmp_path: Path) -> None:
    store = QuotaHubStore(tmp_path / "quota.json")
    store.configure(
        text_enabled=True,
        image_enabled=True,
        video_enabled=True,
        limits={"requests_5h": 2, "requests_weekly": 10, "images_daily": 1, "videos_daily": 1},
    )
    t0 = 100_000.0
    assert store.record_usage(modality="image", now=t0)["ok"] is True
    img_block = store.record_usage(modality="image", now=t0 + 10)
    assert img_block["ok"] is False
    assert img_block["code"] == "QUOTA_IMAGES_EXHAUSTED"

    assert store.record_usage(modality="text", now=t0 + 20)["ok"] is True
    h5_block = store.record_usage(modality="text", now=t0 + 30)
    assert h5_block["ok"] is False
    assert h5_block["code"] == "QUOTA_5H_EXHAUSTED"

    # Advance past 5-hour window for both events (t0 and t0+20): 5h resets while weekly/daily retain counts
    later = t0 + (5 * 3600) + 25
    win = store.compute_windows(now=later)
    assert win["requests_5h"]["used"] == 0
    assert win["requests_weekly"]["used"] == 2
    assert win["images_daily"]["used"] == 1

    pill = format_composer_pill(win)
    assert "5h: 0/2" in pill
    assert "Wk: 2/10" in pill
    assert "Img: 1/1" in pill


def test_exponential_backoff_and_auth_park(tmp_path: Path) -> None:
    store = QuotaHubStore(tmp_path / "quota.json")
    store.configure(text_enabled=True)
    t0 = 50_000.0

    r1 = store.record_rate_limit(code="RATE_LIMITED", message="slow down", base_delay_seconds=10, now=t0)
    assert r1["backoff_delay_seconds"] == 10
    assert r1["backoff"]["state"] == "backoff"

    during = store.record_usage(modality="text", now=t0 + 5)
    assert during["ok"] is False
    assert during["code"] == "RATE_LIMITED_BACKOFF"

    r2 = store.record_rate_limit(code="RATE_LIMITED", base_delay_seconds=10, now=t0 + 12)
    assert r2["backoff_delay_seconds"] == 20

    # After backoff window expires, a successful call clears backoff
    recovered = store.record_usage(modality="text", now=t0 + 40)
    assert recovered["ok"] is True
    assert recovered["backoff"]["state"] == "idle"

    parked = store.record_rate_limit(
        code="LOGIN_REJECTED",
        message="Authorization: Bearer demo-value password=hidden",
        now=t0 + 50,
    )
    assert parked["backoff"]["state"] == "parked"
    assert parked["backoff"]["needs_user_action"] is True
    assert "demo-value" not in parked["backoff"]["last_message"]
    assert "hidden" not in parked["backoff"]["last_message"]

    blocked = store.record_usage(modality="text", now=t0 + 9999)
    assert blocked["ok"] is False
    assert blocked["code"] == "USER_ACTION_REQUIRED"


def test_redact_diagnostic() -> None:
    raw = "Authorization: Bearer sample-token-xyz failed; password=secretvalue"
    clean = redact_diagnostic(raw)
    assert "sample-token-xyz" not in clean
    assert "secretvalue" not in clean
    assert "[REDACTED]" in clean


def test_persistence_across_store_reload(tmp_path: Path) -> None:
    state_file = tmp_path / "persist.json"
    s1 = QuotaHubStore(state_file)
    s1.configure(text_enabled=True)
    s1.record_usage(modality="text", tokens=400, now=20_000.0)

    s2 = QuotaHubStore(state_file)
    assert s2.toggles["text_enabled"] is True
    assert s2.cumulative["total_tokens"] == 400


def test_tool_spec_dispatch_and_cli(tmp_path: Path, capsys) -> None:
    assert PLUGIN_ID == "superai-model-quota-hub"
    assert len(TOOL_SPEC) == 5
    assert len(MODEL_CATALOG) == 6

    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin"] == "superai-model-quota-hub"
    assert len(listed["tools"]) == 5

    models = handle_tool("quota_list_models", {"modality": "text"})
    assert models["ok"] is True
    assert models["count"] == 3

    state_file = tmp_path / "cli_quota.json"
    rc = main(
        [
            "--tool",
            "quota_configure_toggles",
            "--args",
            json.dumps({"state_path": str(state_file), "text_enabled": True}),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["toggles"]["text_enabled"] is True

    rl = handle_tool("quota_handle_rate_limit", {"action": "reset", "state_path": str(state_file)})
    assert rl["ok"] is True
    assert rl["backoff"]["state"] == "idle"

    assert main(["--tool", "quota_status", "--args", "{broken"]) == 2
    assert handle_tool("unknown_tool", {})["ok"] is False


def test_manifest_schema_contract() -> None:
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected_keys = {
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
    assert set(manifest.keys()) == expected_keys
    assert manifest["id"] == "superai-model-quota-hub"
    assert manifest["slug"] == "superai-model-quota-hub"
    assert manifest["category"] == "模型与账号接入"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-model-quota-hub"
    assert 6 <= len(manifest["intent_tags"]) <= 12


def test_ui_html_static_integrity() -> None:
    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert "composerPill" in html
    assert "toggleText" in html
    assert "windowsGrid" in html
    assert "catalogBody" in html
    assert "document.write" not in html
    assert not re.search(r"\be" + r"val\s*\(", html)
    assert "innerHTML" not in html
    assert not re.search(r"https?://", html)
