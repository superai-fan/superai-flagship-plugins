# SuperAI QQ Companion · SuperAI QQ 伙伴桥接

[![License: MIT](https://img.shields.io/badge/license-MIT-0F172A.svg)](LICENSE)
[![Homepage](https://img.shields.io/badge/superai.fan-plugin-16A34A.svg)](https://superai.fan/plugins/superai-qq-companion)

**SuperAI QQ Companion** is an offline, pure Python 3.12 standard-library OneBot v11 protocol codec, allowlist & permission tier manager, group reply cadence engine, prompt-leak guard, and mockable session event router.

**SuperAI QQ 伙伴桥接** 是一个完全离线、基于纯 Python 3.12 标准库实现的 OneBot v11 协议编解码器、私聊/群白名单与权限分档管理器、群聊回复节奏与防刷屏策略引擎、提示词泄露清洗器以及可模拟会话路由。

> **Zero Real Credentials / Offline Mock Transport**: Contains no real account IDs, no tokens, no webhooks, and zero network imports. All IDs in documentation and tests are synthetic placeholders (e.g. `100001`, `2001`, `900001`).

---

## Architecture | 架构概览

```mermaid
flowchart LR
    A["OneBot v11 Event"] --> B["CQ Segment Decoder"]
    B --> C["Allowlist & Tier Gate (full / social / chat)"]
    C --> D["Group Cadence & Burst-Brake Policy"]
    D --> E["Outbound Shingle Leak Guard"]
    E --> F["Mock Local Bridge Action Envelope"]
```

---

## Key Features | 核心特性

| Feature | English | 中文说明 |
| --- | --- | --- |
| CQ-Code Codec | Bi-directional OneBot v11 CQ segment parser/encoder with full escaping & unescaping. | 双向 OneBot v11 CQ 消息段编解码与转义/反转义。 |
| Access & Tiering | Owner DM `full`, allowlisted groups/friends `social` (groups never exceed `social`), default `chat`. | 私聊主人 `full`、白名单群/好友 `social`（群永不越级）、未授权 `chat`。 |
| Reply Cadence | Mention, reply-to-bot, wake words, quiet hours, cooldown, hourly cap, burst brake, relevance scoring. | 支持 @、引用、唤醒词、静默时段、冷却、小时上限、防刷屏刹车与话题相关度。 |
| Leak Guard | 18/20-char normalized shingle fingerprint redacting leaked system prompt fragments while keeping normal text. | 基于 18/20 字符归一化分片指纹剔除泄露的系统提示片段。 |
| Event Simulator UI | Zero-dependency B&W workbench for config editing, CQ decoding, session tracking & event simulation. | 零依赖极简黑白工作台，支持配置编辑、CQ 解码、会话跟踪与事件模拟。 |

---

## MCP Tools | 工具列表

| Tool | Description | Required Args |
| --- | --- | --- |
| `companion_codec` | Decode CQ text into segments, encode segments to CQ text, or validate/build an OneBot v11 action envelope. | `operation` |
| `companion_check_access` | Evaluate allowlist membership, session permission tier, and sensitive action permissions. | `chat_kind`, `user_id` |
| `companion_decide_reply` | Evaluate group reply cadence policy (`must` / `engaged` / `interject` / `none`). | `text` |
| `companion_leak_guard` | Detect and strip leaked system/policy prompt fragments from outbound replies. | `outbound_text` |
| `companion_route_event` | Simulate end-to-end routing of an OneBot v11 event through access control, policy, leak guard, and mock dispatch. | `event` |
| `companion_status_config` | Validate and return normalized companion configuration and summary counters. | *(none)* |

---

## CLI & API Examples | 命令行与调用示例

```bash
# List all MCP tool specifications
python -m src.superai_qq_companion --list-tools

# Decode a CQ-code message into structured segments
python -m src.superai_qq_companion --tool companion_codec --args '{"operation":"decode","text":"[CQ:at,qq=2001] hello!"}'

# Evaluate group reply policy
python -m src.superai_qq_companion --tool companion_decide_reply --args '{"text":"hey companion","hour":14}'

# Route a mock OneBot v11 group event
python -m src.superai_qq_companion --tool companion_route_event --args '{"event":{"message_type":"group","user_id":"100002","group_id":"900001","raw_message":"[CQ:at,qq=2001] hi"}}'
```

---

## Interactive UI | 可视化界面

Open `ui/index.html` directly in any modern browser — no build step, server, or external network required:

- Edit synthetic owner/bot IDs, allowlists, wake words, quiet hours, and cooldown settings.
- Simulate group and private OneBot v11 events with live CQ segment chip decoding.
- Inspect access tier decisions, reply mode (`MUST`/`INTERJECT`/`QUIET`), mock outbound envelopes, and active session history.

---

## Compatibility & License | 兼容性与许可

- Compatible with SuperAI, MCP, and `dsh` plugin runtimes (`compat: ["superai", "mcp", "dsh"]`).
- Homepage: [https://superai.fan/plugins/superai-qq-companion](https://superai.fan/plugins/superai-qq-companion)
- Organization: [https://github.com/superai-fan](https://github.com/superai-fan)
- Portal: [https://superai.fan](https://superai.fan)
- Released under the [MIT License](LICENSE) — Copyright (c) 2026 SuperAI Open-Source Community.
