# SuperAI Vision Router / SuperAI 视觉路由引擎

> Capability-aware multimodal fallback routing, strict local-only privacy enforcement, circuit-breaker resilience, and pure-stdlib pixel utilities for visual agents.
>
> 面向视觉智能体的能力感知降级路由、严格本地隐私策略、分后端熔断保护与纯标准库像素级分析工具。

- **Plugin ID**: `superai-vision-router`
- **Category**: `视觉与多模态`
- **Execution Mode**: `hybrid`
- **Compatibility**: `superai`, `mcp`, `dsh`
- **License**: MIT ([LICENSE](LICENSE))
- **Homepage**: <https://superai.fan/plugins/superai-vision-router>
- **Registry**: <https://superai.fan>
- **Community**: <https://github.com/superai-fan>

---

## Architecture / 架构

```mermaid
flowchart LR
  Req["Vision / OCR Task"] --> Policy["Local-Only Privacy Gate"]
  Policy --> Breaker["Per-Backend Circuit Breaker"]
  Breaker --> Router["Capability + Latency Router"]
  Router --> Plan["Ordered Fallback Chain"]
  Fail["Backend Error"] --> Classify["Failure Classifier"]
  Classify --> Breaker
  Pixels["RGB Pixel Grids"] --> Utils["Crop / Histogram / Grid Diff"]
```

---

## Key Features / 核心能力

1. **Strict Local-Only Privacy Gate / 严格本地隐私模式**
   - When `local_only=true`, remote backends (`is_local=false`) are strictly blocked so image payloads never leave the local host.
   - Returns an explicit `PRIVACY_BLOCKED` reason if no local backend satisfies the request.
2. **Latency-Weighted & Capability-Aware Routing / 延迟加权与能力感知路由**
   - Supports `ordered` mode (deterministic configured priority) and `auto` mode (ranks backends by capability score, latency penalty, and observed success rate).
   - Tracks per-turn failed backends to short-circuit hopeless retries immediately.
3. **Per-Backend Circuit Breakers / 分后端熔断器**
   - Distinct cooldown windows for `AUTH` (key-fingerprint-aware), `RATE_LIMIT` (`retry_after`-aware), `QUOTA`, `TIMEOUT`, and `SERVER` failures.
   - Atomic JSON state persistence with zero side effects on source assets.
4. **Structured Failure Classification / 结构化故障分类**
   - Classifies numeric status codes, error codes, and message strings into `AUTH`, `RATE_LIMIT`, `TIMEOUT`, `SERVER`, `INVALID_REQUEST`, `NETWORK`, `QUOTA`, `REGION`, `POLICY`, `NO_ADAPTER`, `REPETITION`, or `OTHER` without backtracking regexes.
5. **Pure-Stdlib Pixel Utilities / 纯标准库像素工具**
   - Region cropping with coordinate-frame scaling (`crop_region`).
   - Dominant color histogram with hex codes, share percentages, and Rec. 709 luminance (`color_histogram`).
   - Spatial `grid_n x grid_n` pixel difference heatmap analysis (`pixel_diff_grid`).
   - Overlapping vertical chunk planner for long-screenshot OCR routing (`plan_ocr_chunks`).

---

## MCP Tool Specification / 工具列表

| Tool | Description (EN) | 描述 (ZH) |
| --- | --- | --- |
| `vision_route_plan` | Build a privacy-enforced, capability- and latency-weighted fallback chain (plus optional OCR chunk plan). | 构建隐私受控、能力与延迟加权的视觉后端降级链（可选 OCR 分块计划）。 |
| `vision_breaker_status` | Inspect, trip, clear, or reset per-backend circuit breaker state. | 查询、记录故障/成功或重置分后端熔断状态。 |
| `vision_classify_failure` | Classify a backend failure into a structured taxonomy with cooldown and retry guidance. | 将后端异常分类为结构化故障类型并给出冷却与重试建议。 |
| `vision_crop_region` | Validate, rescale, and optionally slice a pixel bounding box `[x1, y1, x2, y2]`. | 校验、重映射并可选裁剪 `[x1, y1, x2, y2]` 像素区域。 |
| `vision_color_histogram` | Compute dominant hex colors, share percentages, and luminance metrics from RGB pixels. | 从 RGB 像素数组计算主色十六进制值、占比与亮度统计。 |
| `vision_pixel_diff` | Compare two RGB pixel grids and rank worst `grid_n x grid_n` diff hotspot cells. | 对比两组 RGB 像素网格并排序最显著的 `grid_n x grid_n` 差异区域。 |

---

## CLI & Python Examples / 命令行与 Python 示例

```bash
# List MCP tool definitions
python -m src.superai_vision_router --list-tools

# Plan a strict local-only OCR route
python -m src.superai_vision_router --tool vision_route_plan --args '{"task":"ocr","local_only":true,"mode":"auto","backends":[{"id":"local-ocr","is_local":true,"latency_ms":120,"capabilities":{"ocr":0.94}},{"id":"cloud-vlm","is_local":false,"latency_ms":850,"capabilities":{"ocr":0.96}}]}'

# Classify a rate-limit error
python -m src.superai_vision_router --tool vision_classify_failure --args '{"status":429,"message":"Too many requests","retry_after_seconds":45}'
```

```python
from src import handle_tool

plan = handle_tool(
    "vision_route_plan",
    {
        "task": "grounding",
        "local_only": False,
        "mode": "auto",
        "backends": [
            {"id": "edge-vlm", "is_local": True, "latency_ms": 180, "capabilities": {"grounding": 0.88}},
            {"id": "cloud-pro", "is_local": False, "latency_ms": 600, "capabilities": {"grounding": 0.95}},
        ],
    },
)
print(plan["primary"], plan["fallback_chain"])
```

---

## Zero-Trust Guarantee / 零信任声明

This package uses pure Python 3.12 standard library modules only. It contains no outbound network clients, no dynamic code execution, and no embedded credentials. External image routing only occurs when a host runtime explicitly supplies an adapter and `local_only` is `false`.

本插件仅依赖 Python 3.12 标准库，不包含任何外发网络客户端、动态代码执行或硬编码凭据。

---

## License / 许可证

Released under the **MIT License**. Copyright (c) 2026 SuperAI Open-Source Community.
