# SuperAI Article Pipeline / SuperAI 深度长文流水线

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Zero-Trust Verified](https://img.shields.io/badge/Zero--Trust-Verified-16A34A.svg)](https://superai.fan/plugins/superai-article-pipeline)

> Official SuperAI curated skill plugin (`execution_mode: "skill_md"`, compatible with `superai`, `mcp`, `dsh`, `skill_md`).  
> SuperAI 官方精选技能包插件（纯 Python 3.12 标准库引擎 + 完整 `SKILL.md` 工作流规范，零外部网络与第三方依赖）。

---

## English Overview

**SuperAI Article Pipeline** turns evidence-backed long-form production — academic papers, policy briefs, industry analyses, and deep commentary — into a deterministic **T0–T9 multi-role pipeline**.

It provides:
1. A rich agent skill definition ([SKILL.md](SKILL.md)) detailing roles, phases, checkpoints, genre policies, triangulation rules, M-gates, and the G14 Chinese anti-AI-style rubric.
2. A pure Python 3.12 stdlib engine ([src/superai_article_pipeline.py](src/superai_article_pipeline.py)) exposing 6 MCP-compatible tools and a JSON CLI.

### 中文简介

**SuperAI 深度长文流水线**将学术论文、政策简报、行业分析与深度评论等长文写作任务拆解为可验证、可审计的 **T0–T9 多角色流水线**，内置：
- 12 类文类档案（含 `T9` 启用策略、引用模式、`floor_mode` 缺字严重度与 N/A 闸门映射）
- 实质 H2 章节三角证据验证（`[Lxx]` / `[先NN]` / `[Dxx]` / `[Cxx]` / `[Sxx]`，含 `accepted_gaps` 豁免与单证超载告警）
- M 系列机械闸门与 F1–F9 失败模式映射
- G14 八维中文去 AI 腔风格闸门（自动排除文末引用与 AI 声明节，支持 `concept_terms` 构念术语三档豁免统计）

---

## Architecture / 架构总览

```text
S1 topic_auth (P0 blocking + 3-part consent)
  └─> S2 retrieval (T1 literature ∥ T2 data ∥ T3 cases) -> gap_fill (Gate T2.5)
        └─> S3 analysis (T4 outline) -> outline_checkpoint (P2.5 notify/blocking)
              └─> S4 drafting (T5 v1) -> insight_checkpoint (P3.5) -> critique (T6 C1-C7)
                    └─> S5 audit (T7 G0-G14) <-> revision (Track A <= 2, Track B <= 1)
                          └─> figures (SVG) -> style_gate (G14, Track G <= 2) -> peer_review (T9, Gate T7.5)
                                └─> S6 finalize (T8/T0, P5 blocking) -> delivered
```

### T0–T9 Roles / 角色分工表

| Role | English | 中文 | Tier | Core Output / 核心产物 |
|---|---|---|---|---|
| `T0` | Coordinator | 主控调度 | Routing | `status.md`, `01-brief.md`, checkpoints |
| `T1` | Literature Scout | 文献检索员 | Retrieval | `literature/cards.md`, `literature/pioneers.md` |
| `T2` | Data Scout | 数据检索员 | Retrieval | `data/cards.md` |
| `T3` | Case Scout | 案例检索员 | Retrieval | `cases/cards.md` |
| `T4` | Analyst | 分析员 | Strong | `analysis/outline.md` |
| `T5` | Writer | 写手 | Strong | `drafts/draft-vN.md`, `revision-notes-vN.md` |
| `T6` | Critical Companion | 批判伙伴 | Audit | `audits/critique-vN.md` |
| `T7` | Auditor | 审计员 | Audit | `audits/audit-report-vN.md` (report-only) |
| `T8` | Finalizer | 终检员 | Coordinator | `final/final-article.md`, `m-gate-report.json` |
| `T9` | Peer Reviewer | 同行评审 | Audit | `audits/peer-review-vN.md` |

---

## Gates Summary / 闸门体系

- **Stage Gates**: `T2.5` (retrieval completeness & trust levels), `T7.5` (open `P0 == 0` & M-gate exit check), `G14` (serial anti-AI-style gate).
- **Mechanical M-Gates**: 25 registered mechanical gates (`M-Form-1..11`, `M-Exist-1..12`, `M-Integrity-1`, `M-Fact-1`) + 1 manual human check (`M-Integrity-2`).
- **Exit Codes**: `0` Pass · `1` P1 failure · `2` P0 blocker · `3` P2 / SKIP review required.
- **Anti-AI-Style Gate (G14)**: 8 dimensions (`G14-A` templates, `G14-B` opening homogeneity, `G14-C` buzzwords with 3-tier accounting, `G14-D` em-dash ratio > 3%, `G14-E` decorative triads, `G14-F` first-person overuse > 1%, `G14-G` style baseline, `G14-H` boilerplate slogans). Verdicts: `0–2 Pass` / `3–4 Warning (1 G-ring round)` / `5+ Fail (2 G-ring rounds)`.

---

## MCP Tools / 工具清单

| Tool Name | Purpose / 功能说明 |
|---|---|
| `article_select_genre` | Resolve one of 12 genre profiles, T9 policy, `floor_mode`, word-count tier, and N/A gates. |
| `article_plan_pipeline` | Initialize a T0–T9 state machine with checkpoints, consent tracking, and revision budgets. |
| `article_advance_stage` | Validate and apply a transition while enforcing role independence, checkpoints, and loop caps. |
| `article_check_triangulation` | Audit substantive H2 sections for `[L]/[D]/[C]/[S]/[P]` triangulation and evidence overload. |
| `article_run_m_gates` | Run mechanical M-gates and optional `G8-CharCount` check, returning `script_exit_raw` and findings. |
| `article_check_anti_ai_style` | Execute the 8-dimension G14 Chinese anti-AI-style gate with `concept_terms` whitelist exemptions. |

---

## CLI & Python Usage / 使用示例

### CLI

```bash
python src/superai_article_pipeline.py --list-tools

python src/superai_article_pipeline.py --tool article_select_genre --args '{"genre":"academic-cn","target_chars":6000}'

python src/superai_article_pipeline.py --tool article_plan_pipeline --args '{"topic":"AI Governance","genre":"policy","target_chars":4000}'
```

### Python API

```python
from src.superai_article_pipeline import (
    plan_pipeline,
    advance_stage,
    check_triangulation,
    run_mechanical_gates,
    check_anti_ai_style,
)

state = plan_pipeline(
    topic="Digital Public Infrastructure",
    genre="academic-cn",
    target_chars=6000,
    external_consent={"search": "local-approved", "inference": "cloud-approved", "sanitization": "basic"},
)
res = advance_stage(state, "retrieval", actor="T0")
assert res["ok"] is True
```

### Tests / 测试

```bash
python -m pytest -q
```

---

## Links & License / 链接与许可

- Homepage: https://superai.fan/plugins/superai-article-pipeline
- Platform: https://superai.fan
- GitHub: https://github.com/superai-fan
- License: **MIT** — Copyright (c) 2026 SuperAI Open-Source Community. See [LICENSE](LICENSE).
