# SuperAI Code Subagent (`superai-code-subagent`)

**Homepage:** <https://superai.fan/plugins/superai-code-subagent> · **Community:** <https://superai.fan> · **Source:** <https://github.com/superai-fan> · **License:** MIT

A zero-dependency, pure Python 3.12 standard-library protocol engine for **one-shot, unattended coding subagent delegation** with strict permission modes, credential-scrubbed environment overlays, tool allowlists, turn/token budget caps, and safe diagnostic result envelopes.

一个零外部依赖、基于纯 Python 3.12 标准库的**一次性无人值守编程子智能体**协议引擎，提供非交互权限模式、凭证脱敏环境叠加、工具白名单、轮次/令牌预算守护及安全诊断结果信封。

---

## Overview | 概述

When delegating a self-contained engineering task to an isolated child run, parent sessions should receive only the final accepted answer or a bounded safe failure diagnostic — never raw stderr, ambient credentials, or noisy intermediate traces.

`superai-code-subagent` enforces:

- **One fresh execution per run**: no continuation, hidden session reuse, or ambient pooling.
- **Non-interactive permission policies**: `dontAsk`, `plan`, `acceptEdits`, `auto`, and `bypassPermissions` (which fails closed unless `acknowledge_bypass=true`).
- **Interactive prompts always disabled**: `ask_user` and dialog tools are unconditionally denied so unattended runs never hang.
- **Credential-scrubbed environment overlays**: strips credential-shaped ambient keys with removal tombstones before applying explicit overlays.
- **Budget & turn caps**: hard limits on `max_turns` and `max_tokens` terminating cleanly at `budget-guard`.
- **Strict result acceptance**: maps only explicit `subtype="success"`, `is_error=false`, non-blank text to `completed`; cancellation always wins as `aborted`.

当主会话把独立编码任务委派给隔离的子运行时，只应返回最终成功答案或受限安全诊断，而不应将原始错误流、环境变量凭证或冗长中间轨迹污染到主会话。

---

## Architecture | 架构设计

```mermaid
flowchart LR
    A["Parent Text Task"] --> B["Task Framing & Env Scrub"]
    B --> C["Permission Mode & Tool Allowlist"]
    C --> D["Mockable One-Shot Runner"]
    D --> E["Turn & Token Budget Guard"]
    E --> F["Strict Result Envelope (completed / error / aborted)"]
    F --> G["Safe Parent Notice + Diff Summary"]
```

---

## Permission Modes | 权限模式说明

| Mode | Read | Edit | Verify | Interactive (`ask_user`) | Notes |
| --- | --- | --- | --- | --- | --- |
| `dontAsk` (default) | Allow | Deny | Allow | Deny | Safe unattended baseline |
| `plan` | Allow | Deny | Deny | Deny | Read-only planning mode |
| `acceptEdits` | Allow | Allow | Deny | Deny | Permits edits within allowlist |
| `auto` | Allow | Allow | Allow | Deny | Deterministic classifier policy |
| `bypassPermissions` | Allow | Allow | Allow | Deny | Requires explicit `acknowledge_bypass=true` |

---

## MCP Tools | MCP 工具清单

| Tool Name | Purpose (EN) | 功能说明 (中文) |
| --- | --- | --- |
| `subagent_provider_register` | Register or update a named one-shot provider instance | 注册或更新命名一次性子智能体提供方配置 |
| `subagent_frame_task` | Validate text blocks and produce credential-scrubbed framing | 校验文本任务块并生成凭证脱敏后的执行封装 |
| `subagent_check_permission` | Evaluate tool authorization under permission mode & allowlist | 根据权限模式与工具白名单评估操作授权 |
| `subagent_run` | Execute an isolated mockable one-shot run with budget guards | 通过可模拟事件流执行隔离单次运行与预算守护 |
| `subagent_cancel` | Cancel a run cleanly as `aborted` with disposal quiescence | 安全取消指定运行并标记为 `aborted` |
| `subagent_status` | Summarize providers, stop reasons, denials, and parent notices | 汇总提供方、停止原因统计、拒绝次数与主会话通知 |

---

## CLI & API Examples | 命令行与 API 示例

```text
python -m src.superai_code_subagent --list-tools

python -m src.superai_code_subagent --state-file ./runs.json --tool subagent_provider_register --args '{"provider_name":"planner","permission_mode":"plan","max_turns":6}'

python -m src.superai_code_subagent --state-file ./runs.json --tool subagent_run --args '{"provider_name":"planner","task":"Draft module refactor plan"}'
```

```python
from src.superai_code_subagent import ProviderConfig, SubagentCoordinator

coord = SubagentCoordinator()
coord.register_provider(ProviderConfig(provider_name="editor", permission_mode="acceptEdits", max_turns=8))
out = coord.execute_run("Fix input validation in module.py", provider_name="editor")
print(out["parent_notice"])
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
