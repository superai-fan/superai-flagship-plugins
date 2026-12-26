# SuperAI Model Quota Hub / SuperAI 模型配额接入中心

> Generic multi-modal token-plan connector and sliding-window quota hub with default-off modality toggles, capability auto-fill, exponential backoff, and compact composer quota pills.
>
> 通用多模态模型令牌计划接入与滑动窗口配额中心：支持默认关闭的模态开关、视觉与思考等级自动补全、四窗口配额追踪、指数退避限流保护与紧凑型配额胶囊。

- **Plugin ID**: `superai-model-quota-hub`
- **Category**: `模型与账号接入`
- **Execution Mode**: `hybrid`
- **Compatibility**: `superai`, `mcp`, `dsh`
- **License**: MIT ([LICENSE](LICENSE))
- **Homepage**: <https://superai.fan/plugins/superai-model-quota-hub>
- **Registry**: <https://superai.fan>
- **Community**: <https://github.com/superai-fan>

---

## Architecture / 架构

```mermaid
flowchart LR
  Catalog["Multi-Modal Model Catalog"] --> AutoFill["Vision & Thinking-Level Auto-Fill"]
  Toggles["Default-Off Modality Toggles"] --> Gate["Usage & Backoff Gate"]
  Backoff["Exponential Backoff / Auth Park"] --> Gate
  Gate --> Windows["4 Sliding Quota Windows (5h / Weekly / Daily Img / Daily Video)"]
  Windows --> Pill["Composer Quota Pill Summary"]
  Windows --> UI["ui/index.html Quota Dashboard"]
```

---

## Key Features / 核心能力

1. **Default-Off Toggle Safety / 默认关闭开关保护**
   - `text_enabled`, `image_enabled`, and `video_enabled` all initialize to `false` so no modality activates unexpectedly.
2. **Automatic Capability Fill / 能力元数据自动补全**
   - Enriches catalog entries with `vision` support, `thinking_level` (`none`/`low`/`medium`/`high`), context window size, modalities, and `is_free` badge detection (`cost_multiplier == 0`).
3. **Four Sliding Quota Windows / 四窗口滑动配额追踪**
   - Tracks `requests_5h` (5-hour rolling), `requests_weekly` (7-day rolling), `images_daily` (24-hour rolling), and `videos_daily` (24-hour rolling) plus cumulative usage counters.
   - Reports utilization percentage, remaining allowance, earliest reset countdown, and status (`ok` / `warn` / `exhausted`).
4. **Exponential Backoff & Auth Refusal Park / 指数退避与认证拒绝停放**
   - Distinguishes transient rate-limit hits (exponential backoff respecting `retry_after_seconds`) from credential refusals (`LOGIN_REJECTED` / `VERIFICATION_REQUIRED`, parked for manual user action with zero blind retries).
   - Includes lightweight error text redaction to keep credentials out of diagnostics.
5. **Compact Composer Quota Pill & Local UI / 紧凑配额胶囊与本地面板**
   - Self-contained `ui/index.html` using SuperAI minimalist monochrome styling (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`).
   - Displays live quota pill preview, toggle switches, 4 window meters, model capability table, and simulation buttons.

---

## MCP Tool Specification / 工具列表

| Tool | Description (EN) | 描述 (ZH) |
| --- | --- | --- |
| `quota_list_models` | List multi-modal models with auto-filled vision, thinking level, and pricing flags. | 列出多模态模型及自动补全的视觉、思考等级与免费标识。 |
| `quota_configure_toggles` | Update default-off text/image/video toggles and optional quota window limits. | 更新文本/图像/视频开关与可选配额窗口上限。 |
| `quota_record_usage` | Enforce toggle, backoff, and window gates then record a usage event. | 校验开关、退避与配额窗口后记录一次调用消耗。 |
| `quota_status` | Return all 4 sliding quota windows, cumulative totals, backoff state, and pill text. | 查询四窗口配额、累计用量、退避状态与输入框胶囊文案。 |
| `quota_handle_rate_limit` | Record rate-limit or credential refusal events and manage exponential backoff recovery. | 记录限流或凭据拒绝事件并管理指数退避或恢复。 |

---

## CLI & Python Examples / 命令行与 Python 示例

```bash
# List MCP tool definitions
python -m src.superai_model_quota_hub --list-tools

# Inspect current quota windows and pill text
python -m src.superai_model_quota_hub --tool quota_status --args '{}'

# Enable text modality and check updated state
python -m src.superai_model_quota_hub --tool quota_configure_toggles --args '{"state_path":"./quota.json","text_enabled":true}'
```

```python
from src import handle_tool

status = handle_tool("quota_status", {})
print(status["composer_pill"])
```

---

## Zero-Trust Guarantee / 零信任声明

This package uses pure Python 3.12 standard library modules only. It contains no outbound network clients, no embedded credentials, and no account-specific endpoints.

本插件仅依赖 Python 3.12 标准库，不包含任何外发网络客户端、硬编码凭据或特定账号端点。

---

## License / 许可证

Released under the **MIT License**. Copyright (c) 2026 SuperAI Open-Source Community.
