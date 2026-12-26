# SuperAI Link Parser · SuperAI 分享链接解析器

A clean-room, pure Python 3.12 stdlib offline share-link extractor and resolver with zero network imports, SSRF-safe URL validation, tracking-parameter stripping, multi-platform classification, and OpenGraph/JSON-LD metadata parsing.

基于纯 Python 3.12 标准库的离线多平台分享链接提取与解析引擎，零网络模块导入，内置 SSRF 安全校验、追踪参数清洗、多平台资源识别及 OpenGraph/JSON-LD 元数据抽取能力。

- Homepage / 主页: https://superai.fan/plugins/superai-link-parser
- Ecosystem / 生态: https://superai.fan
- Community / 社区: https://github.com/superai-fan

## Overview · 概述

Chat messages often contain messy share snippets wrapped with CJK punctuation, short links, and tracking query parameters. SuperAI Link Parser turns raw text and optional HTML snapshots (or mockable fetcher payloads) into clean, SSRF-checked, normalized media-card envelopes.

聊天消息中的分享文本通常夹杂中文标点、短链与大量追踪参数。SuperAI 分享链接解析器可在完全离线、零外网依赖的前提下完成 URL 提取、安全门禁校验、追踪参数清洗、平台 ID 解析以及标准化媒体卡片生成。

## Architecture · 架构

```mermaid
flowchart LR
    I["Share Text / URL / HTML"] --> E["extract_urls"]
    E --> S["strip_tracking_params"]
    S --> G["validate_url_safety (SSRF Gate)"]
    G --> C["classify_platform"]
    C --> M["extract_html_metadata (OG / Twitter / JSON-LD)"]
    M --> O["Normalized Media-Card Envelope"]
```

## Supported Platforms · 支持平台

- **Bilibili**: videos (`BV`/`av`), bangumi (`ep`/`ss`), articles (`cv`), dynamic posts, live rooms, and short share links
- **Douyin**: videos, galleries/notes, and short share links
- **Xiaohongshu**: notes, profiles, and short share links
- **Weibo**: posts and profile pages
- **Zhihu**: questions, answers, and column articles
- **GitHub**: repositories, issues, pull requests, and profiles
- **Generic Web**: OpenGraph, Twitter Card, canonical link, and JSON-LD fallback

## MCP Tools · 工具列表

| Tool | Description (EN / 中文) |
| --- | --- |
| `link_extract_urls` | Extract, deduplicate, clean & classify URLs / 提取、去重、清洗并分类链接 |
| `link_validate_safety` | SSRF, private-range, scheme & obfuscated-host check / SSRF 与内网安全校验 |
| `link_strip_tracking` | Remove tracking query params / 清洗追踪查询参数 |
| `link_classify_platform` | Detect platform, kind & resource IDs / 识别平台、类型与资源 ID |
| `link_parse_html_metadata` | Parse OG, Twitter Card & JSON-LD from HTML / 从 HTML 抽取元数据 |
| `link_parse_share` | Full share-text to media-card pipeline / 一站式解析生成媒体卡片 |

## CLI & Python API Examples · 命令行与 API 示例

```bash
python -m src.superai_link_parser --list-tools
python -m src.superai_link_parser --tool link_validate_safety --args '{"url":"https://superai.fan/plugins/superai-link-parser"}'
python -m src.superai_link_parser --tool link_parse_share --args '{"text":"Check https://superai.fan/plugins/superai-link-parser?utm_source=chat"}'
```

```python
from src import LinkParserEngine

engine = LinkParserEngine(fetcher=lambda url: "<title>Demo</title>")
card = engine.parse_share("https://superai.fan/plugins/superai-link-parser?utm_source=chat")
assert card["ok"] and card["title"] == "Demo"
```

## License · 许可证

MIT License — Copyright (c) 2026 SuperAI Open-Source Community. See `LICENSE`.
