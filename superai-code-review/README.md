# SuperAI Code Review / SuperAI 代码评审引擎

> Independent multi-lens code review with unified diff parsing, scope selection, P0–P3 severity triage, finding deduplication, and bilingual EN/ZH Markdown reports.
>
> 独立多视角代码评审引擎：支持 Unified Diff 解析、Hunk 行号映射、灵活范围选择、P0–P3 分级去重以及中英文双语 Markdown 报告渲染。

- **Plugin ID**: `superai-code-review`
- **Category**: `Git 与代码评审`
- **Execution Mode**: `hybrid`
- **Compatibility**: `superai`, `mcp`, `dsh`
- **License**: MIT ([LICENSE](LICENSE))
- **Homepage**: <https://superai.fan/plugins/superai-code-review>
- **Registry**: <https://superai.fan>
- **Community**: <https://github.com/superai-fan>

---

## Architecture / 架构

```mermaid
flowchart LR
  Scope["Scope Selector (staged/branch/PR/commit)"] --> Diff["Unified Diff Parser"]
  Diff --> Hunks["Hunk Line Mapper"]
  Hunks --> Lenses["Multi-Lens Reviewer (security/logic/perf/style/tests)"]
  Lenses --> Dedupe["Finding Deduplication & P0-P3 Triage"]
  Dedupe --> Report["Bilingual EN/ZH Markdown Report"]
  Dedupe --> UI["ui/index.html Review Panel"]
```

---

## Key Features / 核心能力

1. **Flexible Scope Selection / 灵活范围选择**
   - Supports `staged`, `worktree`, `branch`, `pr`, `commit`, and `custom` modes with safe ref validation (rejects option injection, whitespace, and control characters).
2. **Unified Diff Parser & Hunk Line-Mapper / Diff 解析与行号映射**
   - Parses multi-file unified diffs, tracks added/removed/context lines with exact `(old_line, new_line)` coordinates, handles new/deleted/binary file headers, and summarizes change stats.
3. **5-Lens Independent Review Engine / 五视角独立评审引擎**
   - `security`: weak hash algorithms, disabled TLS verification, hardcoded credential-like assignments, SQL string formatting, overly permissive file modes.
   - `logic`: mutable default arguments, bare exception handlers, `== None` / `!= None` comparisons, duplicate branches.
   - `perf`: nested loop heuristics, repeated regex compilation inside loops, unbounded reads, blocking sleeps in loops.
   - `style`: lines exceeding 120 chars, trailing whitespace, debug print leftovers, newly added TODO/FIXME markers.
   - `tests`: production changes without matching test updates, skipped test decorators, assertion-free test stubs.
4. **Deduplication & P0–P3 Triage / 去重与缺陷分级**
   - Merges findings from multiple reviewer passes by `(file, line, rule_id)`, keeps the highest severity (`P0` highest), and computes deterministic confidence and verdict (`patch is correct` / `needs attention` / `block merge`).
5. **Bilingual EN/ZH Report Renderer / 双语 Markdown 报告渲染**
   - Recovers structured JSON reports safely using brace-balanced extraction (or falls back to plain text), then renders GitHub-flavored Markdown with `#L{start}-L{end}` file links in English or Chinese.
6. **Zero-Dependency Local UI / 零依赖本地面板**
   - Self-contained `ui/index.html` using SuperAI minimalist monochrome styling (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`) with scope selector, lens toggles, severity triage, inline diff view, and EN/ZH report export.

---

## MCP Tool Specification / 工具列表

| Tool | Description (EN) | 描述 (ZH) |
| --- | --- | --- |
| `review_parse_diff` | Parse a unified diff into files, hunks, line maps, and change statistics. | 将 Unified Diff 解析为文件、Hunk、行号映射与变更统计。 |
| `review_build_scope` | Validate and construct a review scope descriptor for staged, worktree, branch, PR, commit, or custom review. | 校验并构建 `staged`/`worktree`/`branch`/`pr`/`commit`/`custom` 评审范围描述符。 |
| `review_run_lenses` | Run multi-lens independent review over a unified diff, deduplicate findings, and return triage verdict. | 在 Unified Diff 上执行多视角评审、去重并返回分级结论。 |
| `review_dedupe_findings` | Merge and deduplicate findings from multiple review passes by `(file, line, rule_id)`. | 合并多个评审通道的发现项并按 `(file, line, rule_id)` 去重。 |
| `review_render_report` | Decode structured JSON or plain-text report and render bilingual EN/ZH Markdown with file line links. | 解析结构化 JSON 或纯文本报告并渲染中英文 Markdown。 |

---

## CLI & Python Examples / 命令行与 Python 示例

```bash
# List MCP tool definitions
python -m src.superai_code_review --list-tools

# Build a branch review scope
python -m src.superai_code_review --tool review_build_scope --args '{"mode":"branch","ref":"main"}'

# Render a structured report in Chinese
python -m src.superai_code_review --tool review_render_report --args '{"locale":"zh","raw_report":"{\"overall_correctness\":\"needs attention\",\"overall_explanation\":\"Found 1 issue.\",\"findings\":[{\"title\":\"Avoid bare except\",\"body\":\"Catch specific exceptions.\",\"priority\":\"P1\",\"file\":\"src/app.py\",\"line\":12}]}"}'
```

```python
from src import handle_tool

result = handle_tool(
    "review_run_lenses",
    {"diff_text": "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,2 +1,3 @@\n def run():\n+    print('debug')\n     return True\n", "locale": "en"},
)
print(result["verdict"], result["finding_count"])
```

---

## License / 许可证

Released under the **MIT License**. Copyright (c) 2026 SuperAI Open-Source Community.
