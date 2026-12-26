# SuperAI Media FFmpeg Planner / SuperAI 音视频流水线规划器

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Zero-Trust Verified](https://img.shields.io/badge/Zero--Trust-Verified-16A34A.svg)](https://superai.fan/plugins/superai-media-ffmpeg)

> Official SuperAI curated `local_bridge` plugin (`compat: ["superai", "mcp", "dsh"]`).  
> SuperAI 官方精选 `local_bridge` 音视频流水线规划插件（纯 Python 3.12 标准库，零子进程、零网络、零二进制依赖）。

---

## Overview / 简介

**English**:  
**SuperAI Media FFmpeg Planner** compiles safe, injection-resistant, FFmpeg-compatible `argv` arrays, filtergraphs, timecode conversions, and storyboard contact-sheet plans strictly in dry-run mode. It enforces source-file overwrite protection, rejects shell metacharacters / traversal / remote protocols, and validates multi-step artifact lineage before any external host runtime executes a command.

**中文**：  
**SuperAI 音视频流水线规划器**以纯干跑模式生成防注入的 FFmpeg 兼容参数数组（`argv`）、音视频滤镜图、时间码转换与总览图分格规划。内置源文件覆写保护、路径穿越/远端协议拦截与多步产物血缘校验，适合在零信任环境中先规划审计、再由受控宿主执行。

---

## Capabilities / 核心能力

- **Safe Argv Builders (Dry-Run Only)**: `probe`, `trim` (stream-copy or H.264 reencode), `concat` (demuxer list or normalized `filter_complex` with `anullsrc` silent fallback), `transcode` (6 presets), `subtitle_burn` (escaped filter paths), `extract` (audio / subtitle / single frame / validated `%0Nd` frame sequence), `gif` (2-pass `palettegen` + `paletteuse`), `adjust` (cascaded `atempo` speed, volume, mute, rotate), and `contact_sheet`.
- **Injection & Source Protection**: Rejects leading `-` flags, `..` traversal, control characters, shell metacharacters, remote protocol schemes, and outputs colliding with any input source path.
- **Timecode Parser**: Parses numeric seconds, `MM:SS(.mmm)`, and `HH:MM:SS(.mmm)` strictly into float seconds and `HH:MM:SS.mmm`.
- **Filtergraph Compiler**: Compiles structured steps (`scale`, `pad`, `fps`, `crop`, `rotate`, `speed`, `volume`, `setsar`, `format`, `subtitles`, `tile`) into validated `-vf` / `-af` strings.
- **Multi-Step Pipeline Validation**: Tracks intermediate artifact lineage across chained jobs and blocks late steps from overwriting initial sources.

---

## MCP Tools / 工具列表

| Tool Name | Description / 说明 |
|---|---|
| `media_list_presets` | List 6 encoding presets and all 9 supported operations. |
| `media_parse_timecode` | Parse and normalize seconds / `MM:SS` / `HH:MM:SS.mmm` timecodes. |
| `media_compile_filtergraph` | Compile structured video/audio steps into safe `-vf` and `-af` expressions. |
| `media_plan_operation` | Build a validated dry-run argv plan for any supported media operation. |
| `media_plan_contact_sheet` | Compute storyboard grid dimensions, microsecond-floored seek times, and tile argv. |
| `media_validate_pipeline` | Chain multiple dry-run jobs and audit lineage, source preservation, and argv safety. |

---

## CLI & Python Examples / 使用示例

### CLI

```bash
python src/superai_media_ffmpeg.py --list-tools

python src/superai_media_ffmpeg.py --tool media_parse_timecode --args '{"value":"01:02:03.500"}'

python src/superai_media_ffmpeg.py --tool media_plan_operation --args '{"operation":"trim","spec":{"input":"clips/raw.mp4","output":"clips/cut.mp4","start":"00:05","end":"00:20"}}'
```

### Python API

```python
from src.superai_media_ffmpeg import plan_media_job, plan_contact_sheet, plan_pipeline

job = plan_media_job("transcode", {"input": "in.mp4", "output": "out.mp4", "preset": "vertical-1080p"})
assert job["dry_run"] is True and job["audit"]["safe"] is True

sheet = plan_contact_sheet({"input": "in.mp4", "duration": 120.0, "count": 12, "columns": 4})
print(sheet["canvas_width"], sheet["canvas_height"], len(sheet["frames"]))
```

### Tests / 测试

```bash
python -m pytest -q
```

---

## Links & License / 链接与许可

- Homepage: https://superai.fan/plugins/superai-media-ffmpeg
- Platform: https://superai.fan
- GitHub: https://github.com/superai-fan
- License: **MIT** — Copyright (c) 2026 SuperAI Open-Source Community. See [LICENSE](LICENSE).
