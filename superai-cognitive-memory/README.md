# SuperAI Cognitive Memory | SuperAI 认知记忆图谱

Deterministic long-term cognitive memory graph for AI agents with layered write gates, six-element knowledge cards, verification state propagation, knowledge flywheel consolidation, recursive reflection, and budget-packed recall.

基于确定性规则的 AI 智能体长期认知记忆图谱引擎，内置分层写入闸门、六要素知识卡片、验证态流转与依赖传播、知识飞轮固化、递归反思与预算装包召回。

- **Plugin ID**: `superai-cognitive-memory`
- **Category**: `记忆` (Memory)
- **Mode**: `hybrid` (`superai`, `mcp`, `dsh`)
- **Homepage**: https://superai.fan/plugins/superai-cognitive-memory
- **License**: MIT — Copyright (c) 2026 SuperAI Open-Source Community
- **Dependencies**: Zero third-party Python dependencies (pure Python 3.12 stdlib, zero network calls)

---

## Architecture | 架构总览

```text
Caller / Agent / MCP Host
        │
        ▼
  handle_tool() / CLI (--list-tools, --tool, --args)
        │
        ├── Layered Write Gate (contextual -> knowledge -> structural -> self/anchor)
        │     └── Anti-self-certification (author cannot approve its own write)
        ├── Markdown Cognitive Graph (frontmatter + 6-element card + typed edges)
        ├── Verification State Machine (unverified/verified/doubted/rechecking/expired)
        │     └── Cycle-safe BFS doubt propagation across depends_on edges
        ├── Condition-Aware Recall (Bilingual BM25 + RRF + temporal & negative routing)
        ├── Knowledge Flywheel (grounding ratio + condition separation -> promotion)
        └── Recursive Reflection (1-3 pass gap dynamics d2D/dt2, blindspots, integrity)
```

## Core Features | 核心能力

1. **Layered Write Gates | 分层写入闸门**:
   - Tier 0 (`contextual`, `goals`, `unresolved`, `rejected`): direct write allowed.
   - Tier 1 (`knowledge`): requires `reflect` review under `enforce` mode.
   - Tier 2 (`structural`): requires `reflect` + `verify` reviews.
   - Tier 3 (`self`, `anchor`): requires `reflect` + `verify` + `human` reviews and is protected from silent forgetting.
   - Rejects self-certification (`E_SELF_CERTIFY`) when the author appears in `reviewers`.
2. **Six-Element Markdown Cards | 六要素 Markdown 知识卡片**:
   - Structured frontmatter (SHA-256 `content_hash`, version, timestamps, lineage, verification state) plus `# Title` and sections for Effective Condition, Sub-functions, Execution, Verification Method, Non-applicable Condition, and Body.
   - Safe path validation blocks traversal outside `store_dir`.
3. **Verification State & Doubt Propagation | 验证态流转与依赖传播**:
   - Updating content or marking a dependency `doubted`/`expired` runs bounded cycle-safe BFS propagation marking downstream dependents as `doubted`.
4. **Condition-Aware Recall | 条件感知预算装包召回**:
   - Bilingual tokenizer (ASCII + CJK bigrams/unigrams), Okapi BM25 fused with tag/condition overlap via Reciprocal Rank Fusion (RRF), temporal validity (`DEFER`/`REJECT`), negative-condition rejection (`REJECT`), honest `BLINDSPOT` recording, and greedy `budget_tokens` packing.
5. **Knowledge Flywheel | 知识飞轮**:
   - Deterministically measures character/token grounding against source text, checks negative-condition presence and separation, and promotes accepted candidates to `knowledge` when `apply=true`.
6. **Recursive Reflection & Self-Cognition | 递归反思与自我认知**:
   - Computes first/second-order information gap dynamics (`dD/dt`, `d2D/dt2`, posture: `approaching`/`stable`/`avoiding`), calibration honesty (`insufficient_data` below 5 traces), blindspot map, dangling dependencies, contradiction edges, and protected self/anchor integrity checks across 1–3 passes.

## MCP Tool Surface | 工具列表

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `memory_write` | Write/update a six-element card with layered write gate & Markdown persistence | 写入或更新六要素认知节点（含分层闸门与 Markdown 持久化） |
| `memory_link` | Create/update typed directed edge (`depends_on`, `derives`, `supports`, `contradicts`, `refines`, `supersedes`, `relates_to`) | 创建或更新有向语义关系边 |
| `memory_recall` | Condition-aware BM25 + RRF recall with temporal checks and token budget packing | 条件感知的 BM25 + RRF 召回与预算装包 |
| `memory_flywheel` | Deterministic grounding & condition-separation consolidation into `knowledge` | 确定性知识飞轮校验与晋升固化 |
| `memory_reflect` | 1–3 pass recursive reflection covering dynamics, calibration, blindspots, integrity | 1–3 轮递归元认知反思与一致性审计 |
| `memory_graph` | Graph snapshot, Markdown export, verification transition, or protected explicit forget | 图谱快照、Markdown 导出、验证态流转与受保护显式遗忘 |

## CLI & Python Usage | 命令行与调用示例

```bash
# List MCP tool specifications
python -m src.superai_cognitive_memory --list-tools

# Write a tier-0 contextual node
python -m src.superai_cognitive_memory --tool memory_write \
  --args '{"node_id":"ctx-01","title":"Release Note","content":"Team ships every Wednesday.","effective_condition":"release schedule","non_applicable_condition":"incident freeze"}'

# Run recall with budget packing
python -m src.superai_cognitive_memory --tool memory_recall \
  --args '{"query":"release schedule","budget_tokens":400}'

# Run recursive reflection
python -m src.superai_cognitive_memory --tool memory_reflect --args '{"depth":3}'
```

```python
from src.superai_cognitive_memory import CognitiveMemoryGraph, handle_tool

graph = CognitiveMemoryGraph(store_dir="./memory_store")
graph.write_node(
    node_id="kn-01",
    title="Release Window",
    layer="knowledge",
    content="Weekly release window runs every Wednesday. Avoid Friday changes.",
    effective_condition="release window",
    non_applicable_condition="Friday changes",
    reviewers=["reflect"],
)
print(graph.recall("release window"))
```

## Interactive UI Panel | 交互式可视化面板

Open [ui/index.html](ui/index.html) directly in any modern browser. It is a single self-contained HTML+CSS+JS file with zero external scripts, fonts, CDNs, or network calls. Features include:
- Minimalist B&W high-contrast layout with `#16A34A` verified metric accent.
- Bilingual `EN / 中文` interface switch.
- Interactive SVG Cognitive Graph topology with layer filters and live search.
- Inspector (six-element card + Markdown preview + Verify / Doubt-Propagate / Protect actions), Write Gate simulator, Knowledge Flywheel runner, and Recursive Reflection sparkline panel.

## Verification | 测试与安全

```bash
python -m pytest -q
```

This repository is part of the SuperAI Open-Source Community (https://superai.fan | https://github.com/superai-fan) and is licensed under the MIT License.
