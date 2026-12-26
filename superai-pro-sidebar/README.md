# SuperAI Pro Sidebar / SuperAI 增强侧边栏工作台

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Zero-Trust Verified](https://img.shields.io/badge/Zero--Trust-Verified-16A34A.svg)](https://superai.fan/plugins/superai-pro-sidebar)

> Official SuperAI curated `local_bridge` UI plugin (`compat: ["superai", "mcp", "dsh"]`).  
> SuperAI 官方精选 `local_bridge` UI 增强插件（纯 Python 3.12 标准库 + 零依赖极简黑白 `ui/index.html`）。

---

## Overview / 简介

**English**:  
**SuperAI Pro Sidebar** provides a strictly isolated, per-conversation enhanced sidebar workbench with a virtual file tree, traversal-safe editable file buffers, unified/row line diffs, a task checklist / subagent tracker, an isolated side-chat queue, and an extensible tab & file-viewer registry service.

**中文**：  
**SuperAI 增强侧边栏工作台**为每个会话提供完全隔离的双工作台侧边栏能力：虚拟文件树、路径防穿越编辑缓冲区、行级差异对比、任务清单/子代理卡片、独立侧聊消息队列及可扩展的标签页与文件预览器注册表。

---

## Features / 核心功能

- **Per-Conversation Isolation / 会话级隔离**: Each `conversation_id` owns its own active tab, open files, dirty buffers, expanded folders, tasks, side-chat queue, and bottom-panel state.
- **Virtual File Tree & Search / 虚拟文件树与检索**: Folders-first tree with git status badges (`M` / `A` / `clean`), viewer resolution, content/filename search, and strict rejection of `..`, drive prefixes, absolute paths, and excluded directories.
- **Line-Level Diffs / 行级差异对比**: Pure stdlib `difflib` unified and structured row diff output (`hunk`, `insert`, `delete`, `equal`) with `+added / -removed` counts.
- **Tasks & Side Chat / 任务与侧聊**: Track checklist or subagent cards (`pending`/`running`/`done`/`blocked`), enqueue isolated side-chat messages, revoke queued items, or promote threads.
- **Extensible Registry / 可扩展注册表**: Register custom sidebar tabs and file viewers with priority-based extension matching while protecting built-ins.
- **Zero-Dep B&W UI / 零依赖极简界面**: Interactive [ui/index.html](ui/index.html) using `#FFFFFF` / `#F9FAFB` / `#E5E7EB` / `#0F172A` / `#16A34A` with zero external assets, CDNs, or unsafe DOM sinks.

---

## MCP Tools / 工具清单

| Tool Name | Purpose / 说明 |
|---|---|
| `sidebar_get_workspace` | Fetch isolated workspace snapshot, nested tree, tasks, side chat, and optional search hits. |
| `sidebar_open_or_edit_file` | Open, edit, save, or revert a virtual workspace buffer with traversal guards. |
| `sidebar_diff_changes` | Generate unified and structured diffs for one file or all modified buffers. |
| `sidebar_manage_tasks` | List, add, or update task checklist / subagent cards inside a conversation. |
| `sidebar_manage_side_chat` | List, enqueue, revoke, or promote messages in an isolated side-chat thread. |
| `sidebar_registry_op` | List tabs/viewers, register custom extensions, or resolve the viewer for a file path. |

---

## CLI & Python Usage / 使用示例

```bash
python src/superai_pro_sidebar.py --list-tools

python src/superai_pro_sidebar.py --tool sidebar_get_workspace --args '{"conversation_id":"conv-alpha","search":"greet"}'
```

```python
from src.superai_pro_sidebar import SidebarManager

mgr = SidebarManager()
mgr.edit_file("conv-a", "src/app.py", "def greet():\n    return 'hi'\n")
diffs = mgr.diff_changes("conv-a")
assert diffs["file_count"] == 1
assert mgr.diff_changes("conv-b")["file_count"] == 0  # strictly isolated
```

### Tests / 测试

```bash
python -m pytest -q
```

---

## Links & License / 链接与许可

- Homepage: https://superai.fan/plugins/superai-pro-sidebar
- Platform: https://superai.fan
- GitHub: https://github.com/superai-fan
- License: **MIT** — Copyright (c) 2026 SuperAI Open-Source Community. See [LICENSE](LICENSE).
