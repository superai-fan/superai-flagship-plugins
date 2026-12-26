# SuperAI Memory Graph · SuperAI 记忆星图

[![License: MIT](https://img.shields.io/badge/license-MIT-0F172A.svg)](LICENSE)
[![Homepage](https://img.shields.io/badge/superai.fan-plugin-16A34A.svg)](https://superai.fan/plugins/superai-memory-graph)

**SuperAI Memory Graph** turns structured Markdown memory archives and daily journals into an interactive constellation map and chronological timeline ribbon. Every operation is strictly **read-only**, offline, and implemented in pure Python 3.12 standard library with zero external dependencies.

**SuperAI 记忆星图** 将结构化的 Markdown 记忆档案与每日日志映射为可交互的星图与时间线星带。全程严格**只读**、离线运行，基于纯 Python 3.12 标准库实现，无任何第三方依赖。

---

## Architecture | 架构概览

```mermaid
flowchart LR
    A["Read-Only Markdown Archive"] --> B["Parser (Chapters & Journals)"]
    B --> C["Typed Linker (chapter / day / ref / similar / bridge)"]
    C --> D["Deterministic FNV-1a Constellation Layout"]
    D --> E["MCP Tool API & CLI (6 Tools)"]
    D --> F["Self-Contained SVG UI (ui/index.html)"]
```

- **Chapter Constellations**: Multi-chapter Markdown memory cards (numbered or CJK headings) split bullet items into stars around a cohesive Chapter 1 anchor core.
- **Chronological Timeline Ribbon**: Single-day journal files (`YYYY-MM-DD.md`) and monthly journal logs (`## YYYY-MM` + `- **MM-DD**:`) form a horizontal timeline ribbon underneath the constellation.
- **Visual Recency (Non-Destructive)**: Older stars gently dim according to a configurable half-life without ever deleting historical context.
- **Rare Shared-Term Bridges**: Uncommon bilingual tokens (CJK 3-4 grams and Latin terms appearing in 2–5 stars) connect distant chapters and journal days for serendipitous recall.

---

## Key Features | 核心特性

| Feature | English | 中文说明 |
| --- | --- | --- |
| Read-Only Safety | Never edits, deletes, or creates archive files; bounded file count & size. | 严格只读扫描，不改动任何档案文件，内置文件数与体积上限。 |
| Deterministic Layout | FNV-1a radial jitter ensures stable star coordinates across rebuilds. | 基于 FNV-1a 确定性扰动，重复构建坐标稳定不跳动。 |
| Typed Edges | `chapter`, `day`, `ref`, `similar`, and rare-term `bridge` links. | 支持章内连线、时间链、跨日引用、二元组相似与稀有词桥接五类关系。 |
| Interactive SVG UI | Zero-dependency monochrome constellation graph, timeline ribbon, date scrubber & excerpt drawer. | 零依赖极简黑白 SVG 星图、可点击时间线星带、日期回放滑块与原文抽屉。 |
| Multi-Format Export | JSON snapshot, Markdown digest, and Mermaid flowchart export. | 支持导出 JSON 快照、Markdown 摘要与 Mermaid 流程图。 |

---

## MCP Tools | 工具列表

| Tool | Description | Required Args |
| --- | --- | --- |
| `graph_build` | Parse a Markdown archive directory, inline documents, or built-in sample data into a full constellation graph. | *(none)* |
| `graph_search` | Full-text keyword search across memory cards and journals with ranked excerpts. | `query` |
| `graph_timeline` | Return the chronological timeline ribbon grouped by month with cross-referenced memory cards. | *(none)* |
| `graph_inspect` | Inspect a star node by ID or title substring, returning full excerpt and all typed neighbor links. | `star_id` |
| `graph_clusters` | Analyze chapter constellations, connected components, isolated stars, rare bridges, and hub nodes. | *(none)* |
| `graph_export` | Export the graph as `json`, `markdown`, or `mermaid`. | *(none)* |

---

## CLI & API Examples | 命令行与调用示例

```bash
# List MCP tool specifications
python -m src.superai_memory_graph --list-tools

# Build the built-in demonstration constellation graph
python -m src.superai_memory_graph --tool graph_build --args '{"use_sample": true}'

# Search across stars and inspect excerpts
python -m src.superai_memory_graph --tool graph_search --args '{"query": "bridges", "use_sample": true}'

# Filter the timeline ribbon by date range
python -m src.superai_memory_graph --tool graph_timeline --args '{"start_date": "2026-09-01", "end_date": "2026-10-31", "use_sample": true}'

# Export a Mermaid diagram summary
python -m src.superai_memory_graph --tool graph_export --args '{"format": "mermaid", "use_sample": true}'
```

```python
from src.superai_memory_graph import handle_tool

graph = handle_tool("graph_build", {"archive_dir": "./my-archive"})
detail = handle_tool("graph_inspect", {"star_id": "s:memory_card#0", "use_sample": True})
```

---

## Interactive UI | 可视化界面

Open `ui/index.html` directly in any modern browser. It requires **no build step, no server, and no internet connection**:

- **Pan & Zoom**: Drag the canvas, scroll to zoom, or use the bottom-left HUD buttons.
- **Hover & Focus**: Hovering any star highlights its connected neighborhood and dims unrelated stars.
- **Timeline Ribbon & Cutoff Scrubber**: Click any journal date card along the bottom ribbon to inspect linked memories, or drag the cutoff slider to illuminate the constellation chronologically.
- **Client-Side JSON Import/Export**: Load your own `graph_build` JSON snapshot via file picker or paste modal, or download the active graph locally.

---

## Compatibility & License | 兼容性与许可

- Compatible with SuperAI, MCP, and `dsh` plugin runtimes (`compat: ["superai", "mcp", "dsh"]`).
- Homepage: [https://superai.fan/plugins/superai-memory-graph](https://superai.fan/plugins/superai-memory-graph)
- Organization: [https://github.com/superai-fan](https://github.com/superai-fan)
- Portal: [https://superai.fan](https://superai.fan)
- Released under the [MIT License](LICENSE) — Copyright (c) 2026 SuperAI Open-Source Community.
