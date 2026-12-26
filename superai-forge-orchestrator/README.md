# SuperAI Forge Orchestrator | SuperAI 编队调度器

Lead and member multi-agent orchestrator with bounded concurrency (default `6`, cap `30`), relay handoff epochs, review-gated workboard, context watermark auto-compaction, pure session GC planning, incident deduplication, and ranked lessons retrieval.

主控/执行器多智能体编队调度引擎，内置并发限流（默认 `6` 路，上限 `30` 路）、交接轮次日志、核验门禁任务板、上下文水位监测与自动压缩、会话回收规划、故障去重台账与经验教训检索。

- **Plugin ID**: `superai-forge-orchestrator`
- **Category**: `AGI 架构探索`
- **Mode**: `hybrid` (`superai`, `mcp`, `dsh`)
- **Homepage**: https://superai.fan/plugins/superai-forge-orchestrator
- **License**: MIT — Copyright (c) 2026 SuperAI Open-Source Community
- **Dependencies**: Zero third-party Python dependencies (pure Python 3.12 stdlib, zero network calls)

---

## Core Architecture | 核心架构

1. **ActivationPool (`1..30`, default `6`)**: Enforces bounded slot reservations across Lead and Member sessions, rejects duplicate active keys, and reports peak utilization.
2. **RelayJournal**: Manages bounded inbox messages (`<= 20,000` chars), epoch progression (`enqueue -> begin -> commit`), `acknowledged_through` pruning, and stale-epoch rejection (`E_STALE_EPOCH`).
3. **Review-Gated Workboard**: Workers report into `review` — never directly to `completed`. A subsequent controller approval (`approved=true`) marks `completed`; rejection marks `failed` and files an incident.
4. **Context Watermark & Auto-Compaction**:
   - `>= 65%`: Eligible for compaction (`compact_now`) with a 5-minute cooldown guard.
   - `>= 85%`: Flags `handoff_required` to rotate the Lead controller session cleanly.
5. **Session GC Planner (`plan_gc`)**: Pure planner protecting live controllers, non-terminal work, and newest `20` terminal records; applies `2m` drain grace and `30m` archive grace (or immediate `force=true`).
6. **Incident Deduplication & Lessons Library**: Fingerprints recurring errors (normalizing UUIDs, paths, hex IDs, numbers), auto-reopens recurrences after `fixed`, caps automatic repair attempts at `3`, and injects up to `3` highest-ranked lessons into future briefs.

## MCP Tool Surface | 工具列表

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `forge_relay` | Enqueue messages, start Lead epoch, commit handoff | 入队消息、开启主控轮次、提交交接快照 |
| `forge_workboard` | Add, dispatch, report to `review`, approve/reject | 添加、派发、回报待验收、核验审批任务 |
| `forge_control` | Concurrency `1..30`, pause/resume, reap, GC, status | 调整并发上限、暂停/恢复、回收卡死任务与会话、状态查询 |
| `forge_compact` | Evaluate `65%`/`85%` watermark and cooldown auto-compact | 评估上下文水位并执行带冷却保护的自动压缩 |
| `forge_incident` | Deduplicated incident ledger & repair verdict transitions | 故障指纹去重台账与修复状态流转 |
| `forge_lessons` | Capture root-cause lessons & select top `<= 3` relevant | 沉淀根因教训并按相关性检索前 3 条 |

## CLI & Python Usage | 命令行与示例

```bash
python -m src.superai_forge_orchestrator --list-tools
python -m src.superai_forge_orchestrator --tool forge_control --args '{"team_id":"alpha","action":"concurrency","value":12}'
```

```python
from src.superai_forge_orchestrator import ForgeOrchestrator

orch = ForgeOrchestrator(store_dir="./forge_state")
orch.relay_enqueue("alpha", "Refactor scheduler cleanly", goal="Ship v1")
ep = orch.relay_begin("alpha", "lead-1")
orch.work_add("alpha", "T1", "Implement pool cap")
orch.work_dispatch("alpha", "T1", "worker-1")
orch.work_report("alpha", "T1", "Implemented and tested")
orch.work_review("alpha", "T1", approved=True)
orch.relay_commit("alpha", ep["epoch"], {"summary": "T1 approved", "acknowledged_through": 1})
```

## Interactive UI Panel | 交互式控制台

Open [ui/index.html](ui/index.html) directly in a browser. Self-contained single HTML file with zero external scripts, fonts, CDNs, or network calls. Includes minimalist B&W + `#16A34A` styling, bilingual `EN / 中文` switch, 30-slot concurrency grid, `65%`/`85%` watermark meters, workboard controls, relay/GC sweep, and incidents/lessons views.

## Verification | 测试

```bash
python -m pytest -q
```

Part of the SuperAI Open-Source Community (https://superai.fan | https://github.com/superai-fan). MIT Licensed.
