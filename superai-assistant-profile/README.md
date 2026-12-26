# SuperAI Assistant Profile | SuperAI 助理档案

Global assistant persona profile editor with reusable presets, ordered system-prompt prefix rendering, fail-closed distilled long-term memory vault with deduplication, and safe session cleanup management.

全局助理人格档案管理器，支持预设切换与自定义、系统提示前缀分段编译、失败关闭的对话提炼与去重记忆库，以及受运行状态保护的安全会话清理。

- **Plugin ID**: `superai-assistant-profile`
- **Category**: `身份与通信`
- **Mode**: `hybrid` (`superai`, `mcp`, `dsh`)
- **Homepage**: https://superai.fan/plugins/superai-assistant-profile
- **License**: MIT — Copyright (c) 2026 SuperAI Open-Source Community
- **Dependencies**: Zero third-party Python dependencies (pure Python 3.12 stdlib, zero network calls)

---

## Core Features | 核心能力

1. **Global Persona Profile & Presets | 全局人格与预设**: Configure `name`, `language`, and `persona` with 3 built-in presets (`default-1`, `default-2`, `default-3`), custom preset save/delete, and a 2000-character warning counter.
2. **Ordered Prompt-Prefix Renderer | 系统提示分段编译**: Emits `persona:prefix` (order `0`, mirrors `complete: true` in `minimal` mode) and `memory:assistant` (order `500`), excludes persona injection for subagents (`is_subagent=true`), and surfaces `in_history` cache-mode metadata.
3. **Distilled Long-Term Memory Vault | 长期记忆库与失败关闭提炼**: Stores Markdown bullets (`- [YYYY-MM-DD HH:MM] fact`), gates automatic writes on both `memory_enabled` and `auto_memory`, refreshes timestamps on Jaccard near-duplicates (`>= 0.72`), and fails closed (`E_NO_USABLE_FACTS`) when no durable facts are found.
4. **Safe Session Cleanup | 安全会话清理**: Enforces strict `<project>/<session_id>` layout validation, refuses deleting `running` sessions (`E_SESSION_RUNNING`), supports `dry_run`, and restricts file removal strictly to `store_dir/sessions/`.

## MCP Tool Surface | 工具列表

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `profile_manage` | Get/update profile, settings, and built-in/custom presets | 查询/更新档案、开关与内置/自定义预设 |
| `profile_render` | Render ordered prompt segments with subagent/minimal handling | 编译系统提示分段（支持子代理排除与极简模式） |
| `memory_vault` | List, add, delete, or replace Markdown memory entries | 管理长期记忆库条目 |
| `memory_distill` | Fail-closed distillation of facts from selected messages | 失败关闭的对话事实提炼 |
| `session_list` | Register or list tracked sessions | 注册或列出会话记录 |
| `session_cleanup` | Safely delete idle/archived `<project>/<session_id>` session | 安全清理非运行态会话 |

## CLI & Python Usage | 命令行与示例

```bash
python -m src.superai_assistant_profile --list-tools
python -m src.superai_assistant_profile --tool profile_render --args '{"mode":"minimal"}'
```

## Interactive UI Panel | 交互式面板

Open [ui/index.html](ui/index.html) directly in a browser. Self-contained single HTML file with minimalist B&W + `#16A34A` design, bilingual `EN / 中文` toggle, preset bar, live prompt preview, fail-closed distillation tester, and session cleanup guard.

## Verification | 测试

```bash
python -m pytest -q
```

Part of the SuperAI Open-Source Community (https://superai.fan | https://github.com/superai-fan). MIT Licensed.
