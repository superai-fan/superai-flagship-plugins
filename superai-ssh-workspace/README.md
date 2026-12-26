# SuperAI SSH Workspace / SuperAI 远程工作区

[SuperAI Registry](https://superai.fan) · [Plugin Page](https://superai.fan/plugins/superai-ssh-workspace) · [GitHub](https://github.com/superai-fan)

> Pure Python 3.12 stdlib multi-host SSH workspace manager featuring isolated per-session host bindings, traversal-safe remote file tree & buffer editing, recursive search, unified diff viewer, terminal session queue, and a workspace-bound agent tool console UI.
>
> 零依赖纯 Python 3.12 标准库多主机远程工作区管理器，支持按会话隔离主机绑定、防越界远程文件树与缓冲区编辑、递归搜索、统一差异对比、终端命令队列以及独立零外链可视化控制台。

## Overview / 概览

`superai-ssh-workspace` models parallel remote development workspaces across multiple hosts using abstract `ssh-host-alias` and `key-profile-ref` identifiers. Concurrent sessions stay cleanly isolated to their own host and project root.

`superai-ssh-workspace` 通过抽象的主机别名（`ssh-host-alias`）与密钥配置引用（`key-profile-ref`）管理多台远程主机上的并行工作区，确保并发会话之间严格隔离、互不串台。

## Architecture / 架构

```text
superai-ssh-workspace/
├── superai-plugin.json           # Strict v2 manifest (14 fields)
├── LICENSE                       # MIT License
├── README.md                     # Bilingual documentation
├── src/
│   ├── __init__.py               # Package exports
│   └── superai_ssh_workspace.py  # Multi-host workspace engine, MCP dispatch & CLI
├── ui/
│   └── index.html                # Self-contained remote IDE console UI
└── tests/
    └── test_superai_ssh_workspace.py
```

- **Execution Mode / 执行模式**: `local_bridge`
- **Category / 分类**: `远程与移动端`
- **Compatibility / 兼容性**: `["superai", "mcp", "dsh"]`
- **Dependencies / 依赖**: None (pure Python 3.12 standard library; zero external UI assets)

## Key Features / 核心功能

- **Multi-Host Profile Registry / 多主机配置管理**: Manage RFC 2606 DNS-based host aliases (`dev.example.com`, `staging.example.com`) with jump-host references, port validation, and per-host connection states.
- **Traversal-Safe Virtual File Tree & Editor / 防越界文件树与编辑器**: Blocks `..` escapes, null bytes, absolute path injection, and backslash paths while tracking dirty buffers and SHA-256 digests.
- **Recursive Search / 递归搜索**: Searches filenames and file contents with case sensitivity, directory ignore filters, and 1-based line snippets.
- **Unified Diff Viewer / 统一差异对比**: Computes line-level unified patches and added/removed counts between saved baselines and edited buffers.
- **Terminal Queue & Forward Planner / 终端队列与端口转发规划**: Tracks queued workspace-bound terminal commands and local/reverse port-forward descriptors with explicit reverse-listener warnings.
- **Workspace-Bound Agent Console / 工作区绑定代理信封**: Generates scoped RPC envelopes with `low`/`medium`/`high` risk tiers and approval gating.

## MCP Tools / 工具列表

| Tool | Description (EN) | 说明 (中文) |
| --- | --- | --- |
| `ssh_manage_hosts` | List, add, connect, disconnect, remove, or reset host profiles. | 列出、新增、连接、断开、移除或重置主机配置。 |
| `ssh_workspace_fs` | Traversal-safe list, stat, read, write, or delete inside a workspace. | 防越界执行目录列表、属性查看、读写与删除。 |
| `ssh_search_workspace` | Recursively search filenames and contents with ignore filters. | 递归搜索文件名与内容并支持忽略目录。 |
| `ssh_diff_workspace` | Generate unified diffs between baseline and edited buffers. | 生成基线与当前缓冲区间的统一差异补丁。 |
| `ssh_terminal_queue` | Queue terminal commands and plan local/reverse port forwards. | 排队终端命令并规划本地/反向端口转发描述符。 |
| `ssh_agent_envelope` | Build workspace-bound RPC envelopes with risk-tier gating. | 生成绑定工作区与风险等级门控的代理 RPC 信封。 |

## CLI & Python Usage / 命令行与调用示例

### List tools / 列出工具

```bash
python -m src.superai_ssh_workspace --list-tools
```

### List hosts / 列出主机

```bash
python -m src.superai_ssh_workspace --tool ssh_manage_hosts --args '{"action":"list"}'
```

### Search workspace / 搜索工作区

```bash
python -m src.superai_ssh_workspace --tool ssh_search_workspace --args '{"host_alias":"dev-linux","query":"route"}'
```

### Python API

```python
from src import handle_tool

env = handle_tool(
    "ssh_agent_envelope",
    {"host_alias": "dev-linux", "operation": "read", "path": "src/main.py"},
)
print(env["envelope"]["session_scope"], env["allowed"])
```

## UI Dashboard Notes / 界面说明

Open `ui/index.html` directly in any browser:

- SuperAI minimalist black-and-white palette (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`).
- Interactive host switcher (`dev-linux`, `staging-node`) with isolated file trees and terminal queues.
- Live **Editor** / **Git Diff** tabs, recursive search box, and workspace-bound **Agent Console** RPC preview.

## Security & Zero-Trust / 安全与零信任

- Zero real key material, zero network/socket imports, zero raw IPv4 addresses, zero path traversal bypasses.
- Verified with strict zero-trust static auditing (`RED=0`).

## License / 许可证

Released under the [MIT License](LICENSE). Copyright (c) 2026 SuperAI Open-Source Community.
