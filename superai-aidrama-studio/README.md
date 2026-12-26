# SuperAI Short-Drama Studio | SuperAI 短剧工坊

Structured 8-stage AI short-drama studio workbench covering concept, story bible, locked assets & LOOK wardrobe variants, episodes, storyboards, multi-dialect prompt compilation, production ledger, and deterministic QA validation.

结构化八阶段 AI 短剧制片工作台，完整覆盖构想、总纲、资产与造型锁、分集、分镜、多方言提示词编译、生产台账与确定性硬校验质检。

- **Plugin ID**: `superai-aidrama-studio`
- **Category**: `工作流与自动化` (Workflow & Automation)
- **Mode**: `hybrid` (`superai`, `mcp`, `dsh`)
- **Homepage**: https://superai.fan/plugins/superai-aidrama-studio
- **License**: MIT — Copyright (c) 2026 SuperAI Open-Source Community
- **Dependencies**: Zero third-party Python dependencies (pure Python 3.12 stdlib, zero network calls)

---

## 8-Stage Pipeline | 八阶段流水线

```text
1. Concept (构想) -> 2. Bible (总纲/风格锚) -> 3. Assets (资产与造型锁) -> 4. Episodes (分集与节拍)
        -> 5. Storyboards (分镜) -> 6. Prompts (多方言编译) -> 7. Ledger (生产台账) -> 8. QA (硬校验)
```

## Core Capabilities | 核心能力

- **Genre Style Presets | 题材风格预设**: 9 curated presets (`costume`, `xianxia`, `urban`, `suspense`, `scifi`, `realism`, `family`, `sweet`, `comedy`) filling missing `STYLE_A` anchor fields without overwriting manual edits.
- **Asset Identity Lock & LOOKs | 身份锁与造型分离**: Characters store immutable `identity_lock` strings alongside episodic `looks` wardrobe variants; shots bind specific LOOK IDs per character.
- **Script Import & Beat Balancing | 剧本拆集与节拍均衡**: Parses `EP01` / `第X集` headers, extracts dialogue speakers, estimates runtime (`auto` / `fixed`), and distributes beat seconds with largest-remainder rounding.
- **Multi-Dialect Prompt Compiler | 多方言提示词编译器**: Compiles shots deterministically into `generic_zh`, `generic_en`, `cinematic_v2`, `timeline_h3`, `motion_kling`, and `scene_wan` with literal identity/LOOK injection and SHA-256 `input_hash` staleness tracking.
- **Deterministic QA Validator | 确定性硬校验 (`DR-001`..`DR-011`)**: Catches duplicate/empty IDs, broken foreign keys, beat/shot duration drift, dialogue capacity overflow, multi-action shot crowding, contradictory constraints, unlocked style anchors, `timeline_h3` mutual exclusion, stale compiled prompts, and budget overruns.
- **Production Ledger & Markdown Export | 生产台账与导出**: Rolls up image/video/audio unit estimates, stage readiness across all 8 stages, and exports clean Markdown handoff specs.

## MCP Tool Surface | 工具列表

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `studio_project` | Create/get/list project, update bible & lock style anchor, export Markdown | 创建/查询项目、更新总纲与锁定风格锚、导出 Markdown |
| `studio_asset` | Upsert character (with LOOK variants), scene, or prop asset | 添加或更新角色（含造型变体）、场景、道具 |
| `studio_episode` | Import multi-episode script with auto duration & beat balancing | 导入多集剧本并自动估算时长与均衡节拍 |
| `studio_storyboard` | Add/update storyboard shot with prerequisite validation | 添加或更新分镜镜头（带前置条件检查） |
| `studio_compile` | Compile episode shots into target prompt dialect with hash | 编译本集分镜为目标提示词方言并生成防过期哈希 |
| `studio_qa_ledger` | Run `DR-001`..`DR-011` QA checks and compute 8-stage ledger | 执行硬校验并计算八阶段生产台账 |

## CLI & Python Usage | 命令行与示例

```bash
python -m src.superai_aidrama_studio --list-tools

python -m src.superai_aidrama_studio --tool studio_project \
  --args '{"op":"create","project_id":"demo-01","title":"Midnight Dome","genre":"suspense","logline":"An archivist finds tomorrow printed on tape."}'
```

```python
from src.superai_aidrama_studio import DramaStudio, compute_ledger, validate_project

studio = DramaStudio(store_dir="./drama_projects")
studio.create_project("demo-01", "Midnight Dome", genre="suspense", logline="Tomorrow printed on tape.")
studio.update_bible("demo-01", premise="A clock prints tomorrow.", lock_style=True)
studio.upsert_asset("demo-01", "character", {"id": "CHR-LIN", "name": "Lin", "identity_lock": "short bob, silver pin"})
studio.upsert_asset("demo-01", "scene", {"id": "SCN-DOME", "name": "Dome", "description": "Rain glass roof"})
studio.import_script("demo-01", "EP01: Opening\nLin: Did the shutter lock?")
studio.add_shot("demo-01", "EP01", {"id": "SH01", "scene_id": "SCN-DOME", "characters": ["CHR-LIN"], "action": "Lin pauses", "duration": 5})
studio.compile_episode("demo-01", "EP01", dialect="cinematic_v2")
print(validate_project(studio.projects["demo-01"]), compute_ledger(studio.projects["demo-01"]))
```

## Interactive Workbench UI | 交互式工作台

Open [ui/index.html](ui/index.html) directly in a browser. Zero external scripts, fonts, CDNs, or network calls. Implements the minimalist B&W aesthetic with `#16A34A` metric accent, bilingual `EN / 中文` toggle, and all 8 interactive stages.

## Verification | 测试

```bash
python -m pytest -q
```

Part of the SuperAI Open-Source Community (https://superai.fan | https://github.com/superai-fan). MIT Licensed.
