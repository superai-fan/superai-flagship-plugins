# SuperAI Image Studio (`superai-image-studio`)

**Homepage:** <https://superai.fan/plugins/superai-image-studio> · **Community:** <https://superai.fan> · **Source:** <https://github.com/superai-fan> · **License:** MIT

A zero-dependency, pure Python 3.12 standard-library engine and self-contained 3-column workbench UI for multi-channel image request shaping, infinite node-graph canvas workflows, bilingual prompt templates, ecommerce product-set planning, and canvas skill pipelines.

一个零外部依赖、基于纯 Python 3.12 标准库与自包含三栏工作台界面的多渠道图像工作台，提供可插拔请求塑形适配器、无限节点画布、双语提示词模板库、电商套图规划与画布技能流水线。

---

## Overview | 概述

`superai-image-studio` separates creative orchestration from upstream network execution:

- **Pluggable Request-Shaping Adapters**: 5 declarative channel adapters normalize `txt2img`, `img2img`, and `mask_edit` payloads with capability checks and exact pixel calculations (including 4K square pixel-budget capping) — without making any external HTTP calls.
- **Infinite Node-Graph Canvas**: Manage `image`, `prompt`, `annotation`, `config`, `layer`, and `file` nodes with directed edges, DFS cycle prevention, topological execution order, and safe file-extension filtering.
- **Prompt Template Library**: Search, favorite, and interpolate built-in bilingual prompt templates across product, poster, illustration, editorial, and UI-mockup categories.
- **Ecommerce Product-Set Planner**: Produce 3–8 hero-anchored product shots (hero main, feature callout, lifestyle scene, detail macro, scale view, packaging flat-lay) for visual consistency.
- **Canvas Skill Pipeline**: Pure-stdlib skills for `prompt_polish`, `reverse_prompt`, `layer_split`, `content_extract`, and declarative `skill.config` manifest validation with secret redaction.

`superai-image-studio` 将创作编排与上游网络调用解耦：

- **可插拔请求塑形适配器**：内置 5 类声明式协议适配器，规范化 `txt2img`、`img2img` 与 `mask_edit` 请求负载，按能力校验遮罩支持并计算精确像素尺寸（方图 4K 上限为 `2880x2880`），不发起任何外部网络请求。
- **无限节点画布**：支持 `image`、`prompt`、`annotation`、`config`、`layer`、`file` 六类节点与有向边连接，内置环路检测、拓扑执行排序及文件后缀安全校验。
- **双语提示词模板库**：内置商品、海报、插画、材质与界面展示类模板，支持搜索、收藏与 `{{slot}}` 变量替换。
- **电商套图规划器**：以主图为一致性锚点生成 3–8 张成套商业拍摄与排版计划。
- **画布技能流水线**：提供提示词润色、结构化提示词反推、图层拆分、内容抽取与声明式技能配置校验（密钥自动脱敏）。

---

## Architecture | 架构设计

```mermaid
flowchart LR
    A["Prompt & Templates"] --> B["Multi-Channel Adapter Shaper"]
    A --> C["Infinite Node-Graph Canvas (DAG)"]
    C --> D["Annotation Cards & Layer Split"]
    C --> E["Canvas Skill Pipeline"]
    B --> F["Shaped Payloads & Job Lineage"]
    E --> F
    G["Ecommerce Set Planner"] --> F
```

---

## MCP Tools | MCP 工具清单

| Tool Name | Purpose (EN) | 功能说明 (中文) |
| --- | --- | --- |
| `studio_shape_request` | Shape a single or multi-model comparison payload via channel adapters | 按目标渠道适配器塑形单次或多模型对比请求负载 |
| `canvas_manage` | Add canvas nodes, connect DAG edges with cycle guard, or inspect order | 新增画布节点、连接有向边（带环路拦截）或获取拓扑排序 |
| `templates_browse` | Search, favorite, or render bilingual prompt templates with slots | 搜索、收藏或代入变量渲染双语提示词模板 |
| `ecommerce_plan` | Generate a hero-anchored 3–8 shot ecommerce product-set plan | 生成以主图为锚点的 3–8 张电商套图计划 |
| `canvas_skill_run` | Run `prompt_polish`, `reverse_prompt`, `layer_split`, `content_extract`, or `validate_manifest` | 执行画布技能流水线或校验声明式技能配置 |
| `studio_state` | Inspect adapter catalog, pixel matrix, canvas snapshot, and job lineage | 查看渠道目录、像素矩阵、画布快照与任务血缘链 |

---

## UI Notes | 自包含界面说明

`ui/index.html` is a zero-dependency, single-file workbench adhering to the **SuperAI Minimalist B&W** aesthetic (`#FFFFFF` background, `#F9FAFB` surface, `#E5E7EB` borders, `#0F172A` primary ink/CTA, `#16A34A` metric accent):

- **Left Column**: Adapter selector, mode/aspect/tier sizing controls, live prompt input, and searchable template library.
- **Center Column**: Switchable **Infinite Node-Graph Canvas** (draggable nodes, live SVG bezier edges, zoom controls, annotation cards, quick layer split) and **Ecommerce Set Mode** planner.
- **Right Column**: Live metrics, selected node inspector, interactive canvas skill buttons, and shaped payload JSON preview.

Zero external scripts, stylesheets, iframes, fonts, or runtime dynamic code evaluation are used.

---

## CLI & API Examples | 命令行与 API 示例

```text
python -m src.superai_image_studio --list-tools

python -m src.superai_image_studio --state-file ./studio.json --tool studio_shape_request --args '{"channel_id":"standard-image-v1","prompt":"Minimalist ceramic kettle on stone counter","aspect_ratio":"16:9","tier":"2K"}'

python -m src.superai_image_studio --state-file ./studio.json --tool ecommerce_plan --args '{"product_name":"Ceramic Kettle","shot_count":6,"aspect_ratio":"1:1","tier":"2K"}'
```

```python
from src.superai_image_studio import ImageStudioEngine

studio = ImageStudioEngine()
job = studio.shape_request("standard-image-v1", "Matte glass bottle on travertine", aspect_ratio="16:9", tier="2K")
plan = studio.plan_ecommerce_set("Matte Glass Bottle", shot_count=5)
polished = studio.run_skill("prompt_polish", params={"prompt": "studio bottle 8k masterpiece"})
print(job["size_spec"], plan["shot_count"], polished["result"]["removed_buzzwords"])
```

---

## Verification | 测试与安全审计

```text
python -m pytest -q
```

---

## License | 开源协议

Released under the [MIT License](LICENSE).  
Copyright (c) 2026 SuperAI Open-Source Community.
