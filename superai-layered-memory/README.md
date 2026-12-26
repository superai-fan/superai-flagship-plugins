# SuperAI Layered Memory · SuperAI 分层记忆

[![License: MIT](https://superai.fan)](https://superai.fan/plugins/superai-layered-memory)

Zero-dependency layered memory and composable context view engine implemented in pure Python 3.12 standard library.

零依赖分层记忆与可组合上下文视图引擎，基于纯 Python 3.12 标准库实现，无外部依赖、无网络请求。

---

## Overview / 概述

**English**  
`superai-layered-memory` solves context bloat and cross-session amnesia by separating agent memory into four explicit layers—**Working**, **Episodic**, **Semantic**, and **Procedural**—and composing immutable, budget-bounded **Context Views** for every turn using deterministic strategies. It also includes typed entity-link traversal, optimistic revision fencing, automatic secret redaction, optional atomic JSON snapshot persistence, and a self-evolving procedural skill loop with deterministic backtest gating.

**中文**  
`superai-layered-memory` 通过将智能体记忆划分为 **工作（working）**、**情景（episodic）**、**语义（semantic）** 与 **程序（procedural）** 四个清晰层级，解决长会话上下文膨胀与跨会话遗忘问题。每轮对话均通过确定性策略编排生成不可变、带字符预算上限与 SHA-256 摘要的 **上下文视图（Context View）**；同时内置实体关系链接检索、乐观锁版本校验（revision fencing）、敏感信息自动脱敏、可选原子 JSON 快照持久化，以及基于回测门禁的技能自进化流程。

---

## Architecture / 架构

```mermaid
flowchart LR
    W["Working Memory\n工作记忆 (Resident)"] --> S["Strategy Engine\n策略编排器"]
    E["Episodic Memory\n情景记忆 (On-Demand)"] --> S
    M["Semantic Memory\n语义记忆 (On-Demand)"] --> S
    P["Procedural Skills\n程序记忆/技能"] --> S
    X["Extensions\nauto_capture / budget_cap"] --> S
    S --> V["Immutable Context View\n不可变视图 + SHA-256 Digest"]
    V --> R["Routes & Action Offers\n检索路由 / 写入动作"]
    P --> EV["Skill Review -> Draft -> Backtest -> Adopt\n技能复盘 / 草稿 / 回测 / 采纳"]
```

### Memory Layers / 记忆层级

| Layer | Chinese | Role | Default Reach |
|---|---|---|---|
| `working` | 工作记忆 | Preferences, active agreements, immediate turn facts | Resident in view projection |
| `episodic` | 情景记忆 | Chronological session events, decisions, handoffs | Searched on demand |
| `semantic` | 语义记忆 | Durable knowledge, project docs, entity relationships | Searched on demand |
| `procedural` | 程序记忆 | Versioned workflows, checklists, self-evolving skills | On demand + backtest gated |

### Composition Strategies / 编排策略

- **`layered`** (default): Keeps `working` resident; exposes `episodic`, `semantic`, and `procedural` via on-demand recall routes and write offers.
- **`general`**: Distributes the shared character budget across all four layers as resident fragments.
- **`light_context`**: Applies a strict compact ceiling (<= 900 chars, <= 2 routes) prioritizing high-importance working entries.
- **`scoped`**: Accepts explicit ordered `selected_layers` and an optional `writable_layers` subset.

Extension slots:
- `budget_cap`: Tightens `max_projection_characters` within the host ceiling.
- `auto_capture`: Attaches in-turn guidance for capturing durable facts and workflows.

---

## Key Features / 核心特性

- **Deterministic Immutable Views**: Every composed view carries a canonical SHA-256 `digest`, pinned `source_revisions`, `budget_usage`, and structured `diagnostics`.
- **Mixed EN/CJK Search & Entity Links**: Pure-stdlib tokenizer (ASCII words + CJK bigrams) with layer weighting, title/tag/entity boosts, and typed link expansion (`supports`, `derived_from`, `relates_to`, `supersedes`, `contradicts`, `uses_skill`).
- **Revision Fencing & Atomic Persistence**: Optional `expected_revision` guards mutations; optional `--store` snapshot file writes atomically via temp-file swap.
- **Secret Redaction**: Scrubs likely key/token/password assignments before storing entries, links, review excerpts, or skill drafts.
- **Self-Evolving Skill Loop**: Scans conversation turns for corrections, failures, and reusable procedures; drafts updated skill instructions; runs deterministic `must_include` / `must_avoid` backtests; blocks regression unless explicitly overridden.
- **Zero-Trust Ready**: Zero network imports, zero dynamic code execution, zero external UI assets.

---

## MCP Tools / 工具清单

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `layered_memory_store` | Put, update, archive, or delete entries across layers with redaction & revision fencing | 写入、更新、归档或删除四层记忆条目（含脱敏与版本校验） |
| `layered_memory_recall` | Search entries across layers/spaces with scoring, link expansion, and char limits | 跨层/跨空间检索记忆，支持相关性排序、关联展开与预算截断 |
| `layered_memory_compose_view` | Compose an immutable, digest-verified Context View with strategies & extensions | 使用确定性策略与扩展槽位生成不可变上下文视图 |
| `layered_memory_link` | Create or list typed relationship links between memory entries | 创建或查询记忆条目间的有类型关联边 |
| `layered_memory_skill_evolve` | Review turns, draft versioned skills, run backtests, adopt non-regressing drafts, list skills | 复盘对话线索、起草技能版本、执行回测、门禁采纳与列表查看 |
| `layered_memory_status` | Return layer counts, revisions, spaces, link/skill totals, and recent write receipts | 查询各层计数、版本号、空间分布、关联数、技能数与写入回执 |

---

## CLI & Python Usage / 命令行与 API 示例

### List MCP Tool Spec

```sh
python src/superai_layered_memory.py --list-tools
```

### Store, Recall & Compose View

```sh
python src/superai_layered_memory.py --store state.json --tool layered_memory_store --args '{"layer":"working","title":"Reply Style","content":"Prefer concise technical answers with verified steps.","importance":0.9}'

python src/superai_layered_memory.py --store state.json --tool layered_memory_recall --args '{"query":"concise technical","max_results":5}'

python src/superai_layered_memory.py --store state.json --tool layered_memory_compose_view --args '{"strategy":"layered","extensions":["auto_capture"],"budget":{"max_projection_characters":1200}}'
```

### Python API

```python
from src.superai_layered_memory import LayeredMemoryEngine, handle_tool

engine = LayeredMemoryEngine()
handle_tool("layered_memory_store", {
    "layer": "working",
    "title": "Output Format",
    "content": "Always return valid JSON for machine-readable steps.",
    "importance": 0.95,
}, engine=engine)

view = handle_tool("layered_memory_compose_view", {
    "strategy": "layered",
    "extensions": ["auto_capture", "budget_cap"],
    "budget_cap_chars": 800,
}, engine=engine)
print(view["view_id"], view["digest"])
```

---

## Interactive UI / 交互界面

Open `ui/index.html` directly in any modern browser. It is a single self-contained HTML+CSS+JS console following the SuperAI minimalist monochrome aesthetic (`#FFFFFF` background, `#F9FAFB` surface, `#E5E7EB` borders, `#0F172A` primary ink, `#16A34A` metric accent) with zero external dependencies, CDNs, or network calls.

It provides three interactive workspaces:
1. **Context View Composer**: Switch strategies (`layered`, `general`, `light_context`, `scoped`), toggle extensions (`auto_capture`, `budget_cap`), adjust character budget, and inspect the live projection fragments, routes, action offers, and digest.
2. **Memory Layers**: Filter Working / Episodic / Semantic / Procedural entries, search, add entries (with client-side secret redaction preview), and archive/remove records.
3. **Skill Evolution**: Review conversation turns for correction/failure/procedure signals, edit skill draft instructions, execute deterministic backtests, and adopt non-regressing versions.

---

## License & Links / 许可与链接

- License: [MIT](LICENSE) (`Copyright (c) 2026 SuperAI Open-Source Community`)
- Homepage: https://superai.fan/plugins/superai-layered-memory
- Platform: https://superai.fan
- Repository: https://github.com/superai-fan
