# SuperAI Task Driver · SuperAI 任务推进器

[![License: MIT](https://img.shields.io/badge/license-MIT-0F172A.svg)](LICENSE)
[![Homepage](https://img.shields.io/badge/superai.fan-plugin-16A34A.svg)](https://superai.fan/plugins/superai-task-driver)

**SuperAI Task Driver** helps engineering agents stay persistent, pivot constructively after repeated failures, verify work with real evidence, and respect verifier boundaries through a **Four-Power Anti-Shortcut Gate**.

**SuperAI 任务推进器** 提供建设性的工程教练角色、失败升级与策略切换、验收循环状态机、四权分立防捷径门禁、交付证据核验以及实时角色状态卡片。全程基于纯 Python 3.12 标准库实现，零外部依赖。

---

## Architecture | 架构概览

```mermaid
flowchart LR
    A["Task & Role Selection"] --> B["Verification Loop State Machine"]
    B --> C["Four-Power Anti-Shortcut Gate"]
    C --> D["Evidence & Done-Check Auditor"]
    D --> E["Live Role Status Card (JSON + GFM Table + UI)"]
```

- **Four-Power Separation**: Action right, self-evaluation right, scoring right, and environment-modification right remain strictly separate.
- **Constructive Escalation (`L0`–`L4`)**: Moves cleanly from steady execution → assumption check → alternate strategy → root-cause isolation → structured handoff.
- **Anti-Shortcut Verification Loop**: Rejects completion claims that lack verified evidence items (unless explicitly set to `manual`).

---

## Key Features | 核心特性

| Feature | English | 中文说明 |
| --- | --- | --- |
| 8 Coach Roles | Systems Architect, Reliability Engineer, Test Advocate, Root-Cause Analyst, Minimalist Reviewer, Delivery Lead, Mentor Coach, Pair Navigator. | 内置 8 种建设性工程教练角色，按场景给出执行清单与沟通风格。 |
| 5 Discipline Modes | `focused`, `deep_verify`, `evidence_first`, `loop_driver`, `read_only_review`. | 支持五种任务纪律模式，自动控制换路阈值与证据强校验。 |
| Four-Power Gate | Pure classification returning `allow`, `advisory`, or `deny` with remediation guidance. | 纯函数分类门禁，拦截隐藏答案读取并对测试/评分/CI 改动发出提醒。 |
| Evidence Auditor | Scores execution proof, diff reviews, static audits, and criteria coverage (`READY` / `NEEDS_EVIDENCE` / `BLOCKED`). | 对执行证据、变更范围与验收标准进行核验并输出就绪结论。 |
| Live Status UI | Self-contained B&W workbench with role switcher, interactive loop buttons, gate simulator, and evidence checklist. | 零依赖极简黑白工作台，实时联动角色切换、循环演练、门禁测试与证据清单。 |

---

## MCP Tools | 工具列表

| Tool | Description | Required Args |
| --- | --- | --- |
| `driver_roles` | List constructive engineering coach roles, discipline modes, and escalation tiers. | *(none)* |
| `driver_evaluate_gate` | Classify a proposed tool call under the Four-Power Anti-Shortcut Gate. | `tool_name` |
| `driver_loop_step` | Advance the verification loop (`start`, `record_attempt`, `record_failure`, `submit_verification`, `pause`, `resume`, `cancel`, `reset`). | `action` |
| `driver_check_evidence` | Audit delivery evidence completeness and compute `READY` / `NEEDS_EVIDENCE` / `BLOCKED`. | *(none)* |
| `driver_recommend_pivot` | Compute failure escalation tier, anti-repetition warning, and alternate-strategy checklist. | *(none)* |
| `driver_status` | Render the live role status card JSON payload and GFM Markdown pipe table. | *(none)* |

---

## CLI & API Examples | 命令行与调用示例

```bash
# List all MCP tool specifications
python -m src.superai_task_driver --list-tools

# Inspect the live sample status card
python -m src.superai_task_driver --tool driver_status --args '{"use_sample": true}'

# Evaluate a tool call against the Four-Power Anti-Shortcut Gate
python -m src.superai_task_driver --tool driver_evaluate_gate --args '{"tool_name":"edit_file","arguments":{"path":"tests/test_app.py"}}'

# Request an escalation pivot after 3 failures
python -m src.superai_task_driver --tool driver_recommend_pivot --args '{"failure_count":3,"attempts":["retry patch","retry patch"],"role":"root_cause_analyst"}'
```

```python
from src.superai_task_driver import handle_tool

started = handle_tool("driver_loop_step", {"action": "start", "task": "Fix retry backoff bug"})
card = handle_tool("driver_status", {"use_sample": True})
```

---

## Interactive UI | 可视化界面

Open `ui/index.html` directly in any modern browser — no build step, server, or external network required:

- Switch between all 8 constructive coach personas and inspect each role's checklist.
- Step through the verification loop live, including testing anti-shortcut rejection when claiming completion without evidence.
- Test file paths, search queries, and commands in the Four-Power Anti-Shortcut Gate simulator.
- Check/uncheck delivery evidence items to watch the readiness score and GFM status table update in real time.

---

## Compatibility & License | 兼容性与许可

- Compatible with SuperAI, MCP, and `dsh` plugin runtimes (`compat: ["superai", "mcp", "dsh"]`).
- Homepage: [https://superai.fan/plugins/superai-task-driver](https://superai.fan/plugins/superai-task-driver)
- Organization: [https://github.com/superai-fan](https://github.com/superai-fan)
- Portal: [https://superai.fan](https://superai.fan)
- Released under the [MIT License](LICENSE) — Copyright (c) 2026 SuperAI Open-Source Community.
