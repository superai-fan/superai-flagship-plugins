# SuperAI Hot Reload / SuperAI 无损热重载

[SuperAI Registry](https://superai.fan) · [Plugin Page](https://superai.fan/plugins/superai-hot-reload) · [GitHub](https://github.com/superai-fan)

> Pure Python 3.12 stdlib lossless reload planner, active-session preservation guard, topological module DAG analyzer, trusted-origin gate, snapshot/rollback manager, and health/lag telemetry probe with a standalone control panel UI.
>
> 零依赖纯 Python 3.12 标准库无损热重载规划与保护引擎，提供活跃会话保护围栏、模块依赖拓扑排序、受信任来源校验、快照与回滚管理、健康与延迟探测，以及独立零外链可视化控制台。

## Overview / 概览

`superai-hot-reload` makes plugin code swaps and sluggish-UI rebuilds safe without losing active turns, terminal sessions, queued messages, or unsent text drafts. Every reload passes a DAG rehearsal check, active-session fence, pre-reload snapshot, and health probe with automatic rollback on failure.

`superai-hot-reload` 让插件热更新与卡顿界面重建过程安全可控，保护正在执行的轮次、终端会话、排队消息与输入草稿。每次重载都经过依赖拓扑预演、活跃会话围栏、自动快照以及健康探测，失败时自动回滚。

## Architecture / 架构

```text
superai-hot-reload/
├── superai-plugin.json        # Strict v2 manifest (14 fields)
├── LICENSE                    # MIT License
├── README.md                  # Bilingual documentation
├── src/
│   ├── __init__.py            # Package exports
│   └── superai_hot_reload.py  # Pure stdlib DAG, guard, rollback & telemetry engine + CLI
├── ui/
│   └── index.html             # Self-contained reload console, DAG & latency dashboard
└── tests/
    └── test_superai_hot_reload.py
```

- **Execution Mode / 执行模式**: `local_bridge`
- **Category / 分类**: `开发与运行时`
- **Compatibility / 兼容性**: `["superai", "mcp", "dsh"]`
- **Dependencies / 依赖**: None (pure Python 3.12 standard library; zero external UI assets)

## Key Features / 核心功能

- **Topological Reload DAG / 依赖拓扑规划**: Uses Kahn's topological sort to compute safe reload and teardown orders, catch dependency cycles, report missing dependencies, isolate `left_out` removed modules, and block unhealthy required modules.
- **Active-Session Preservation Guard / 活跃会话保护围栏**: Preserves running host turns, terminals, queued messages, and text drafts while blocking unsafe UI rebuilds when unsaved edits, open modals, or in-memory draft attachments exist. Blocks agent self-reload whenever disabled or subagents are active.
- **Trusted-Origin Gate / 受信任来源校验**: Permits loopback and `.local` hosts plus explicit allowlist patterns (`host`, `host:port`, `*.suffix`), rejecting bare `*`, cross-origin requests, and missing confirmation headers.
- **Snapshot & Rollback Manager / 快照与回滚**: Captures immutable SHA-256-digested module manifests before each reload and rolls back automatically if a health probe fails.
- **Health & Lag Telemetry / 健康与延迟探测**: Scores event-loop lag, memory growth ratio, frame p95 latency, and error counts into `healthy`, `degraded`, or `critical` with actionable guidance.

## MCP Tools / 工具列表

| Tool | Description (EN) | 说明 (中文) |
| --- | --- | --- |
| `reload_plan_dag` | Compute topological reload order, detect cycles, missing deps, and left-out entries. | 计算拓扑重载顺序，检测环依赖、缺失依赖与已移除模块。 |
| `reload_check_guard` | Evaluate active-session preservation rules and initiator permissions. | 评估活跃会话保护围栏与发起者权限。 |
| `reload_execute` | Run guarded reload transaction with snapshot, probe, and auto-rollback. | 执行受保护重载事务（快照、健康探测与失败自动回滚）。 |
| `reload_snapshot_rollback` | Create, list, reset, or rollback immutable module snapshots. | 创建、列出、重置或回滚不可变模块快照。 |
| `reload_health_probe` | Score runtime health from lag, memory ratio, frame p95, and errors. | 根据延迟、内存增长比、帧耗时与错误数评估运行健康分。 |
| `reload_validate_origin` | Validate request origin against loopback, `.local`, and trusted allowlist. | 校验请求来源是否属于回环、本地域名或受信任白名单。 |

## CLI & Python Usage / 命令行与调用示例

### List tools / 列出工具

```bash
python -m src.superai_hot_reload --list-tools
```

### Check session guard / 检查会话保护围栏

```bash
python -m src.superai_hot_reload --tool reload_check_guard --args '{"initiator":"agent","allow_agent_reload":true,"running_subagents":1}'
```

### Run guarded reload / 执行受保护重载

```bash
python -m src.superai_hot_reload --tool reload_execute --args '{"modules":[{"id":"core","version":"1.0.0","revision":"r1","depends_on":[]},{"id":"panel","version":"1.0.0","revision":"r2","depends_on":["core"]}]}'
```

### Python API

```python
from src import handle_tool

probe = handle_tool(
    "reload_health_probe",
    {"event_loop_lag_ms": 14, "memory_mb": 190, "baseline_memory_mb": 120, "frame_p95_ms": 18},
)
print(probe["status"], probe["health_score"])
```

## UI Dashboard Notes / 界面说明

Open `ui/index.html` directly in any browser:

- SuperAI minimalist black-and-white palette (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`).
- Interactive **Plugin Module Reload DAG** with clickable nodes and fault simulation toggle.
- **Active-Session Preservation Guard** toggles (`Human / Agent`, `Swap`, `Rebuild`, `Unsaved`, `Attachment`, `Modal`, `Subagent`).
- One-click **Run Safe Reload**, **Create Snapshot**, and **Rollback Latest** controls driving the **SVG Latency Telemetry Chart** and audit log.

## Security & Zero-Trust / 安全与零信任

- Zero network imports, zero dynamic code execution, zero subprocess calls, zero bare wildcard origin bypasses.
- Verified with strict zero-trust static auditing (`RED=0`).

## License / 许可证

Released under the [MIT License](LICENSE). Copyright (c) 2026 SuperAI Open-Source Community.
