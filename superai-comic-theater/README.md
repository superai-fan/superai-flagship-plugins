# SuperAI Comic Theater · SuperAI 漫剧剧场

[![License: MIT](https://superai.fan)](https://superai.fan/plugins/superai-comic-theater)

ComfyUI-compatible plug-and-play comic and video workflow theater engine in pure Python 3.12 standard library.

基于纯 Python 3.12 标准库实现的 ComfyUI 兼容漫剧与视频工作流剧场引擎，零外部依赖、无网络请求、无外部二进制调用。

---

## Overview / 概述

**English**  
`superai-comic-theater` turns ComfyUI-compatible workflow graphs (both UI node/link format and API prompt maps) into validated, typed parameter slot cards, compiles shot prompts from offline curated presets and asset descriptions, schedules runs through a deterministic state machine with a mockable local runner, and exports digest-verified media timeline manifests.

**中文**  
`superai-comic-theater` 将 ComfyUI 兼容工作流图（支持 UI 节点/连线格式与 API 提示词映射格式）解析为经过 DAG 校验与类型标注的参数槽位卡片；结合离线精选提示词预设库与角色/场景/道具设定编译分镜提示词；通过确定性状态机与可模拟本地执行器调度任务队列；最终导出带 SHA-256 摘要校验的媒体时间轴清单（Media Manifest）。

---

## Architecture / 架构

```mermaid
flowchart LR
    G["Workflow Graph / Slot Spec\n工作流图 / 槽位定义"] --> V["DAG Validator & Slot Extractor\nDAG 校验与槽位提取"]
    P["Presets & Assets\n预设库与图库资产"] --> C["Prompt Compiler\n提示词编译器"]
    V --> Q["Queue Scheduler\n确定性任务队列"]
    C --> Q
    Q --> R["Mockable Local Runner\n可模拟本地执行器"]
    R --> M["Media Timeline Manifest\n媒体清单 + SHA-256 Digest"]
```

---

## Key Features / 核心特性

- **Dual-Format Graph Validation**: Validates UI format (`nodes` + `links`, dropping `mode=2` muted nodes and marking `mode=4` passthroughs) and API prompt maps; detects duplicate node IDs, missing link targets, and dependency cycles via Kahn's topological sort.
- **Semantic Slot Extraction**: Auto-classifies editable inputs into `image`, `audio`, `text`, `number`, `boolean`, and `option` slots with `positive` / `negative` / `other` roles and safe numeric bounds.
- **Plug-and-Play Built-In Templates**: Ships 6 ready-to-use templates (`t2i`, `i2i`, `t2v`, `i2v`, `lipsync`, `upscale`).
- **Offline Prompt Presets & Compiler**: Curated lighting, lens, style, camera motion, and negative guard snippets merged with framing, camera, action, and asset descriptions.
- **Deterministic Queue Scheduler**: Full lifecycle transitions (`queued` -> `running` -> `success` | `error` | `canceled`), parameter validation, and simulated artifact receipts with checksums.
- **Media Manifest Export**: Tracks projects, assets (`character`, `scene`, `prop`), storyboard shots, timeline offsets, and SHA-256 manifest digests.
- **Zero-Trust Ready**: Zero network imports, zero subprocess/binary invocations, zero external UI assets.

---

## MCP Tools / 工具清单

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `theater_workflow_register` | Validate and register a ComfyUI-compatible graph or slot template | 校验并注册 ComfyUI 兼容工作流图或槽位模板 |
| `theater_workflow_list` | List and filter workflows by category, output kind, or query | 按分类、产出类型或关键词查询工作流 |
| `theater_prompt_compile` | Compile shot prompts with presets/assets or search presets | 编译正负向分镜提示词或检索离线预设库 |
| `theater_queue_submit` | Validate slot overrides and enqueue (or simulate) a run job | 校验槽位参数并提交任务至队列（支持即时模拟执行） |
| `theater_queue_control` | List, start, complete, fail, cancel, or run next queued job | 查询或推进队列任务状态（启动/完成/失败/取消） |
| `theater_manifest_export` | Manage projects, assets, shots, and export media manifest | 管理漫剧项目、资产与分镜，导出媒体时间轴清单 |

---

## CLI & Python Usage / 命令行与 API 示例

### List MCP Tool Spec

```sh
python src/superai_comic_theater.py --list-tools
```

### List Workflows, Compile Prompt & Submit Run

```sh
python src/superai_comic_theater.py --tool theater_workflow_list --args '{"category":"i2v"}'

python src/superai_comic_theater.py --tool theater_prompt_compile --args '{"framing":"medium close-up","action":"hero steps into rain","preset_ids":["lt-neon","cm-push","ng-anat"]}'

python src/superai_comic_theater.py --store theater_state.json --tool theater_queue_submit --args '{"workflow_key":"studio::i2v-first-frame","prompt":"slow push-in over neon street","execute":true}'
```

### Python API

```python
from src.superai_comic_theater import ComicTheaterEngine, handle_tool

engine = ComicTheaterEngine()
proj = handle_tool("theater_manifest_export", {
    "action": "create_project",
    "title": "Rainy Alley Pilot",
    "ratio": "9:16",
}, engine=engine)
pid = proj["project"]["project_id"]

shot = handle_tool("theater_manifest_export", {
    "action": "add_shot",
    "project_id": pid,
    "shot_action": "Detective opens glowing lantern",
    "seconds": 4,
}, engine=engine)

handle_tool("theater_queue_submit", {
    "workflow_key": "studio::i2v-first-frame",
    "shot_id": shot["shot"]["shot_id"],
    "prompt": "slow push-in, lantern glow",
    "execute": True,
}, engine=engine)

manifest = handle_tool("theater_manifest_export", {
    "action": "export_manifest",
    "project_id": pid,
}, engine=engine)
print(manifest["total_duration_sec"], manifest["digest"])
```

---

## Interactive UI / 交互界面

Open `ui/index.html` directly in any browser. It is a single zero-dependency HTML+CSS+JS workbench using the SuperAI minimalist monochrome aesthetic (`#FFFFFF` background, `#F9FAFB` surface, `#E5E7EB` borders, `#0F172A` primary ink, `#16A34A` metric accent):

1. **Workflow Slots**: Browse and filter workflows by category/search, inspect typed slots, fill generated parameter inputs, append prompt presets, and enqueue jobs.
2. **Run Queue & Shots**: Monitor job states, advance/complete/cancel queued jobs, inspect simulated SVG storyboard frame previews, and attach completed runs to shots.
3. **Media Manifest**: Review timeline clip bars, total duration, completion ratio, SHA-256-style digest, and live manifest JSON payload.

---

## License & Links / 许可与链接

- License: [MIT](LICENSE) (`Copyright (c) 2026 SuperAI Open-Source Community`)
- Homepage: https://superai.fan/plugins/superai-comic-theater
- Platform: https://superai.fan
- Repository: https://github.com/superai-fan
