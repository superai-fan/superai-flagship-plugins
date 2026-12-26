# SuperAI Context Meter / SuperAI 上下文计量器

[SuperAI Registry](https://superai.fan) · [Plugin Page](https://superai.fan/plugins/superai-context-meter) · [GitHub](https://github.com/superai-fan)

> Zero-dependency pure Python 3.12 stdlib engine for agent context composition breakdown, turn-by-turn token evolution tracking, USD cost estimation, cache-hit accounting, and automated bloat detection with a self-contained dashboard UI.
>
> 零依赖纯 Python 3.12 标准库上下文计量引擎，提供多维度 Token 构成拆解、逐轮演化曲线、美元成本与缓存命中估算、自动化膨胀检测与剪枝建议，以及独立零外链可交互仪表盘界面。

## Overview / 概览

`superai-context-meter` helps developers and agent runtimes understand exactly what occupies the context window, how it grows across turns, how much it costs, and which items should be pruned or compacted before quality degrades.

`superai-context-meter` 帮助开发者与智能体运行时精确洞察上下文窗口的占用构成、逐轮变化趋势、计费成本以及可回收的冗余内容，在上下文退化前提供可执行的剪枝与压缩建议。

## Architecture / 架构

```text
superai-context-meter/
├── superai-plugin.json          # Strict v2 manifest (14 fields)
├── LICENSE                      # MIT License
├── README.md                    # Bilingual documentation
├── src/
│   ├── __init__.py              # Package exports
│   └── superai_context_meter.py # Pure stdlib metering engine, MCP dispatch & CLI
├── ui/
│   └── index.html               # Self-contained token composition & SVG evolution dashboard
└── tests/
    └── test_superai_context_meter.py
```

- **Execution Mode / 执行模式**: `hybrid` (local CLI/library + MCP tool dispatch + standalone UI)
- **Category / 分类**: `用量与计费`
- **Compatibility / 兼容性**: `["superai", "mcp", "dsh"]`
- **Dependencies / 依赖**: None (pure Python 3.12 standard library; zero external UI assets)

## Key Features / 核心功能

- **7-Bucket Token Breakdown / 七维构成拆解**: Splits tokens into `system`, `tool_schemas`, `user`, `assistant`, `tool`, `attachment`, and `cache` with window occupancy, reserved output/headroom budget, and heaviest items ranking.
- **Turn-by-Turn Evolution Curve / 逐轮演化曲线**: Computes cumulative totals, signed per-category deltas, cache-hit rate trajectory, and automatic `compaction`/`prune` drop detection.
- **Cost & Cache Savings Estimator / 成本与缓存估算**: Neutral built-in pricing profiles (`superai-mini`, `superai-standard`, `superai-pro`, `superai-reasoning`) plus custom per-1M USD rate cards and peak-hour multiplier support.
- **Bloat Detector & Pruning Advice / 膨胀检测与剪枝建议**: Flags oversized tool outputs, duplicate blocks (SHA-256 prefix matching), stale unpinned tool traces, heavy tool schemas, attachment pressure, high window occupancy, and low cache-hit rates with projected token savings and a `0-100` health score.
- **CJK-Aware Token Heuristic / 中英文混合估算**: Deterministically estimates ASCII, code punctuation, CJK characters, JSON schemas, image patch dimensions, and file byte sizes. Honor exact provider-reported `tokens` whenever supplied.

## MCP Tools / 工具列表

| Tool | Description (EN) | 说明 (中文) |
| --- | --- | --- |
| `meter_breakdown` | Compute 7-bucket composition, shares, occupancy, and top heaviest items. | 计算七维 Token 构成、占比、窗口占用率与最大项排行。 |
| `meter_evolution` | Build step/turn evolution curve with signed deltas and compaction events. | 生成逐轮/逐步演化曲线、有符号增量及压缩事件检测。 |
| `meter_estimate_cost` | Estimate USD cost and cache savings from profiles or custom rate cards. | 根据内置档位或自定义费率卡估算美元成本与缓存节省。 |
| `meter_detect_bloat` | Detect bloat patterns and generate prioritized pruning advice. | 检测膨胀模式并输出按优先级排序的剪枝建议与预计节省。 |
| `meter_report` | Generate integrated report combining breakdown, evolution, cost, and bloat. | 输出融合构成、演化、成本与膨胀诊断的综合报告。 |
| `meter_list_profiles` | List built-in neutral context window and per-1M USD pricing profiles. | 列出内置上下文窗口与每百万 Token 费率档位。 |

## CLI & Python Usage / 命令行与调用示例

### List tools / 列出工具

```bash
python -m src.superai_context_meter --list-tools
```

### Estimate cost / 估算成本

```bash
python -m src.superai_context_meter --tool meter_estimate_cost --args '{"model":"superai-standard","is_peak":true,"input_tokens":12000,"cache_read_tokens":48000,"output_tokens":3500}'
```

### Generate full report / 生成完整报告

```bash
python -m src.superai_context_meter --tool meter_report --args '{"model":"superai-pro","system_prompt":"Be concise.","cache_read_tokens":1200,"messages":[{"role":"user","content":"Analyze logs"},{"role":"tool","tool":"log_search","tokens":2400},{"role":"assistant","content":"Found 2 warnings."}]}'
```

### Python API

```python
from src import handle_tool

report = handle_tool(
    "meter_report",
    {
        "model": "superai-standard",
        "system_prompt": "Follow engineering best practices.",
        "messages": [
            {"role": "user", "content": "Inspect test coverage"},
            {"role": "assistant", "content": "All unit checks passed."},
        ],
    },
)
print(report["summary"])
```

## UI Dashboard Notes / 界面说明

Open `ui/index.html` directly in any modern browser — no server or build step required. Features include:

- SuperAI minimalist black-and-white palette (`#FFFFFF` background, `#F9FAFB` surface, `#E5E7EB` border, `#0F172A` primary ink/CTA, `#16A34A` metric accent).
- Zero external scripts, stylesheets, fonts, frames, or runtime code evaluation.
- Stacked token composition bar with reserved output mask and per-bucket legend.
- Interactive SVG evolution chart with `Total` / `Delta` toggle, hover tooltip, and click-to-pin turn inspection.
- Bloat alerts list, cost breakdown table, pricing profile / peak-hour switchers, and **Load Report JSON** dialog to inspect real CLI output offline.

## Security & Zero-Trust / 安全与零信任

- Zero network imports, zero dynamic execution, zero subprocess or filesystem side effects.
- Verified with strict zero-trust static auditing (`RED=0`).

## License / 许可证

Released under the [MIT License](LICENSE). Copyright (c) 2026 SuperAI Open-Source Community.
