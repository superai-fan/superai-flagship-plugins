# SuperAI Mobile Sync Bridge (`superai-mobile-sync-bridge`)

**Homepage:** <https://superai.fan/plugins/superai-mobile-sync-bridge> · **Community:** <https://superai.fan> · **Source:** <https://github.com/superai-fan> · **License:** MIT

A zero-dependency, pure Python 3.12 standard-library **LAN and mesh live-sync HTTP/SSE/WebSocket bridge engine** featuring ephemeral pairing token rotation, constant-time verification, SSE/WS frame codecs, a bounded cursor replay buffer, origin allowlist validation, and a self-contained B&W workbench UI.

一个零外部依赖、基于纯 Python 3.12 标准库的**局域网与组网实时同步 HTTP/SSE/WebSocket 桥接引擎**，提供临时配对令牌轮换、恒定时间校验、SSE/WS 帧编解码、游标回放环形缓存、来源白名单防护及自包含极简黑白控制台界面。

---

## Overview | 概述

- **Ephemeral Pairing Tokens**: generated dynamically at runtime (`secrets.token_urlsafe`), verified in constant time (`hmac.compare_digest`), and displayed only as redacted previews/digests. Supports grace-window token rotation for seamless reconnects.
- **Entry-Route Token Exchange**: exchanges persistent pairing tokens for live session tokens strictly on allowed entry paths (`/`, `/connect`).
- **SSE & WebSocket Codecs**: deterministic encoders/decoders with CRLF header guards and payload size caps.
- **Bounded Cursor Replay Buffer**: lets reconnecting mobile clients recover missed frames from `last_cursor` and signals `cursor_expired` when a reset is needed.
- **Zero-Trust Route Policy**: rejects path traversal, bare `*` origins, disallowed headers, and bursts exceeding the sliding-window rate limiter.
- **Heartbeat Tracking**: classifies paired devices as `online`, `stale`, or `offline` with zero network imports.

---

## Architecture | 架构设计

```mermaid
flowchart LR
    A["Mobile / Mesh Client"] --> B["Origin Allowlist & Rate Limiter"]
    B --> C["Token Exchange (constant-time)"]
    C --> D["Header Sanitizer & Route Policy"]
    D --> E["Replay Ring Buffer (SSE / WS Codecs)"]
    E --> F["Heartbeat Tracker & Device Registry"]
```

---

## MCP Tools | MCP 工具清单

| Tool Name | Purpose (EN) | 功能说明 (中文) |
| --- | --- | --- |
| `bridge_pair_device` | Pair a mobile/mesh device or rotate the pairing token | 配对移动端/组网设备或执行令牌宽限轮换 |
| `bridge_route_check` | Validate proxy path, origin allowlist, headers, and token swap | 校验代理路径、来源白名单、请求头清洗与令牌交换 |
| `bridge_publish_event` | Publish an event and encode SSE/WebSocket frames | 发布实时同步事件并编码为 SSE/WS 帧 |
| `bridge_resume_sync` | Replay missed events after a client's `last_cursor` | 根据客户端 `last_cursor` 回放断线期间错过的事件 |
| `bridge_heartbeat` | Record a heartbeat and update device liveness state | 记录设备心跳并刷新在线/过期/离线状态 |
| `bridge_status` | Inspect bridge config, masked token meta, and device table | 查看桥接配置、脱敏令牌元数据与已配对设备表 |

---

## UI Notes | 自包含界面说明

`ui/index.html` is a zero-dependency single-file workbench adhering to the **SuperAI Minimalist B&W** aesthetic (`#FFFFFF` bg, `#F9FAFB` surface, `#E5E7EB` border, `#0F172A` primary ink/CTA, `#16A34A` metric accent) with bridge config, token rotation preview, connected devices list, and live SSE/WS replay inspector.

---

## CLI & API Examples | 命令行与 API 示例

```text
python -m src.superai_mobile_sync_bridge --list-tools

python -m src.superai_mobile_sync_bridge --state-file ./bridge.json --tool bridge_publish_event --args '{"channel":"session","event_type":"update","payload":{"turn":1}}'

python -m src.superai_mobile_sync_bridge --state-file ./bridge.json --tool bridge_resume_sync --args '{"last_cursor":0}'
```

```python
from src.superai_mobile_sync_bridge import MobileSyncBridge

bridge = MobileSyncBridge()
tok = bridge.issue_pairing_token_for_test()
bridge.pair_device("dev-a", "Phone A", "phone.mesh.example", tok, transport="mesh")
pub = bridge.publish_event("session", "update", {"turn": 1})
replay = bridge.resume_from_cursor(0)
print(pub["event"]["event_id"], replay["replayed_count"])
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
