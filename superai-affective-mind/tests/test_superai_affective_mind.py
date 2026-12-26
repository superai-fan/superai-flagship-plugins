"""Comprehensive pytest suite for superai-affective-mind."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src import superai_affective_mind as mod  # noqa: E402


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
    assert data["id"] == "superai-affective-mind"
    assert data["slug"] == "superai-affective-mind"
    assert data["category"] == "AGI 架构探索"
    assert data["execution_mode"] == "hybrid"
    assert data["license"] == "MIT"
    assert data["zero_trust_verified"] is True
    assert "superai" in data["compat"]
    assert 6 <= len(data["intent_tags"]) <= 12


def test_33_mood_three_layer_catalog() -> None:
    full = mod.get_mood_catalog()
    assert full["ok"] is True
    assert full["count"] == 33
    assert full["layers"] == {"base": 11, "compound": 18, "contemporary": 4}
    base = mod.get_mood_catalog(layer="base")
    comp = mod.get_mood_catalog(layer="compound")
    cont = mod.get_mood_catalog(layer="contemporary")
    assert base["count"] == 11 and comp["count"] == 18 and cont["count"] == 4
    assert mod.get_mood_catalog(layer="invalid")["ok"] is False


def test_calm_zero_baseline_and_decay_reset() -> None:
    baseline = mod.update_mood_state()
    assert baseline["dominant"] == "calm"
    assert baseline["active_moods"] == {}

    decayed = mod.update_mood_state(values={"curious": 2.4}, elapsed_hours=8.0, reset_below=1.5)
    assert decayed["values"]["curious"] == 0.0
    assert decayed["dominant"] == "calm"

    reset_res = mod.update_mood_state(values={"happy": 25.0, "tired": 18.0}, previous_dominant="happy", reset=True)
    assert reset_res["dominant"] == "calm"
    assert all(v == 0.0 for v in reset_res["values"].values())


def test_hysteresis_switching_and_blended_mood_view() -> None:
    # Challenger below margin=5.0 must NOT flip dominant mood
    hold = mod.update_mood_state(
        values={"happy": 10.0, "curious": 13.0},
        previous_dominant="happy",
        margin=5.0,
    )
    assert hold["dominant"] == "happy"
    assert hold["switched"] is False
    assert len(hold["blended"]) == 2
    assert {b["id"] for b in hold["blended"]} == {"happy", "curious"}

    # Challenger beating active by >= margin=5.0 switches cleanly
    flip = mod.update_mood_state(
        values={"happy": 10.0, "curious": 16.0},
        previous_dominant="happy",
        margin=5.0,
    )
    assert flip["dominant"] == "curious"
    assert flip["switched"] is True


def test_attitude_signals_and_idle_loneliness() -> None:
    sig = mod.update_mood_state(message="Thank you, that was brilliant!", margin=4.0)
    assert sig["signals_applied"]["happy"] > 0
    assert sig["dominant"] == "happy"

    idle_res = mod.update_mood_state(idle_minutes=180.0, margin=5.0)
    assert idle_res["signals_applied"]["lonely"] >= 5.0
    assert idle_res["dominant"] == "lonely"


def test_encrypted_journal_vault_roundtrip_and_tamper_rejection() -> None:
    phrase = "unit-vault-" + "phrase-99"
    entry = {"date": "2026-10-18", "mood": "calm", "text": "Quiet engineering afternoon."}
    sealed = mod.seal_journal_vault(entry, passphrase=phrase, rounds=10_000)
    assert sealed["ok"] is True
    assert sealed["format"] == "SAMV1"

    opened = mod.open_journal_vault(sealed["vault_blob"], passphrase=phrase)
    assert opened["ok"] is True
    assert opened["entry"] == entry

    wrong = mod.open_journal_vault(sealed["vault_blob"], passphrase="wrong-phrase-here")
    assert wrong["ok"] is False

    raw = bytearray(base64.b64decode(sealed["vault_blob"]))
    raw[-1] ^= 0xFF
    tampered = mod.open_journal_vault(base64.b64encode(bytes(raw)).decode("ascii"), passphrase=phrase)
    assert tampered["ok"] is False

    short_pw = mod.seal_journal_vault(entry, passphrase="abc")
    assert short_pw["ok"] is False


def test_taste_vault_add_confirm_and_precedence() -> None:
    added = mod.manage_taste_vault(
        action="add",
        new_principle={
            "id": "owner-1",
            "text": "Prefer concise tabular summaries over wall-of-text paragraphs.",
            "why": "Scannable under time pressure.",
            "unless": "Narrative post-mortems.",
            "dimension": "density",
            "origin": "owner",
            "status": "draft",
        },
    )
    assert added["ok"] is True
    assert added["count"] == 5

    confirmed = mod.manage_taste_vault(action="confirm", principles=added["principles"], principle_id="owner-1")
    assert confirmed["ok"] is True
    assert confirmed["confirmed"]["status"] == "confirmed"

    summary = mod.manage_taste_vault(action="summary", principles=confirmed["principles"])
    assert summary["principles"][0]["id"] == "owner-1"
    assert "Unless: Narrative post-mortems." in summary["prompt_digest"]


def test_proactive_safety_valves_and_decoupled_restart() -> None:
    # Master disabled blocks check-in, yet restart notice stays decoupled & allowed
    disabled = mod.evaluate_proactive(
        enabled=False,
        hour=15,
        idle_minutes=45,
        since_last_minutes=60,
        pending_restart=True,
        report_restart=True,
    )
    assert disabled["allow_checkin"] is False
    assert "master_enabled" in disabled["blockers"]
    assert disabled["allow_restart_notice"] is True

    allowed = mod.evaluate_proactive(
        enabled=True,
        hour=15,
        idle_minutes=45,
        since_last_minutes=60,
        sent_today=1,
        max_per_day=6,
        allowed_slots=["afternoon"],
    )
    assert allowed["allow_checkin"] is True
    assert allowed["blockers"] == []

    quiet = mod.evaluate_proactive(enabled=True, hour=3, idle_minutes=90, since_last_minutes=120)
    assert quiet["allow_checkin"] is False
    assert "outside_quiet_hours" in quiet["blockers"]


def test_tool_spec_handle_tool_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert mod.PLUGIN_ID == "superai-affective-mind"
    assert len(mod.TOOL_SPEC) == 6
    assert mod.handle_tool("unknown")["ok"] is False

    assert mod.main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin"] == "superai-affective-mind"

    assert mod.main(["--tool", "mind_mood_catalog", "--args", '{"layer":"contemporary"}']) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 4

    assert mod.main(["--tool", "mind_mood_state", "--args", "[]"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_ui_html_safety_and_bw_palette() -> None:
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
    ):
        assert bad not in lower, f"Forbidden UI string: {bad}"
    for token in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert token in html
    assert "mood-grid" in html
    assert "vault-out" in html
    assert "valve-grid" in html
