# SuperAI Windows Computer Use | SuperAI 桌面自动化桥接

Safe Windows desktop automation planning bridge with UIA element tree querying, runtime ID TTL caching, multi-monitor DPI coordinate scaling, OCR bounding-box matching, screenshot region planning, and sensitive-window confirmation gates.

安全的桌面自动化规划桥接引擎，提供界面元素树查询与时效缓存、多屏 DPI 坐标缩放、OCR 边界框匹配、截图区域规划与敏感窗口确认门禁。

- **Plugin ID**: `superai-win-computer-use`
- **Category**: `WSL 与 Windows 互操作`
- **Mode**: `local_bridge` (`superai`, `mcp`, `dsh`)
- **Homepage**: https://superai.fan/plugins/superai-win-computer-use
- **License**: MIT — Copyright (c) 2026 SuperAI Open-Source Community
- **Dependencies**: Zero third-party Python dependencies (pure Python 3.12 stdlib, zero shell/network calls)

---

## Backends & Safety Design | 抽象后端与安全模型

All operations target abstract adapter identifiers (`win-uia-backend`, `win-input-bridge`, `ocr-engine`) with dry-run planning enabled by default:

1. **Blocked Windows (`E_BLOCKED_WINDOW`)**: Refuses automation on elevation prompts, security prompts, password managers, secret reveal dialogs, and approval gates.
2. **Confirmation-Gated Windows (`E_CONFIRM_REQUIRED`)**: Banking/checkout, privacy/account/security settings, email send, and delete confirmations require explicit `confirm=true`.
3. **Runtime ID TTL Cache**: Observation caches element runtime IDs with window/process ownership and a 5-minute TTL; stale IDs return `E_STALE_ELEMENT_ID`.
4. **Rate Limiting & Quiet Lease**: Tracks actions per minute and tags background observations/UIA element operations separately from foreground input actions.

## MCP Tool Surface | 工具列表

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `wcu_observe` | Query UIA element tree with depth/node caps & TTL cache | 带深度/节点上限与时效缓存的元素树查询 |
| `wcu_ocr_match` | Match text across OCR bounding boxes w/ confidence filter | OCR 文本边界框匹配与中心坐标计算 |
| `wcu_scale_coords` | DPI scaling & screenshot pixel-to-screen mapping | DPI 缩放与截图坐标逆映射 |
| `wcu_plan_capture` | Capture region planner with downscale & grid tiling | 截图区域、缩放比例与分块规划 |
| `wcu_action` | Guarded action envelope builder & dry-run executor | 受安全门禁保护的动作信封构建与预演执行 |
| `wcu_ledger` | Inspect status, monitors, cache count & recent ledger | 查询状态、显示器信息与审计台账 |

## CLI Usage | 命令行示例

```bash
python -m src.superai_win_computer_use --list-tools
python -m src.superai_win_computer_use --tool wcu_scale_coords --args '{"x":500,"y":300,"source_scale":1.0,"target_scale":1.5}'
python -m src.superai_win_computer_use --tool wcu_action --args '{"action":"click","x":240,"y":180,"window_title":"Editor"}'
```

## Verification | 测试

```bash
python -m pytest -q
```

Part of the SuperAI Open-Source Community (https://superai.fan | https://github.com/superai-fan). MIT Licensed.
