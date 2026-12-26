# SuperAI Aurora Theme / SuperAI 极光霓虹主题

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Zero-Trust Verified](https://img.shields.io/badge/Zero--Trust-Verified-16A34A.svg)](https://superai.fan/plugins/superai-theme-aurora)

> Official SuperAI curated `local_bridge` theme plugin (`compat: ["superai", "mcp", "dsh"]`).  
> SuperAI 官方精选原创极光翠绿主题插件（零二进制资源、零外部依赖，纯 CSS + 内联 SVG 极光视觉 + Python 3.12 标准库令牌引擎）。

---

## Overview / 简介

**English**:  
**SuperAI Aurora Theme** delivers an original neon Aurora Emerald visual system built exclusively with pure CSS gradients and generative inline SVG ribbons — zero image/video binaries, zero external CDNs. It pairs **obsidian (`#090D16`)** with **luminescent emerald (`#34D399` / `#10B981`)** plus a crisp **Glacier Dawn** light variant, backed by a deterministic Python stdlib engine for WCAG 2.1 contrast auditing, HLS accent harmonization, splash-timeline validation, and CSS/JSON token export.

**中文**：  
**SuperAI 极光霓虹主题**是一套 100% 原创的纯 CSS 与矢量 SVG 极光视觉系统，零二进制壁纸、零外部字体/CDN。内置**深邃黑曜（`#090D16`）+ 极光翠绿（`#34D399` / `#10B981`）**主配色、午夜薄荷及**冰川晨曦浅色变体**，并提供 WCAG 2.1 对比度审计、主色相协调算法、开屏动画时间线校验与 CSS/JSON 令牌导出。

---

## Features / 核心特性

- **3 Original Presets**: `aurora-emerald` (dark neon), `midnight-mint` (deep cyan-mint), and `glacier-dawn` (high-readability light variant).
- **Generative SVG Aurora UI**: [ui/index.html](ui/index.html) features layered radial aurora glow, animated SVG ribbons, seeded ambient orbs (`off` / `sparse` / `drift` / `luminous`), skippable launch splash preview, live token customizer, and instant WCAG 2.1 contrast table.
- **WCAG 2.1 Contrast Auditor**: Exact relative-luminance math grading foreground/background token pairs (`AAA` / `AA` / `AA-large` / `FAIL`).
- **Accent Hue Harmonizer**: Computes cohesive primary/bright/deep/analogous/complementary colors and auto-picks the highest-contrast button ink.
- **Injection-Safe Export**: Emits `--sa-*` CSS custom properties or structured JSON bundles while blocking unsafe CSS sequences.

---

## MCP Tools / 工具列表

| Tool Name | Purpose / 说明 |
|---|---|
| `theme_list_presets` | List all 3 Aurora presets and ambient particle density tiers. |
| `theme_audit_contrast` | Audit preset or custom color tokens against WCAG 2.1 AA/AAA thresholds. |
| `theme_harmonize_accent` | Generate a cohesive accent palette and optimal ink color from any hex seed. |
| `theme_export_bundle` | Export validated CSS custom properties or JSON bundle with optional overrides. |
| `theme_validate_splash` | Validate launch splash keyframes, duration bounds, and reduced-motion safety. |
| `theme_preview_particles` | Generate deterministic seeded SVG ambient orb coordinates for a density tier. |

---

## CLI & Python Usage / 使用示例

```bash
python src/superai_theme_aurora.py --list-tools

python src/superai_theme_aurora.py --tool theme_audit_contrast --args '{"preset_id":"aurora-emerald"}'

python src/superai_theme_aurora.py --tool theme_export_bundle --args '{"preset_id":"glacier-dawn","format":"css","particle_tier":"sparse"}'
```

```python
from src.superai_theme_aurora import audit_wcag_contrast, export_theme, harmonize_accent_hue, THEME_PRESETS

audit = audit_wcag_contrast(THEME_PRESETS["aurora-emerald"]["colors"])
assert audit["pass_aa_all"] is True

palette = harmonize_accent_hue("#10B981", polarity="dark")
bundle = export_theme("midnight-mint", fmt="css", particle_tier="drift")
```

### Tests / 测试

```bash
python -m pytest -q
```

---

## Links & License / 链接与许可

- Homepage: https://superai.fan/plugins/superai-theme-aurora
- Platform: https://superai.fan
- GitHub: https://github.com/superai-fan
- License: **MIT** — Copyright (c) 2026 SuperAI Open-Source Community. See [LICENSE](LICENSE).
