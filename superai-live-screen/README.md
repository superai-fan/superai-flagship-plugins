# SuperAI Live Screen / SuperAI 实时视屏分析

[SuperAI Registry](https://superai.fan) · [Plugin Page](https://superai.fan/plugins/superai-live-screen) · [GitHub](https://github.com/superai-fan)

> Pure Python 3.12 stdlib frame-delta detector, dark-scene normalizer, causal keyframe gate, deduplicator, threshold tuner, and contact-sheet packer with a self-contained visual studio UI.
>
> 零依赖纯 Python 3.12 标准库实时画面分析引擎，提供 HSV/MAD/SSIM 帧差评分、暗场亮度归一与黑边补偿、因果式关键帧门控、去重、阈值调优与拼图排布，并内置零外链可交互预览面板。

## Overview / 概览

`superai-live-screen` turns noisy continuous screen or camera streams into compact, high-signal contact sheets so vision models only pay tokens for frames where the visual state genuinely changed.

`superai-live-screen` 将连续的屏幕或摄像头画面流浓缩为高信息密度的关键帧拼图，仅保留画面真正发生变化的时刻，显著降低多模态 Token 消耗。

## Architecture / 架构

```text
superai-live-screen/
├── superai-plugin.json          # Strict v2 manifest (14 fields)
├── LICENSE                      # MIT License
├── README.md                    # Bilingual documentation
├── src/
│   ├── __init__.py              # Package exports
│   └── superai_live_screen.py   # Pure stdlib frame-delta & packing engine + CLI
├── ui/
│   └── index.html               # Self-contained delta timeline, tuner & sheet preview UI
└── tests/
    └── test_superai_live_screen.py
```

- **Execution Mode / 执行模式**: `local_bridge`
- **Category / 分类**: `视觉与多模态`
- **Compatibility / 兼容性**: `["superai", "mcp", "dsh"]`
- **Dependencies / 依赖**: None (pure Python 3.12 standard library; zero external UI assets)

## Key Features / 核心功能

- **Multi-Metric Frame Differencing / 多指标帧差评分**: Combines circular-hue weighted HSV absolute difference, luminance MAD, and SSIM structural similarity to catch equiluminant color shifts that pure luminance diffs miss.
- **Dark-Scene & Letterbox Normalization / 暗场与黑边补偿**: Applies clamped brightness gain (up to `1.85x`) only above a configurable noise floor so dim scenes remain detectable without amplifying static sensor noise.
- **Causal Keyframe Gating & Dedup / 因果关键帧门控与去重**: Filters frames using cut threshold, cooldown gap, heartbeat keepalive, 64-bit perceptual signature Hamming distance, and sliding-window EMA density tiers (`1..8`) with hysteresis.
- **Contact-Sheet Layout Packer / 拼图排布器**: Packs keyframes into canvases via either **Shelf Pack** (`UNIT = 840 = lcm(1..8)` variable tiers) or **Aspect Grid** (minimizing `|ln(ratio)| + holes/n` while matching orientation).
- **Threshold Sweep Calibration / 阈值扫描调优**: Evaluates candidate cut thresholds against a frame sequence to recommend the best threshold for a target keep ratio.

## MCP Tools / 工具列表

| Tool | Description (EN) | 说明 (中文) |
| --- | --- | --- |
| `screen_diff_frames` | Score two RGB/grayscale frames with HSV diff, MAD, SSIM, and normalization. | 计算两帧间的 HSV 差异、MAD、SSIM 与暗场/黑边归一评分。 |
| `screen_gate_keyframes` | Gate, deduplicate, and assign density tiers (`1..8`) across a frame stream. | 对帧序列执行门控、去重、心跳保活与密度分档（1..8）。 |
| `screen_pack_sheet` | Pack keyframes into contact-sheet pages (`shelf` or `grid` mode). | 将关键帧排布为拼图画布（变尺寸货架模式或等比网格模式）。 |
| `screen_tune_thresholds` | Sweep candidate thresholds and recommend the closest target keep ratio. | 扫描候选阈值并推荐最接近目标保留率的参数。 |
| `screen_parse_region` | Parse `"x,y,w,h"` region strings and compute aspect-preserving cell sizes. | 解析 `"x,y,w,h"` 抓屏区域并计算等比单格尺寸与 Token 估算。 |
| `screen_run_pipeline` | Execute end-to-end gating, packing, and vision token-savings report. | 执行端到端门控、拼图排布与视觉 Token 节省报告。 |

## CLI & Python Usage / 命令行与调用示例

### List tools / 列出工具

```bash
python -m src.superai_live_screen --list-tools
```

### Parse region / 解析区域

```bash
python -m src.superai_live_screen --tool screen_parse_region --args '{"region":"0,0,1080,1920","quality":"high"}'
```

### Run pipeline / 运行端到端流水线

```bash
python -m src.superai_live_screen --tool screen_run_pipeline --args '{"cut_threshold":12,"layout_mode":"shelf","frames":[{"label":"F1","timestamp":0,"score":0},{"label":"F2","timestamp":0.5,"score":1.2},{"label":"F3","timestamp":1.0,"score":21.5}]}'
```

### Python API

```python
from src import handle_tool

result = handle_tool(
    "screen_parse_region",
    {"region": "100,80,1280,720", "quality": "standard"},
)
print(result["cell_width"], result["cell_height"])
```

## UI Dashboard Notes / 界面说明

Open `ui/index.html` directly in any browser (zero server or build step):

- SuperAI minimalist black-and-white palette (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`).
- Interactive **Threshold Tuner** sliders (`Cut Threshold`, `Noise Floor`, `Min Gap`, `Heartbeat`) plus **Auto-Tune**.
- **SVG Frame-Delta Timeline** with live hover tooltips, threshold line, and kept/dropped color coding.
- **SVG Contact-Sheet Preview** supporting multi-page navigation and `Shelf Pack` / `Aspect Grid` switching.
- **Load Pipeline JSON** dialog for inspecting real `--tool screen_run_pipeline` output locally.

## Security & Zero-Trust / 安全与零信任

- Zero network imports, zero external binaries, zero subprocess calls, zero dynamic execution.
- Verified with strict zero-trust static auditing (`RED=0`).

## License / 许可证

Released under the [MIT License](LICENSE). Copyright (c) 2026 SuperAI Open-Source Community.
