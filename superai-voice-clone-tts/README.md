# SuperAI Voice Clone TTS Studio / SuperAI 音色克隆与朗读工坊

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Zero-Trust Verified](https://img.shields.io/badge/Zero--Trust-Verified-16A34A.svg)](https://superai.fan/plugins/superai-voice-clone-tts)

> Official SuperAI curated `hybrid` plugin (`compat: ["superai", "mcp", "dsh"]`).  
> SuperAI 官方精选 `hybrid` 音色克隆与朗读规划插件（纯 Python 3.12 标准库 + 零依赖极简黑白 `ui/index.html`）。

---

## Overview / 简介

**English**:  
**SuperAI Voice Clone TTS Studio** is a dual-mode TTS planning engine bridging **Cloud Quick Mode** (Edge-compatible natural voices) and **Local Pro Mode** (GSV-Lite compatible voice cloning). It runs strictly with Python 3.12 stdlib (zero network/subprocess/binary execution), offering markdown cleaning, abbreviation-safe segmentation, reference-clip QA scoring, prosody markup generation, privacy-aware routing, auto-read / barge-in policy checks, and an LRU audio-store metadata index.

**中文**：  
**SuperAI 音色克隆与朗读工坊**提供**云端快速模式**与**本地专业克隆模式**的双模规划引擎。零网络、零子进程、零第三方依赖，内置 Markdown 清洗、保护小数与缩写的双语分句、参考音频质检、情感韵律标记、离线隐私路由、自动朗读/打断策略及 LRU 音频缓存索引。

---

## MCP Tools / 工具列表

| Tool Name | Purpose / 说明 |
|---|---|
| `tts_list_voices` | List curated `cloud_edge` and `local_gsv` voice presets with provider/language filtering. |
| `tts_clean_and_segment` | Clean markdown/links/code/emojis and split long bilingual text into progressive segments. |
| `tts_validate_reference_clip` | Score reference clip metadata (format, duration, sample rate, SNR, transcript) for cloning. |
| `tts_plan_synthesis` | Route dual-mode synthesis with offline-only guard, prosody markup, and cache URL suggestion. |
| `tts_manage_audio_cache` | Manage LRU audio-store metadata entries (`put`/`get`/`list`/`stats`) with safe filename checks. |
| `tts_get_setup_checklist` | Return Cloud Quick / Local Pro setup checklists and provider migration guidance. |

---

## CLI & Python Usage / 使用示例

```bash
python src/superai_voice_clone_tts.py --list-tools

python src/superai_voice_clone_tts.py --tool tts_plan_synthesis --args '{"text":"Hello **world**! 你好世界。","preferred_provider":"local_gsv","offline_only":true,"emotion":"warm"}'
```

```python
from src.superai_voice_clone_tts import route_synthesis, validate_reference_clip

qa = validate_reference_clip({
    "format": "wav",
    "duration_sec": 7.5,
    "sample_rate_hz": 32000,
    "channels": 1,
    "snr_db": 24,
    "reference_text": "清晰的参考语音文本。",
})
assert qa["clone_ready"] is True

plan = route_synthesis("See e.g. 3.14 seconds of [docs](https://superai.fan).", emotion="calm")
assert plan["ok"] is True
```

### Tests / 测试

```bash
python -m pytest -q
```

---

## Links & License / 链接与许可

- Homepage: https://superai.fan/plugins/superai-voice-clone-tts
- Platform: https://superai.fan
- GitHub: https://github.com/superai-fan
- License: **MIT** — Copyright (c) 2026 SuperAI Open-Source Community. See [LICENSE](LICENSE).
