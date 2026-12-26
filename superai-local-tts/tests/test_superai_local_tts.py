"""Tests for SuperAI Local TTS."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_local_tts import (  # noqa: E402
    ENGINE_PROFILES,
    PLUGIN_ID,
    TOOL_SPEC,
    SynthesisQueue,
    build_launcher_spec,
    build_tts_payload,
    decode_jsonl_frame,
    encode_jsonl_frame,
    handle_tool,
    main,
    split_sentences,
)


def test_split_sentences_preserves_short_and_wraps_long() -> None:
    text = "你好。第二句！Third sentence?\n" + "这是一个非常长的句子，" * 8
    res = split_sentences(text, soft_limit=55, hard_limit=70)
    assert res["ok"] is True
    assert res["count"] >= 5
    assert res["sentences"][0]["text"] == "你好。"
    assert res["sentences"][1]["text"] == "第二句！"
    assert res["sentences"][2]["text"] == "Third sentence?"
    assert all(item["length"] <= 70 for item in res["sentences"])


def test_split_sentences_cleans_markdown() -> None:
    md = "# Title\n- **Bold** item with `code`.\n```python\nx = 1\n```\nDone."
    res = split_sentences(md, clean_markdown=True)
    joined = " ".join(s["text"] for s in res["sentences"])
    assert "**" not in joined
    assert "x = 1" not in joined
    assert "Bold item with code." in joined


def test_build_tts_payload_per_engine_and_speed_clamping() -> None:
    idx_res = build_tts_payload(
        engine="indextts",
        text="Hello world.",
        language="en",
        speed=0.1,  # clamped to 0.50
        ref_audio="/voices/demo.wav",
    )
    assert idx_res["ok"] is True
    assert idx_res["speed_field"] == "duration_factor"
    assert idx_res["speed_value"] == 0.50
    assert idx_res["payload"]["duration_factor"] == 0.50

    gsv_res = build_tts_payload(
        engine="gptsovits",
        text="测试语音。",
        language="zh",
        speed=2.5,  # clamped to 1.65
        ref_audio="/voices/ref.wav",
    )
    assert gsv_res["ok"] is True
    assert gsv_res["speed_field"] == "speed_factor"
    assert gsv_res["speed_value"] == 1.65
    assert len(gsv_res["warnings"]) == 1  # missing prompt_text warning

    bad = build_tts_payload(engine="unknown_eng", text="hi")
    assert bad["ok"] is False


def test_jsonl_frame_encode_decode_and_limit() -> None:
    payload = {"id": "req-9", "op": "synthesize", "text": "Frame test."}
    enc = encode_jsonl_frame(payload)
    assert enc["ok"] is True
    assert enc["frame"].endswith("\n")

    dec = decode_jsonl_frame(enc["frame"])
    assert dec["ok"] is True
    assert dec["data"] == payload

    huge = encode_jsonl_frame({"text": "x" * 70_000})
    assert huge["ok"] is False
    assert decode_jsonl_frame("{broken")["ok"] is False


def test_build_launcher_spec_security_guards() -> None:
    ok_spec = build_launcher_spec(
        engine="gptsovits",
        project_dir="/models/gptsovits",
        ref_audio="/voices/a.wav",
        ref_text="reference line",
        port=9880,
    )
    assert ok_spec["ok"] is True
    assert ok_spec["dry_run_only"] is True
    assert "-a" in ok_spec["argv"] and "localhost" in ok_spec["argv"]

    # Reject path traversal and shell metacharacters
    assert build_launcher_spec(engine="indextts", project_dir="../escape")["ok"] is False
    assert build_launcher_spec(engine="indextts", project_dir="/ok;rm")["ok"] is False

    # Reject remote host unless .local with allow_lan
    assert build_launcher_spec(
        engine="universal_http",
        project_dir="/models/u",
        endpoint="http://remote-host.example/api",
        allow_lan=False,
    )["ok"] is False
    assert build_launcher_spec(
        engine="universal_http",
        project_dir="/models/u",
        endpoint="http://studio-box.local:8880/v1/audio/speech",
        allow_lan=True,
    )["ok"] is True


def test_synthesis_queue_dedup_pause_and_auto_cancel(tmp_path: Path) -> None:
    state_file = tmp_path / "tts_queue.json"
    q = SynthesisQueue(state_file)
    first = q.enqueue(session_id="s1", message_id="m1", seq=0, engine="indextts", text="Auto 1", mode="auto")
    dup = q.enqueue(session_id="s1", message_id="m1", seq=0, engine="indextts", text="Auto 1", mode="auto")
    manual = q.enqueue(session_id="s1", message_id="m2", seq=0, engine="indextts", text="Manual", mode="manual")
    assert first["deduplicated"] is False
    assert dup["deduplicated"] is True
    assert manual["total"] == 2

    q.set_paused(True)
    assert q.advance()["paused"] is True
    q.set_paused(False)
    adv = q.advance()
    assert adv["advanced"]["text"] == "Auto 1"

    # Cancel auto-only must keep manual item queued
    q.cancel(auto_only=True)
    snap = SynthesisQueue(state_file).snapshot()
    statuses = {it["text"]: it["status"] for it in snap["items"]}
    assert statuses["Auto 1"] == "cancelled"
    assert statuses["Manual"] == "queued"


def test_tool_spec_dispatch_and_cli(tmp_path: Path, capsys) -> None:
    assert PLUGIN_ID == "superai-local-tts"
    assert len(TOOL_SPEC) == 5
    assert len(ENGINE_PROFILES) == 4

    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin"] == "superai-local-tts"
    assert len(listed["tools"]) == 5

    profiles = handle_tool("tts_list_profiles", {})
    assert profiles["ok"] is True
    assert len(profiles["profiles"]) == 4

    state_file = tmp_path / "q.json"
    rc = main(
        [
            "--tool",
            "tts_queue_manage",
            "--args",
            json.dumps({"action": "enqueue", "state_path": str(state_file), "text": "Hello queue"}),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["total"] == 1

    assert main(["--tool", "tts_list_profiles", "--args", "{bad"]) == 2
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
    assert manifest["id"] == "superai-local-tts"
    assert manifest["slug"] == "superai-local-tts"
    assert manifest["category"] == "语音与音频"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-local-tts"
    assert 6 <= len(manifest["intent_tags"]) <= 12


def test_ui_html_static_integrity() -> None:
    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert "engineSelect" in html
    assert "inspectorOut" in html
    assert "queueList" in html
    assert "document.write" not in html
    assert not re.search(r"\be" + r"val\s*\(", html)
    assert "innerHTML" not in html
    assert not re.search(r"https?://", html)
