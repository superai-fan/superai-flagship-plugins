# SuperAI Hierarchical Context Engine (`superai-billion-context`)

**Homepage:** <https://superai.fan/plugins/superai-billion-context> · **Community:** <https://superai.fan> · **Source:** <https://github.com/superai-fan> · **License:** MIT

A zero-dependency, pure Python 3.12 standard-library plugin that provides training-free **hierarchical incremental context compression** for long-lived AI agent sessions.

一个零外部依赖、基于纯 Python 3.12 标准库实现的免训练**分层增量上下文压缩**引擎，专为长周期 AI 智能体会话设计。

---

## Overview | 概述

Long-running agent sessions accumulate tool outputs, diagnostics, and intermediate turns until they overflow the model context window. One-shot lossy compaction repeatedly re-summarizes history, causing geometric information decay and cache churn.

`superai-billion-context` organizes conversation history into an **append-only, multi-generational summary layout**:

- **Recent turns** stay verbatim inside a protected working window.
- **Older consumed spans** are folded incrementally once into **Tier-1** summary blocks.
- **Summary blocks** recursively roll up into **Tier-2** and **Tier-3** blocks with full transitive reference lineage.
- **Pinned turns**, system prompts, and the initial user anchor are shielded from folding and emergency excerpting.
- **Reversible recall** lets callers preview or restore verbatim source turns for any block on demand.
- **Deterministic replay** reconstructs every step of the session event ledger for auditing and verification.

长周期会话会不断累积工具输出、日志诊断与中间轮次，最终触及模型上下文窗口上限。传统的一次性有损摘要会在多轮后对早期信息造成几何级衰减。

`superai-billion-context` 采用**仅追加、多代分层的摘要布局**：

- **近期工作区**：最近若干轮对话及最低令牌下限保持原文可见。
- **增量一级折叠（Tier-1）**：仅对已消费、未受保护的新增区间执行单次折叠，避免反复再摘要。
- **分层滚动晋升（Tier-2 / Tier-3）**：当低层摘要块累积超过阈值时，旧块自动汇总晋升至更高层级，并保留完整的传递性来源引用谱系。
- **固定轮次与保护区**：显式固定的轮次（Pinned）、系统提示词与首条用户意图锚点始终受保护，不被折叠或紧急截断。
- **可逆展开与全文检索**：支持 `preview`（无损只读预览）、`inline`（逐级恢复）和 `recursive`（递归还原原文）三种模式，并可跨活跃视图与归档历史进行关键词检索。
- **确定性回放**：基于仅追加事件账本重放任意历史时刻，验证令牌演化曲线与压缩比。

---

## Architecture | 架构设计

```mermaid
flowchart LR
    A["Incoming Turns"] --> B["Assign Stable Refs (m00001...)"]
    B --> C["Protection Filter (Pinned / System / Anchor / Recent)"]
    C --> D["Growth-Gated Tier-1 Folding"]
    D --> E["Hierarchical Rollup (T1 -> T2 -> T3)"]
    E --> F["Budget Guard & Emergency Excerpt"]
    F --> G["Rendered View + Metrics + Replay Ledger"]
```

### Key Features | 核心特性

| Feature | English | 中文说明 |
| --- | --- | --- |
| **CJK-Aware Token Estimator** | Deterministic estimation combining CJK character weighting and ASCII/word heuristics | 支持中英文混合文本的确定性令牌估算 |
| **Multi-Tier Rolling Summaries** | Tier-1 -> Tier-2 -> Tier-3 compaction preserving `direct_refs` and transitive `effective_refs` | 三级滚动摘要块，完整保留直接与传递来源引用 |
| **Protection Zones** | Protects pinned turns, system role, first user anchor, and recent working window | 多重保护区：固定轮次、系统消息、首条用户锚点与近期窗口 |
| **Growth-Gated Folding** | Defers compression until new tokens meet the growth gate or budget is exceeded | 增速门控触发，仅在新增体量达标或超预算时执行折叠 |
| **Emergency Excerpting** | Trims only oldest non-pinned unprotected turns if a tight budget still overflows | 预算极紧时仅裁切最老未固定轮次，绝不删除固定消息 |
| **Reversible Expansion** | `preview`, `inline`, and `recursive` recall modes backed by the full message archive | 支持预览、逐级展开与递归还原三种可逆召回模式 |
| **Metrics & Replay** | Tracks compression ratio, savings %, composition, tier stats, and deterministic event replay | 输出压缩比、节省率、构成分布、层级统计与确定性事件回放 |

---

## MCP Tools | MCP 工具清单

| Tool Name | Purpose (EN) | 功能说明 (中文) |
| --- | --- | --- |
| `context_ingest` | Append turns, assign stable refs, and optionally enforce budget | 写入一条或多条对话轮次，分配稳定引用并可选自动预算约束 |
| `context_compress` | Run growth-gated hierarchical compression or dry-run estimate | 执行分层增量压缩、预算强制约束或干跑预估 |
| `context_pin` | Pin or unpin message reference IDs | 固定或取消固定指定消息引用，保护其不被折叠或裁切 |
| `context_expand` | Expand or preview a summary block (`inline`, `preview`, `recursive`) | 按需预览或展开摘要块，召回原始逐字内容 |
| `context_search` | Keyword search across summaries, visible turns, and folded archive | 跨多级摘要、可见轮次与已折叠归档执行关键词检索 |
| `context_metrics` | Inspect token composition, compression ratio, tier distribution, or replay | 查看令牌构成、压缩比、层级分布、渲染视图与事件回放 |

---

## Compatibility & Mode | 兼容性与运行模式

- **Category / 分类:** `会话与消息`
- **Execution Mode / 执行模式:** `hybrid` (in-process Python library, MCP tool handler, and stateful CLI)
- **Compatibility / 兼容协议:** `["superai", "mcp", "dsh"]`
- **Zero-Trust Verified:** Pure Python 3.12 stdlib, zero network calls, zero subprocesses, zero external packages.

---

## CLI & API Examples | 命令行与 API 示例

### List available tools | 查看工具列表

```text
python -m src.superai_billion_context --list-tools
```

### Stateful multi-step CLI workflow | 带状态文件的多步 CLI 调用

```text
python -m src.superai_billion_context --state-file ./session.json --tool context_ingest --args '{"session_id":"demo","token_budget":300,"turns":[{"role":"user","content":"Keep this requirement pinned.","pinned":true},{"role":"tool","content":"Verbose diagnostic output repeated for inspection. Error code 503 on worker module."}]}'

python -m src.superai_billion_context --state-file ./session.json --tool context_compress --args '{"session_id":"demo","token_budget":220,"force":true}'

python -m src.superai_billion_context --state-file ./session.json --tool context_metrics --args '{"session_id":"demo","include_replay":true}'
```

### Python API | Python 调用示例

```python
from src.superai_billion_context import ContextEngine

engine = ContextEngine(session_id="alpha", token_budget=600, recent_turns_keep=2, recent_token_floor=40)
engine.ingest_turn("system", "Always enforce strict input validation.", pinned=True)
engine.ingest_turn("user", "Investigate database timeout spikes.")
for i in range(8):
    engine.ingest_turn("tool", f"Batch {i}: scanned log segment; error timeout at service/pool.py:{100 + i}.")
report = engine.compress(force=True)
metrics = engine.metrics()
replay = engine.replay()
print(report["budget_satisfied"], metrics["overall_compression_ratio"], replay["matches_live_active_tokens"])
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
