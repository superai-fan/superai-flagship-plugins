# SuperAI Windows MCP Bridge · SuperAI Windows MCP 桌面桥接

[![License: MIT](https://superai.fan)](https://superai.fan/plugins/superai-windows-mcp)

Zero-trust MCP JSON-RPC 2.0 bridge engine for Windows desktop automation in pure Python 3.12 standard library.

基于纯 Python 3.12 标准库实现的零信任 Windows 桌面自动化 MCP 桥接引擎，无外部依赖、无网络请求、无子进程调用。

---

## Overview / 概述

**English**  
`superai-windows-mcp` provides the protocol codec, tool catalog, permission controls, rate limiter, retry planner, and mockable dispatcher for a desktop automation bridge (`win-mcp-bridge`). It starts **disabled by default** so an agent never accesses desktop controls until explicitly enabled, keeps sensitive lifecycle tools excluded unless opted in, and supports per-session lazy tool revelation to save prompt context.

**中文**  
`superai-windows-mcp` 为桌面自动化桥接（`win-mcp-bridge`）提供完整的 MCP JSON-RPC 2.0 协议编解码、分层工具目录、默认关闭的硬开关、按会话懒加载暴露、风险分级门禁、滑动窗口限流、超时重试退避规划以及可模拟调度执行器。

---

## Architecture / 架构

```mermaid
flowchart LR
    REQ["MCP JSON-RPC 2.0 Request\n协议请求信封"] --> SW["Hard Switch & Exclusion\n默认关闭硬开关 / 排除表"]
    SW --> LAZY["Lazy Tool Revelation\n按会话懒加载校验"]
    LAZY --> RISK["Risk-Tier Gate\n风险分级与确认门禁"]
    RISK --> RATE["Sliding-Window Limiter\n滑动窗口限流"]
    RATE --> DISP["Mockable Bridge Dispatcher\n可模拟桥接执行器"]
    DISP --> AUD["Redacted Audit Log\n脱敏审计日志"]
```

---

## Key Features / 核心特性

- **Safe-Default Hard Switch**: `desktop_enabled` boots `false`. Every dispatch call is rejected until explicitly enabled.
- **Lazy Per-Session Tool Revelation**: Exposes only a compact discovery entry until the session reveals specific capabilities via query or explicit names.
- **Risk-Tier Permission Gate**: Classifies 15 bridge tools (`snapshot`, `screenshot`, `click`, `type_text`, `drag`, `scroll`, `clipboard-adapter`, `process-catalog`, `config-store-hive`, `app_launch`, `window_ops`, etc.) across `low` / `medium` / `high` tiers; enforces `max_risk_tier` ceiling and explicit `confirmed=true` for high-risk actions.
- **Default Exclusions**: `app_launch`, `process_stop`, and `config_write` ship excluded by default; `control_status` is pinned as always-keepable for loop diagnostics.
- **JSON-RPC 2.0 Codec**: Validates and encodes `initialize`, `tools/list`, and `tools/call` stdio bridge frames with structured error codes (`-32700`, `-32600`, `-32601`, `-32602`).
- **Rate Limiter & Retry Planner**: Sliding-window per-minute throttle plus exponential backoff retry schedule distinguishing retryable vs non-retryable bridge errors.
- **Zero-Trust Ready**: Pure Python stdlib, no network or system-binary invocations, sensitive payload redaction in audit records.

---

## MCP Tools / 工具清单

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `win_mcp_catalog` | List, filter, reveal per session, exclude, or include bridge tools | 查询、筛选、按会话暴露、排除或启用桥接工具 |
| `win_mcp_policy` | Configure hard switch, risk ceiling, lazy mode, rate limit, scale, and timeouts | 配置硬开关、风险上限、懒加载、限流、截图缩放与超时参数 |
| `win_mcp_codec` | Encode or decode MCP JSON-RPC 2.0 bridge envelopes | 编解码 MCP JSON-RPC 2.0 协议信封 |
| `win_mcp_dispatch` | Execute a tool call through all safety gates via mockable dispatcher | 经全部安全门禁与模拟执行器调度桌面工具 |
| `win_mcp_retry_plan` | Compute exponential backoff retry plan for bridge errors | 计算瞬时/不可重试错误的退避重试计划 |
| `win_mcp_doctor` | Inspect switch state, tool counts, policy, rate usage, and audit log | 输出开关状态、工具统计、策略、限流占用与审计诊断 |

---

## CLI & Python Usage / 命令行与 API 示例

### List MCP Tool Spec

```sh
python src/superai_windows_mcp.py --list-tools
```

### Doctor Check, Enable Switch & Dispatch

```sh
python src/superai_windows_mcp.py --tool win_mcp_doctor --args '{}'

python src/superai_windows_mcp.py --store bridge_state.json --tool win_mcp_policy --args '{"desktop_enabled":true,"lazy_tools":false}'

python src/superai_windows_mcp.py --store bridge_state.json --tool win_mcp_dispatch --args '{"tool_name":"snapshot","session_id":"s1","arguments":{"max_elements":200}}'
```

### Python API

```python
from src.superai_windows_mcp import WindowsMcpBridgeEngine, handle_tool

engine = WindowsMcpBridgeEngine()
handle_tool("win_mcp_policy", {"desktop_enabled": True}, engine=engine)
handle_tool("win_mcp_catalog", {"action": "reveal", "session_id": "s1", "query": "snapshot"}, engine=engine)
res = handle_tool("win_mcp_dispatch", {"tool_name": "snapshot", "session_id": "s1"}, engine=engine)
print(res["ok"], res["adapter"], res["request_digest"])
```

---

## License & Links / 许可与链接

- License: [MIT](LICENSE) (`Copyright (c) 2026 SuperAI Open-Source Community`)
- Homepage: https://superai.fan/plugins/superai-windows-mcp
- Platform: https://superai.fan
- Repository: https://github.com/superai-fan
