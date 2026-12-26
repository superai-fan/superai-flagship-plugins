# SuperAI Pro Companion Bot (`superai-qq-pro-bot`)

**Homepage:** <https://superai.fan/plugins/superai-qq-pro-bot> · **Community:** <https://superai.fan> · **Source:** <https://github.com/superai-fan> · **License:** MIT

A zero-dependency, pure Python 3.12 standard-library **modular OneBot v11 companion engine** featuring a sandboxed extension hook registry, weighted multi-persona blender, group/private rate-limit and moderation guards, proactive check-in scheduler, audit console, and self-contained B&W workbench UI.

一个零外部依赖、基于纯 Python 3.12 标准库的**模块化 OneBot v11 伴聊引擎**，提供沙盒权限扩展钩子注册表、加权多人格融合器、群/私聊限频与合规防护、主动调度器、审计控制台及自包含极简黑白工作台界面。

---

## Overview | 概述

- **Safe by default**: master switch starts **off** (`enabled=false`) and **dry-run** starts **on** (`dry_run=true`).
- **Sandboxed extension hook kernel**: supports 6 hook points (`group_decide`, `prompt_build`, `reply_split`, `before_send`, `model_select`, `persona_inject`) with explicit permission grants; high-risk permissions (`send_message`, `moderate_group`) fail closed unless explicitly approved.
- **Multi-persona profile blender**: combines weighted persona vectors (`warmth`, `verbosity`, `humor`) and merges wake words, interests, and traits deterministically.
- **OneBot v11 protocol pipeline**: segment parser/encoder (`text`, `at`, `reply`, `image`, `face`), action envelope builder, and mockable transport with zero network imports.
- **Rate-limit & moderation guard**: quiet hours (including overnight windows), cooldown, hourly cap, burst brake, topic relevance scoring, and forbidden-term filtering.
- **Proactive scheduler & audit console**: quiet-hour-aware check-in slots and append-only audit ledger.

---

## Architecture | 架构设计

```mermaid
flowchart LR
    A["OneBot v11 Event"] --> B["Segment Parser & Allowlist"]
    B --> C["Moderation & Burst-Brake Guard"]
    C --> D["Extension Hook Kernel & Persona Blender"]
    D --> E["Per-Chat Model Router"]
    E --> F["Mockable Action Transport (Dry-Run Safe)"]
    F --> G["Audit Console & Proactive Scheduler"]
```

---

## MCP Tools | MCP 工具清单

| Tool Name | Purpose (EN) | 功能说明 (中文) |
| --- | --- | --- |
| `probot_module_manage` | List, register, toggle, or query sandboxed extension modules | 查询、注册或启停带沙盒权限的扩展钩子模块 |
| `probot_persona_blend` | Register persona profiles or compute weighted trait blends | 注册人格配置或计算加权多人格融合向量 |
| `probot_event_process` | Process a OneBot v11 event through guards, hooks, and mock transport | 经由防护、钩子与模拟传输处理 OneBot v11 消息事件 |
| `probot_policy_update` | Configure master switch, dry-run, quiet hours, limits, or model routes | 更新总开关、试运行、静默时段、限频与分会话模型路由 |
| `probot_scheduler_manage` | Upsert proactive check-in slots or evaluate due triggers | 配置主动触达调度槽位或评估当前到期任务 |
| `probot_audit_console` | Inspect policy snapshot, mock outbound queue, and audit log | 查看策略快照、模拟发送队列与审计日志 |

---

## UI Notes | 自包含界面说明

`ui/index.html` is a zero-dependency single-file control console using the **SuperAI Minimalist B&W** aesthetic (`#FFFFFF` bg, `#F9FAFB` surface, `#E5E7EB` border, `#0F172A` primary ink/CTA, `#16A34A` metric accent) with five interactive tabs: Overview/Simulator, Extensions, Persona Blender, Scheduler, and Audit Console.

---

## CLI & API Examples | 命令行与 API 示例

```text
python -m src.superai_qq_pro_bot --list-tools

python -m src.superai_qq_pro_bot --state-file ./probot.json --tool probot_persona_blend --args '{"action":"blend","weights":{"calm-mentor":0.6,"witty-companion":0.4}}'

python -m src.superai_qq_pro_bot --state-file ./probot.json --tool probot_event_process --args '{"event":{"message_type":"group","group_id":"group-demo-01","user_id":"user-owner-01","message":"[CQ:at,qq=self] hello mentor"}}'
```

```python
from src.superai_qq_pro_bot import ProBotEngine

bot = ProBotEngine()
blend = bot.blend_personas({"calm-mentor": 0.7, "witty-companion": 0.3})
res = bot.process_event({"message_type": "group", "group_id": "group-demo-01", "user_id": "user-owner-01", "message": "Let us discuss python design"})
print(blend["dominant_persona"], res["reply"], res["dry_run"])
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
