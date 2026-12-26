# SuperAI Plugin Market · SuperAI 插件市场

[![License: MIT](https://img.shields.io/badge/License-MIT-0F172A.svg)](https://superai.fan/plugins/superai-plugin-market)

A clean-room, zero-trust visual plugin marketplace covering all **23 official Chinese categories**, built with pure Python 3.12 stdlib and a self-contained minimalist UI.

面向 SuperAI 生态的零信任可视化插件市场，覆盖全部 **23 个官方中文分类**，后端采用纯 Python 3.12 标准库实现，前端提供零外部依赖的极简黑白可视化界面。

- Homepage / 主页: https://superai.fan/plugins/superai-plugin-market
- Ecosystem / 生态: https://superai.fan
- Community / 社区: https://github.com/superai-fan

## Overview · 概述

SuperAI Plugin Market helps users and agents discover, filter, validate, and manage plugins safely without network imports, external scripts, or unverified mutations. Every lifecycle action (`install`, `update`, `uninstall`, `enable`, `disable`) supports a **dry-run plan** with rollback metadata, host compatibility verdicts, and conflict detection before state changes are committed.

SuperAI 插件市场帮助用户与智能体在零外网依赖、零外部脚本的前提下安全检索、筛选、校验并管理插件。所有生命周期操作（`install`、`update`、`uninstall`、`enable`、`disable`）均默认提供 **Dry-Run 演练计划**，在真正变更状态前完成宿主兼容性判决、冲突检测并生成回滚快照信息。

## Architecture · 架构

```mermaid
flowchart LR
    U["User / Agent (CLI · MCP · UI)"] --> T["TOOL_SPEC & handle_tool"]
    T --> E["PluginMarketEngine"]
    E --> C["23-Category Catalog"]
    E --> S["SemVer 2.0.0 & Channels"]
    E --> H["Host Compatibility Preflight"]
    E --> L["Dry-Run Lifecycle State Machine"]
    E --> G["Plugin Groups (1 Active Theme)"]
```

## Key Features · 核心特性

- **23 Official Chinese Categories / 23 大官方中文分类**: Complete taxonomy index with English display names, total counts, and installed counts.
- **Bilingual Discovery & Filtering / 双语检索与筛选**: Query across IDs, Chinese/English names, summaries, and `intent_tags`; filter by `execution_mode`, compatibility, and installed state; sort by stars, 30-day downloads, update date, or name.
- **SemVer 2.0.0 & Nested Channels / 语义化版本与嵌套通道**: Accurate prerelease ordering (`rc.10 > rc.9`), forwards-only upgrade detection, nested channel sets (`stable`, `beta`, `dev`), and explicit `channel_switch` separation so downgrades are never disguised as updates.
- **Host Compatibility Preflight / 宿主兼容性预检**: Evaluates `*`, `>=`, `<=`, `>`, `<`, `=`, `^`, `~`, and `||` ranges; reports directional mismatches (`belowMin` / `aboveMax`) and leaves malformed declarations as `unknown`.
- **Dry-Run Lifecycle State Machine / 演练式装卸状态机**: Non-mutating plan preview with preconditions, step list, conflict warnings, protected-core guard, confirmation-gated uninstall, and rollback metadata.
- **Plugin Groups / 插件分组**: Create, rename, delete, assign installed members (enforcing at most one active theme from `主题与外观`), and batch-toggle groups.

## MCP Tools · 工具列表

| Tool | Description (EN / 中文) |
| --- | --- |
| `market_list_categories` | List all 23 official Chinese categories with counts / 列出全部 23 个官方中文分类及统计 |
| `market_search_plugins` | Bilingual search & multi-facet filtering / 双语关键词检索与多维筛选 |
| `market_check_updates` | Forwards-only SemVer 2.0.0 update checks / 前向 SemVer 2.0.0 更新检测 |
| `market_check_compatibility` | Host contract, dependency & conflict preflight / 宿主兼容性、依赖与冲突预检 |
| `market_plan_lifecycle` | Dry-run plan or execute lifecycle transitions / 演练预览或执行装卸启停状态迁移 |
| `market_manage_groups` | Group CRUD and batch toggle (1 theme rule) / 分组增删改查与批量开关（单主题互斥） |

## CLI & Python API Examples · 命令行与 API 示例

```bash
# List MCP tool definitions
python -m src.superai_plugin_market --list-tools

# List all 23 official Chinese categories
python -m src.superai_plugin_market --tool market_list_categories --args '{}'

# Search memory plugins compatible with host 1.0.0
python -m src.superai_plugin_market --tool market_search_plugins --args '{"query":"记忆","host_version":"1.0.0"}'

# Check updates on the beta channel
python -m src.superai_plugin_market --tool market_check_updates --args '{"channel":"beta"}'

# Preview a dry-run install plan
python -m src.superai_plugin_market --tool market_plan_lifecycle --args '{"action":"install","plugin_id":"superai-flow-orchestrator","dry_run":true}'
```

```python
from src import PluginMarketEngine

engine = PluginMarketEngine()
cats = engine.list_categories()
plan = engine.plan_lifecycle("install", "superai-flow-orchestrator", dry_run=True)
assert cats["total_categories"] == 23
assert plan["ok"] and plan["dry_run"] and not plan["applied"]
```

## Visual UI · 可视化界面

Open `ui/index.html` directly in any modern browser. The page is 100% self-contained (inline CSS, inline SVG, inline JS) with zero external assets, following the SuperAI minimalist B&W palette (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`):

- Interactive 23-category pills with live counts
- Instant bilingual search and execution mode filter chips
- Host version & release channel switchers for live SemVer compatibility evaluation
- Slide-over preview drawer showing dry-run lifecycle steps, conflict checks, and simulated install/update/toggle/uninstall actions

直接用现代浏览器打开 `ui/index.html` 即可体验完整 23 分类可视化市场。页面采用纯内联 HTML/CSS/SVG/JS，无任何外部资源与 CDN，支持实时筛选、版本通道切换与右侧演练预览抽屉。

## License · 许可证

MIT License — Copyright (c) 2026 SuperAI Open-Source Community. See `LICENSE` for details.
