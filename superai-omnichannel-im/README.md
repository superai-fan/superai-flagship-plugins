# SuperAI Omnichannel IM / SuperAI 全渠道消息网关

[SuperAI Registry](https://superai.fan) · [Plugin Page](https://superai.fan/plugins/superai-omnichannel-im) · [GitHub](https://github.com/superai-fan)

> Pure Python 3.12 stdlib 10-platform omnichannel IM gateway featuring envelope normalization, smart chunking, safe retry/backoff, SHA-256 deduplication, allowlist policies, priority routing rules, proactive push scheduling, and a standalone delivery monitor UI.
>
> 零依赖纯 Python 3.12 标准库十平台全渠道消息网关，提供统一信封转换、智能分片、安全指数退避重试、SHA-256 去重、访问白名单、优先级路由规则、主动推送调度与投递监控面板。

## Overview / 概览

`superai-omnichannel-im` abstracts ten messaging platforms behind one deterministic envelope and routing model: **WeChat, Feishu, WeCom, DingTalk, QQ, Telegram, WhatsApp, Slack, Discord, and Matrix**. No external HTTP clients, tokens, or webhooks are bundled.

`superai-omnichannel-im` 将微信、飞书、企微、钉钉、QQ、Telegram、WhatsApp、Slack、Discord 与 Matrix 十个消息平台抽象为统一的信封与路由模型，零外链、零硬编码凭证。

## Architecture / 架构

```text
superai-omnichannel-im/
├── superai-plugin.json            # Strict v2 manifest (14 fields)
├── LICENSE                        # MIT License
├── README.md                      # Bilingual documentation
├── src/
│   ├── __init__.py                # Package exports
│   └── superai_omnichannel_im.py  # 10-platform gateway engine, MCP dispatch & CLI
├── ui/
│   └── index.html                 # Self-contained gateway, router & monitor dashboard
└── tests/
    └── test_superai_omnichannel_im.py
```

- **Execution Mode / 执行模式**: `hybrid`
- **Category / 分类**: `通知与集成`
- **Compatibility / 兼容性**: `["superai", "mcp", "dsh"]`
- **Dependencies / 依赖**: None (pure Python 3.12 standard library; zero external UI assets)

## Supported Platforms / 支持的十个平台

| Platform ID | Display Name | Transport | Max Chunk | Capabilities |
| --- | --- | --- | --- | --- |
| `wechat` | WeChat | `long_poll` | `1800` | file |
| `feishu` | Feishu | `persistent_ws` | `4000` | stream, thread, file, voice |
| `wecom` | WeCom | `persistent_ws` | `2048` | stream, file |
| `dingtalk` | DingTalk | `stream_card` | `4000` | stream, file |
| `qq` | QQ | `persistent_ws` | `2000` | file |
| `telegram` | Telegram | `long_poll` | `4096` | stream, thread, file |
| `whatsapp` | WhatsApp | `linked_session` | `4096` | stream, file |
| `slack` | Slack | `socket_mode` | `4000` | stream, thread, file |
| `discord` | Discord | `gateway_ws` | `2000` | stream, thread, file |
| `matrix` | Matrix | `cs_long_poll` | `8000` | stream, thread, file |

## MCP Tools / 工具列表

| Tool | Description (EN) | 说明 (中文) |
| --- | --- | --- |
| `im_list_platforms` | List all 10 platform adapters with chunk limits and route schemas. | 列出全部十个平台适配器、分片限制与目标路由字段。 |
| `im_normalize_message` | Normalize inbound message, deduplicate, and apply access policy. | 标准化入站消息、SHA-256 去重并执行白名单/@提及策略。 |
| `im_route_message` | Match normalized envelope against priority-ordered routing rules. | 按优先级匹配路由规则，决定目标代理与回复模式。 |
| `im_chunk_and_plan` | Chunk outbound text and build safe retry/backoff schedules. | 按平台字符上限分片并生成安全的重试/退避计划。 |
| `im_schedule_push` | Validate target route and dispatch/queue proactive push with quiet hours. | 校验主动推送目标并支持免打扰时段与幂等键。 |
| `im_delivery_status` | Return delivery monitor counters, per-platform stats, and recent log. | 返回投递监控计数、分平台统计与最近日志。 |

## CLI & Python Usage / 命令行与调用示例

### List tools / 列出工具

```bash
python -m src.superai_omnichannel_im --list-tools
```

### Chunk & plan retries / 分片与重试规划

```bash
python -m src.superai_omnichannel_im --tool im_chunk_and_plan --args '{"platform":"wechat","text":"Hello world","failure_kind":"definite","max_attempts":3}'
```

### Schedule proactive push / 调度主动推送

```bash
python -m src.superai_omnichannel_im --tool im_schedule_push --args '{"platform":"feishu","bot_id":"bot_demo","target_id":"release-alerts","target_type":"group","route":{"chatId":"group_01"},"text":"Build succeeded."}'
```

### Python API

```python
from src import handle_tool

platforms = handle_tool("im_list_platforms")
print(platforms["count"])  # 10
```

## UI Dashboard Notes / 界面说明

Open `ui/index.html` directly in any browser:

- SuperAI minimalist black-and-white palette (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`).
- Interactive 10-platform adapter grid with capability tags and click-to-filter support.
- Proactive push composer with quiet-hours simulation and idempotency testing.
- Priority routing rules tester, SVG delivery volume chart, and live delivery monitor table.

## Security & Zero-Trust / 安全与零信任

- Zero network imports, zero external webhooks/URLs, zero tokens or phone/account identifiers.
- Uncertain deliveries never trigger blind automatic retries to prevent duplicate messages.
- Verified with strict zero-trust static auditing (`RED=0`).

## License / 许可证

Released under the [MIT License](LICENSE). Copyright (c) 2026 SuperAI Open-Source Community.
