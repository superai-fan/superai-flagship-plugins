# SuperAI Voice Suite · SuperAI 语音套件

A clean-room, pure Python 3.12 stdlib unified TTS synthesis planner and ASR transcription envelope toolkit with SRT/WebVTT export, workspace path-traversal protection, and thread-safe concurrency slot locking.

基于纯 Python 3.12 标准库的统一 TTS 合成规划与 ASR 转写信封工具箱，提供 SRT/WebVTT 字幕导出、工作区路径防越界守卫与线程安全的并发输出槽位队列。

- Homepage / 主页: https://superai.fan/plugins/superai-voice-suite
- Ecosystem / 生态: https://superai.fan
- Community / 社区: https://github.com/superai-fan

## Overview · 概述

SuperAI Voice Suite models both directions of voice workflows—text-to-speech planning and speech-to-text transcript normalization—without external SDKs, network calls, or native binaries. Workspace path guards prevent traversal and symlink escapes, and a thread-safe slot queue protects concurrent output paths from collisions.

SuperAI 语音套件无需任何外部依赖或原生二进制即可完成语音合成规划（中英分句与时长估算）与转写信封标准化（25 MB 上限校验与字幕导出），同时内置工作区防越界守卫与并发输出槽位锁。

## Architecture · 架构

```mermaid
flowchart LR
    U["User / Agent (CLI · MCP)"] --> T["TOOL_SPEC & handle_tool"]
    T --> V["Voice Catalog & TTS Planner"]
    T --> A["ASR Envelope & SRT/VTT Exporter"]
    T --> P["Workspace Path Guard"]
    T --> Q["Thread-Safe Slot Queue"]
```

## MCP Tools · 工具列表

| Tool | Description (EN / 中文) |
| --- | --- |
| `voice_list_voices` | Filter curated multilingual voices / 筛选多语言音色清单 |
| `voice_plan_tts` | Split sentences & plan TTS synthesis / 分句并规划 TTS 合成任务 |
| `voice_build_asr_envelope` | Validate audio (25 MB cap) & normalize transcript / 校验音频并构建 ASR 转写信封 |
| `voice_export_subtitles` | Export SRT, WebVTT, or plain text / 导出 SRT/WebVTT/TXT 字幕 |
| `voice_guard_path` | Guard workspace paths against traversal & symlinks / 工作区路径安全校验与防重名 |
| `voice_manage_queue` | Acquire, release, or inspect output slots / 管理并发输出槽位队列 |

## CLI & Python API Examples · 命令行与 API 示例

```bash
python -m src.superai_voice_suite --list-tools
python -m src.superai_voice_suite --tool voice_list_voices --args '{"locale":"zh"}'
python -m src.superai_voice_suite --tool voice_plan_tts --args '{"text":"你好，欢迎使用 SuperAI 语音套件。","voice_id":"zh-cn-warm-f"}'
python -m src.superai_voice_suite --tool voice_export_subtitles --args '{"format":"srt","segments":[{"start_ms":0,"end_ms":1500,"text":"Hello"}]}'
```

```python
from src import plan_tts_synthesis, export_subtitles

plan = plan_tts_synthesis("第一句测试。Second sentence test.", voice_id="zh-cn-warm-f", speed=1.2)
srt = export_subtitles(plan["chunks"], fmt="srt")
assert plan["chunk_count"] == 2 and "-->" in srt["content"]
```

## License · 许可证

MIT License — Copyright (c) 2026 SuperAI Open-Source Community. See `LICENSE`.
