"""Unit and contract tests for superai-voice-suite."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src import (  # noqa: E402
    MAX_AUDIO_BYTES,
    PLUGIN_ID,
    TOOL_SPEC,
    VOICE_CATALOG,
    VoiceSlotQueue,
    build_asr_envelope,
    export_subtitles,
    format_timestamp,
    handle_tool,
    main,
    plan_tts_synthesis,
    resolve_safe_workspace_path,
    split_sentences,
)

EXPECTED_MANIFEST_KEYS = {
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


def test_manifest_matches_v2_schema() -> None:
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    assert set(manifest.keys()) == EXPECTED_MANIFEST_KEYS
    assert manifest["id"] == PLUGIN_ID == "superai-voice-suite"
    assert manifest["slug"] == "superai-voice-suite"
    assert manifest["category"] == "语音与音频"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-voice-suite"
    assert manifest["zero_trust_verified"] is True


def test_voice_catalog_and_tts_planner() -> None:
    assert len(VOICE_CATALOG) >= 10
    plan = plan_tts_synthesis(
        "你好，欢迎使用语音套件。这是第二句测试文本。And here is a short English sentence.",
        voice_id="zh-cn-warm-f",
        speed=1.25,
        output_format="mp3",
        max_chunk_chars=24,
    )
    assert plan["ok"] is True
    assert plan["chunk_count"] >= 3
    assert plan["estimated_duration_ms"] > 0
    assert plan["chunks"][0]["start_ms"] == 0
    assert plan["chunks"][-1]["end_ms"] == plan["estimated_duration_ms"]

    with pytest.raises(ValueError):
        plan_tts_synthesis("", voice_id="zh-cn-warm-f")
    with pytest.raises(ValueError):
        plan_tts_synthesis("hello", speed=3.5)
    with pytest.raises(ValueError):
        plan_tts_synthesis("hello", output_format="exe")


def test_sentence_splitter_handles_long_unbroken_text() -> None:
    long_text = "甲" * 95
    chunks = split_sentences(long_text, max_chunk_chars=30)
    assert len(chunks) == 4
    assert "".join(chunks) == long_text


def test_asr_envelope_and_size_limit() -> None:
    env = build_asr_envelope(
        filename="meeting.wav",
        byte_size=4096,
        transcript="第一段汇报进展。第二段讨论风险。",
        language="zh",
    )
    assert env["ok"] is True
    assert env["segment_count"] == 2
    assert env["duration_ms"] > 0

    custom = build_asr_envelope(
        filename="clip.mp3",
        byte_size=1024,
        segments=[{"start_ms": 0, "end_ms": 1200, "speaker": "Alice", "text": "Ready"}],
    )
    assert custom["segments"][0]["speaker"] == "Alice"

    with pytest.raises(ValueError):
        build_asr_envelope(filename="huge.wav", byte_size=MAX_AUDIO_BYTES + 1)
    with pytest.raises(ValueError):
        build_asr_envelope(filename="notes.txt", byte_size=100)


def test_subtitle_exports_srt_vtt_txt() -> None:
    assert format_timestamp(3723456, style="srt") == "01:02:03,456"
    assert format_timestamp(3723456, style="vtt") == "01:02:03.456"
    segs = [
        {"start_ms": 0, "end_ms": 1500, "speaker": "S1", "text": "你好"},
        {"start_ms": 1700, "end_ms": 3200, "speaker": "S2", "text": "世界"},
    ]
    srt = export_subtitles(segs, fmt="srt", include_speaker=True)
    assert "00:00:00,000 --> 00:00:01,500" in srt["content"]
    assert "[S1] 你好" in srt["content"]

    vtt = export_subtitles(segs, fmt="vtt")
    assert vtt["content"].startswith("WEBVTT")
    assert "00:00:01.700 --> 00:00:03.200" in vtt["content"]

    txt = export_subtitles(segs, fmt="txt")
    assert txt["content"] == "你好\n世界"

    with pytest.raises(ValueError):
        export_subtitles(segs, fmt="ass")


def test_workspace_path_guard_and_collision_suffix(tmp_path: Path) -> None:
    ok_res = resolve_safe_workspace_path("audio/out.mp3", tmp_path)
    assert ok_res["ok"] is True
    assert ok_res["relative_path"] == "audio/out.mp3"
    assert ok_res["collision_renamed"] is False

    existing = tmp_path / "audio" / "out.mp3"
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_bytes(b"placeholder")
    renamed = resolve_safe_workspace_path("audio/out.mp3", tmp_path, overwrite=False)
    assert renamed["ok"] is True
    assert renamed["relative_path"] == "audio/out_1.mp3"
    assert renamed["collision_renamed"] is True

    assert resolve_safe_workspace_path("../escape.mp3", tmp_path)["ok"] is False
    assert resolve_safe_workspace_path("audio/script.py", tmp_path)["ok"] is False
    assert resolve_safe_workspace_path("bad\x00.mp3", tmp_path)["ok"] is False
    outside = tmp_path.parent / "outside_dir" / "clip.mp3"
    assert resolve_safe_workspace_path(str(outside), tmp_path)["ok"] is False


def test_concurrency_safe_slot_queue() -> None:
    q = VoiceSlotQueue(max_concurrency=2)
    j1 = q.acquire("out/a.mp3", kind="tts")
    assert j1["ok"] is True
    dup = q.acquire("out/a.mp3", kind="tts")
    assert dup["ok"] is False and dup["error"] == "output_slot_busy"

    j2 = q.acquire("out/b.wav", kind="asr")
    assert j2["ok"] is True
    full = q.acquire("out/c.mp3", kind="tts")
    assert full["ok"] is False and full["error"] == "queue_full"

    assert q.status()["available_slots"] == 0
    rel = q.release(j1["job"]["job_id"])
    assert rel["ok"] is True
    assert q.status()["completed_count"] == 1
    assert q.acquire("out/a.mp3")["ok"] is True


def test_tool_spec_handle_tool_and_errors(tmp_path: Path) -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    assert {t["name"] for t in TOOL_SPEC} == {
        "voice_list_voices",
        "voice_plan_tts",
        "voice_build_asr_envelope",
        "voice_export_subtitles",
        "voice_guard_path",
        "voice_manage_queue",
    }
    assert handle_tool("voice_list_voices", {"locale": "zh"})["total"] >= 3
    assert handle_tool("voice_plan_tts", {"text": "测试文本"})["ok"] is True
    assert handle_tool("voice_build_asr_envelope", {"filename": "a.wav", "byte_size": 500, "transcript": "嗨"})["ok"] is True
    assert handle_tool("voice_export_subtitles", {"format": "srt", "segments": [{"start_ms": 0, "end_ms": 500, "text": "ok"}]})["ok"] is True
    assert handle_tool("voice_guard_path", {"target": "voice.mp3", "workspace_root": str(tmp_path)})["ok"] is True
    assert handle_tool("voice_manage_queue", {"action": "status"})["ok"] is True

    with pytest.raises(ValueError):
        handle_tool("voice_unknown", {})


def test_cli_list_tools_invoke_and_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID and len(listed["tools"]) == 6

    assert main(["--tool", "voice_list_voices", "--args", '{"locale":"en"}']) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["total"] >= 3

    assert main(["--tool", "voice_list_voices", "--args", "{broken"]) == 2
    assert main(["--tool", "voice_unknown", "--args", "{}"]) == 1


def test_clean_room_source_has_no_network_or_dynamic_exec() -> None:
    src_text = (PLUGIN_ROOT / "src" / "superai_voice_suite.py").read_text(encoding="utf-8")
    for mod in ("requests", "urllib", "httpx", "aiohttp", "socket", "subprocess"):
        assert not re.search(rf"^\s*(?:import|from)\s+{mod}\b", src_text, re.MULTILINE)
    dyn_pat = r"\b" + "".join(("ev", "al")) + r"\s*\(|\b" + "".join(("ex", "ec")) + r"\s*\(|" + "".join(("__", "import", "__")) + r"\s*\("
    assert not re.search(dyn_pat, src_text)
    assert "".join(("except ", "Exception", ": pass")) not in src_text
