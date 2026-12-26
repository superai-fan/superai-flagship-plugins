"""Pytest suite for superai-voice-clone-tts (dual-mode TTS planning engine)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_voice_clone_tts import (
    AudioCacheIndex,
    PLUGIN_ID,
    TOOL_SPEC,
    build_prosody_plan,
    clean_tts_text,
    get_setup_checklist,
    handle_tool,
    list_voices,
    main,
    resolve_initial_provider,
    route_synthesis,
    should_auto_read,
    split_segments,
    validate_reference_clip,
)


def test_manifest_and_ui_hygiene() -> None:
    assert PLUGIN_ID == "superai-voice-clone-tts"
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
        "id", "slug", "name_en", "name_zh", "version", "category", "execution_mode",
        "compat", "license", "intent_tags", "summary_en", "summary_zh", "homepage",
        "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected
    assert manifest["id"] == PLUGIN_ID
    assert manifest["category"] == "语音与音频"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True

    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for forbidden in (
        "<script " + 'src="http',
        "<link " + 'href="http',
        "<iframe " + 'src="http',
        "document." + "write",
        "create" + "Element('script')",
        "ev" + "al(",
        "new " + "Function(",
    ):
        assert forbidden not in html
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html


def test_text_cleaner_and_segmenter() -> None:
    raw = """# Title
Read [SuperAI Docs](https://superai.fan) with **bold** and `code`.
```python
print(1)
```
| col1 | col2 |
| --- | --- |
| val1 | val2 |
🚀 Great result!"""
    cleaned = clean_tts_text(raw)
    assert "SuperAI Docs" in cleaned
    assert "https://" not in cleaned
    assert "print(1)" not in cleaned
    assert "**" not in cleaned
    assert "val1" not in cleaned
    assert "🚀" not in cleaned

    sample = "See e.g. Dr. Smith measured 3.14 meters. 这是第一句。这是第二句！"
    segs = split_segments(sample, max_chars=25)
    assert len(segs) >= 2
    assert any("e.g." in s and "Dr." in s for s in segs)
    assert any("3.14" in s for s in segs)

    hard = split_segments("字" * 50, max_chars=20)
    assert [len(x) for x in hard] == [20, 20, 10]


def test_reference_clip_qa() -> None:
    good = validate_reference_clip(
        {
            "format": "wav",
            "duration_sec": 8.0,
            "sample_rate_hz": 32000,
            "channels": 1,
            "snr_db": 24.0,
            "clipping_ratio": 0.0,
            "reference_text": "清晰的中文参考语句。",
        }
    )
    assert good["verdict"] == "PASS"
    assert good["clone_ready"] is True
    assert good["score"] == 100

    warn = validate_reference_clip(
        {
            "format": "mp3",
            "duration_sec": 2.0,
            "sample_rate_hz": 22050,
            "channels": 2,
            "reference_text": "Short clip",
        }
    )
    assert warn["verdict"] == "WARN"
    assert warn["clone_ready"] is True

    bad = validate_reference_clip(
        {
            "format": "exe",
            "duration_sec": 0.4,
            "sample_rate_hz": 8000,
            "reference_text": "",
        }
    )
    assert bad["verdict"] == "REJECT"
    assert bad["clone_ready"] is False


def test_prosody_plan_and_emotions() -> None:
    plan = build_prosody_plan("你好世界。Welcome to voice synthesis.", emotion="warm", speed=1.0, pitch_pct=2)
    assert plan["emotion"] == "warm"
    assert plan["prosody"]["speed"] == 0.95
    assert plan["prosody"]["pitch"] == "+3%"
    assert plan["estimated_duration_sec"] > 0
    assert "<speak " in plan["markup"] and "<prosody " in plan["markup"]

    with pytest.raises(ValueError):
        build_prosody_plan("hi", emotion="unknown-mood")


def test_dual_mode_router_and_offline_guard() -> None:
    # Offline-only forces local_gsv
    offline = route_synthesis("测试离线模式。", preferred_provider="cloud_edge", offline_only=True, local_engine_ready=True)
    assert offline["ok"] is True
    assert offline["provider"] == "local_gsv"
    assert offline["fallback_used"] is True
    assert offline["voice"]["provider"] == "local_gsv"

    # Offline-only refuses when local engine unavailable
    blocked = route_synthesis("blocked", preferred_provider="cloud_edge", offline_only=True, local_engine_ready=False)
    assert blocked["ok"] is False

    # Local unavailable falls back to cloud
    fb = route_synthesis("fallback", preferred_provider="local_gsv", local_engine_ready=False, cloud_available=True)
    assert fb["ok"] is True
    assert fb["provider"] == "cloud_edge"
    assert fb["fallback_used"] is True


def test_auto_read_policy_and_migration() -> None:
    policy = {"enabled": True, "barge_in": True, "min_chars": 2}
    assert should_auto_read({"role": "assistant", "content": "Hello!"}, policy)["action"] == "read_now"
    assert should_auto_read({"role": "assistant", "content": "New!"}, policy, currently_playing=True)["action"] == "interrupt_and_read"
    assert should_auto_read({"role": "assistant", "content": "Thinking", "is_reasoning": True}, policy)["read"] is False
    assert should_auto_read({"role": "user", "content": "Hi"}, policy)["read"] is False

    assert resolve_initial_provider({})["provider"] == "cloud_edge"
    assert resolve_initial_provider({"voices": [{"id": "custom"}]})["provider"] == "local_gsv"
    assert resolve_initial_provider({"provider": "cloud_edge", "voices": [{"id": "custom"}]})["migrated"] is False


def test_lru_audio_cache_index() -> None:
    cache = AudioCacheIndex(max_files=2, max_bytes=2048)
    cache.put("a.mp3", 500, "cloud_edge", "zh-CN-XiaoxiaoNeural", 2.0)
    cache.put("b.wav", 600, "local_gsv", "local-narrator-zh", 3.0)
    # Touch a.mp3 so b.wav becomes LRU
    assert cache.get("a.mp3") is not None
    res = cache.put("c.mp3", 500, "cloud_edge", "en-US-AriaNeural", 2.5)
    assert res["evicted"] == ["b.wav"]
    assert cache.stats()["file_count"] == 2

    with pytest.raises(ValueError):
        cache.put("../bad.mp3", 10, "cloud_edge", "x")


def test_handle_tool_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert len(TOOL_SPEC) == 6
    assert len(list_voices(provider="local_gsv")) >= 3
    assert get_setup_checklist("dual")["step_count"] == 8

    cache = AudioCacheIndex()
    put_res = handle_tool(
        "tts_manage_audio_cache",
        {"action": "put", "name": "demo.mp3", "size_bytes": 1200, "provider": "cloud_edge"},
        cache=cache,
    )
    assert put_res["stored"]["url"] == "/audio/demo.mp3"

    rc_list = main(["--list-tools"])
    assert rc_list == 0
    assert len(json.loads(capsys.readouterr().out)) == 6

    rc_call = main(["--tool", "tts_clean_and_segment", "--args", '{"text":"**Hi**! 你好。","max_chars":10}'])
    assert rc_call == 0
    data = json.loads(capsys.readouterr().out)
    assert data["cleaned_text"] == "Hi! 你好。"
    assert data["segment_count"] == 1

    rc_split = main(["--tool", "tts_clean_and_segment", "--args", '{"text":"第一句很长很长。第二句很长很长。","max_chars":10}'])
    assert rc_split == 0
    split_data = json.loads(capsys.readouterr().out)
    assert split_data["segment_count"] == 2

    rc_bad = main(["--tool", "tts_list_voices", "--args", "not-json"])
    assert rc_bad == 2
