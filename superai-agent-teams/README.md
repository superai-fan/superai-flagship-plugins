# SuperAI Agent Teams · SuperAI 智能体团队协作

[![License: MIT](https://superai.fan)](https://superai.fan/plugins/superai-agent-teams)

Captain-led multi-agent team collaboration engine in pure Python 3.12 standard library.

基于纯 Python 3.12 标准库实现的队长制多智能体团队协作引擎，零外部依赖、无网络请求、支持两阶段计划审批与 DAG 任务依赖调度。

---

## Overview / 概述

**English**  
`superai-agent-teams` coordinates a captain and durable specialist members through a two-phase lifecycle (`staged` draft plan -> `Approve & Run`), a dependency-aware DAG task scheduler with Kahn cycle validation, monotonic `attempt_id` capability fencing, quality-gate review verdicts, owner-declared tool policies, durable generation-scoped mailboxes, and a chronological status timeline.

**中文**  
`superai-agent-teams` 提供队长与持久化成员之间的完整多智能体协作协议：包含两阶段生命周期（计划草案 `staged` -> 审批启动 `running`）、带环检测的 DAG 任务依赖调度、单调递增的 `attempt_id` 防冲突令牌、质量门禁裁决（`pass` / `needs_revision` / `reject`）、由宿主声明的成员工具策略、按执行代次隔离的持久化邮箱总线以及可追溯的状态时间线。

---

## Architecture / 架构

```mermaid
flowchart LR
    C["Captain\n队长"] --> P["Staged Plan & Roster\n计划草案与成员表"]
    P -->|Approve| S["DAG Scheduler\n任务依赖调度器"]
    S --> M1["Member A\n(attempt_id)"]
    S --> M2["Member B\n(attempt_id)"]
    M1 -->|Verdict / Output| G["Quality Gate\n质量门禁"]
    G --> S
    M1 <-->|Mailbox| M2
    S --> T["Status Timeline\n状态时间线"]
```

---

## Key Features / 核心特性

- **Two-Phase Staged Planning**: Teams default to `approval="required"`, holding members and DAG tasks in `staged` review until explicitly approved.
- **DAG Validation & Topological Layers**: Rejects missing dependency IDs and cycles; exposes topological execution layers and recursively collects completed ancestor outputs within per-item (`2000` chars) and total (`12000` chars) caps.
- **Attempt Fencing & Safe Reassignment**: Claiming a task mints a unique `attempt_id`; stale updates are rejected with `attempt_id_mismatch`. Reassignment revokes the old attempt before a new member claims it.
- **Quality-Gate Contracts**: `review` and `requirements` tasks require `verdict="pass"` to complete; `needs_revision` or `reject` transitions them to `failed` and prevents downstream tasks from unlocking.
- **Owner-Declared Tool Policies**: Members select a configured policy ID (`researcher`, `implementer`, `reviewer`, `verifier`). Core coordination tools always remain enabled and captain-only controls stay locked.
- **Generation-Scoped Mailbox**: Direct messages optionally bind to `(task_id, attempt_id)` so superseded attempts' guidance is filtered out on `current_only=true` reads.
- **Zero-Trust Ready**: Pure Python stdlib, atomic JSON snapshot persistence, zero network/subprocess imports, zero external UI assets.

---

## MCP Tools / 工具清单

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `agent_team_create` | Create a staged or running team with optional profile template | 创建两阶段草案或即时运行团队（支持预设模板） |
| `agent_team_member` | Add, list, or remove durable members with tool policy IDs | 添加、查询或移除成员并绑定宿主工具策略 |
| `agent_team_task` | Create DAG tasks, reassign with revocation, or update with `attempt_id` | 创建 DAG 任务、改派吊销旧令牌、提交状态与门禁裁决 |
| `agent_team_schedule` | Approve, kick scheduler, claim task, halt/resume, collect deps | 审批启动、触发调度、认领任务、暂停/恢复与依赖汇总 |
| `agent_team_message` | Send direct mailbox messages or read current-generation inbox | 发送直连邮箱消息或按当前代次读取收件箱 |
| `agent_team_status` | Inspect roster, DAG layers, progress, mail count, and timeline | 查询成员、DAG 层级、进度、消息数与状态时间线 |

---

## CLI & Python Usage / 命令行与 API 示例

### List MCP Tool Spec

```sh
python src/superai_agent_teams.py --list-tools
```

### Create, Approve & Inspect a Team

```sh
python src/superai_agent_teams.py --store team_state.json --tool agent_team_create --args '{"name":"Launch Squad","goal":"Ship v1 cleanly","profile":"delivery","approval":"required"}'

python src/superai_agent_teams.py --store team_state.json --tool agent_team_schedule --args '{"team_id":"launch-squad","action":"approve"}'

python src/superai_agent_teams.py --store team_state.json --tool agent_team_status --args '{"team_id":"launch-squad"}'
```

### Python API

```python
from src.superai_agent_teams import AgentTeamsEngine, handle_tool

engine = AgentTeamsEngine()
created = handle_tool("agent_team_create", {
    "name": "Alpha Team",
    "goal": "Design, build, and review module",
    "profile": "delivery",
    "approval": "required",
}, engine=engine)

tid = created["team"]["team_id"]
approved = handle_tool("agent_team_schedule", {"team_id": tid, "action": "approve"}, engine=engine)
print(approved["dispatched"])
```

---

## Interactive UI / 交互界面

Open `ui/index.html` directly in any browser. It is a single self-contained HTML+CSS+JS monitor styled with the SuperAI minimalist monochrome palette (`#FFFFFF` background, `#F9FAFB` surface, `#E5E7EB` borders, `#0F172A` primary ink, `#16A34A` metric accent):

1. **Roster & DAG Monitor**: Captain + members roster cards, segmented progress bar, clickable inline SVG DAG dependency graph, Approve & Run / Schedule Ready / Complete Selected / Reassign controls, and Add Member form.
2. **Message Bus**: Direct teammate/captain message composer and generation-tagged inbox stream.
3. **Status Timeline**: Chronological event trail capturing approvals, claims, completions, revocations, and messages.

---

## License & Links / 许可与链接

- License: [MIT](LICENSE) (`Copyright (c) 2026 SuperAI Open-Source Community`)
- Homepage: https://superai.fan/plugins/superai-agent-teams
- Platform: https://superai.fan
- Repository: https://github.com/superai-fan
