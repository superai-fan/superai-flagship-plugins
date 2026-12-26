# SuperAI Sheet Office · SuperAI 协同表格办公

A clean-room, pure Python 3.12 stdlib collaborative spreadsheet and document workbook engine featuring a safe recursive-descent A1 formula evaluator, isolated draft worktrees, cell-level semantic diffs, anchored review comments, and CSV/JSON/Markdown exports.

基于纯 Python 3.12 标准库的协同电子表格与文档工作簿引擎，内置零动态执行风险的 A1 公式递归下降求值器、隔离草稿工作树、单元格级语义差异对比、锚定审阅批注流及 CSV/JSON/Markdown 导出能力。

- Homepage / 主页: https://superai.fan/plugins/superai-sheet-office
- Ecosystem / 生态: https://superai.fan
- Community / 社区: https://github.com/superai-fan

## Overview · 概述

Agents edit spreadsheets and structured reports inside **isolated draft worktrees** instead of mutating the trunk workbook directly. Every formula runs through a strict recursive-descent parser (no dynamic code execution), and every worktree can be semantically diffed, reviewed with cell-anchored comments, approved/merged, or discarded.

智能体在**隔离草稿工作树**中编辑表格与文档，不会直接覆盖主线版本。所有公式均通过严格递归下降解析器安全求值，并支持语义差异对比、单元格批注审阅、显式批准合入或安全丢弃。

## Architecture · 架构

```mermaid
flowchart LR
    U["User / Agent (CLI · MCP · UI)"] --> T["TOOL_SPEC & handle_tool"]
    T --> E["SheetOfficeEngine"]
    E --> F["Safe A1 Formula Parser"]
    E --> W["Worktree Snapshots (draft/ready/merged/discarded)"]
    E --> D["Semantic Cell Diff Engine"]
    E --> R["Review Comments & Exporters"]
```

## Key Features · 核心特性

- **Safe A1 Formula Evaluator / 零风险 A1 公式引擎**: Supports `SUM`, `AVG`, `AVERAGE`, `MIN`, `MAX`, `COUNT`, `COUNTA`, `IF`, `ROUND`, `ABS`, `CONCAT`, arithmetic, comparisons, ranges (`B2:B5`), cross-sheet refs (`Budget!B6`), and cycle/divide-by-zero detection (`#CYCLE!`, `#DIV/0!`, `#NAME?`, `#REF!`).
- **Floating Worktree Lifecycle / 隔离工作树生命周期**: `draft` → `ready` → `merged` / `discarded`, plus `reopen` back to `draft`. Merging and discarding require explicit `confirm=true`.
- **Semantic Cell Diff / 单元格级语义差异**: Reports `added`, `modified`, and `removed` cells with before/after raw expressions and evaluated values.
- **Anchored Review Comments / 单元格锚定审阅批注**: Add, list, and resolve comments bound to specific `Sheet!Cell` references with severity (`info`, `warning`, `blocker`).
- **Clean Exports / 安全导出**: Export evaluated sheets to `csv`, `json`, or `markdown`.

## MCP Tools · 工具列表

| Tool | Description (EN / 中文) |
| --- | --- |
| `office_inspect_workbook` | Inspect evaluated sheets, formulas, docs & worktrees / 检查工作簿内容、公式结果与工作树状态 |
| `office_eval_formula` | Safely evaluate A1 formulas without dynamic exec / 安全求值 A1 公式表达式 |
| `office_manage_worktree` | Create, ready, reopen, merge, discard or list worktrees / 管理隔离草稿工作树生命周期 |
| `office_edit_cells` | Edit cells in a draft worktree and recalculate / 在草稿工作树中写入单元格并重算 |
| `office_diff_worktree` | Compute cell-level diffs against trunk or worktree / 计算单元格级语义差异 |
| `office_review_and_export` | Manage review comments or export CSV/JSON/Markdown / 管理审阅批注与导出表格 |

## CLI & Python API Examples · 命令行与 API 示例

```bash
python -m src.superai_sheet_office --list-tools
python -m src.superai_sheet_office --tool office_eval_formula --args '{"formula":"=SUM(B2:B5)","sheet":"Budget"}'
python -m src.superai_sheet_office --tool office_diff_worktree --args '{"worktree_id":"wt-001"}'
python -m src.superai_sheet_office --tool office_review_and_export --args '{"action":"export","format":"markdown","sheet":"Summary"}'
```

```python
from src import SheetOfficeEngine

engine = SheetOfficeEngine()
res = engine.evaluate_formula("=SUM(B2:B5)", sheet="Budget")
assert res["ok"] and res["value"] == 22500
```

## Visual UI · 可视化界面

Open `ui/index.html` directly in a browser. The self-contained minimalist B&W interface (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`) provides:

- Live editable spreadsheet grid & `fx` formula bar with in-browser safe A1 formula recalculation
- Sheet/Doc unit switcher (`Budget`, `Summary`, `WeeklyBrief`)
- **View / Compare** toggle highlighting added, modified, and removed cells against trunk
- Session-end review panel with diff jump links, cell-anchored comments, Approve/Merge, Discard, and CSV/Markdown copy

## License · 许可证

MIT License — Copyright (c) 2026 SuperAI Open-Source Community. See `LICENSE`.
