# SuperAI Persona Switcher · SuperAI 角色与风格切换器

[![License: MIT](https://superai.fan)](https://superai.fan/plugins/superai-persona-switcher)

Mid-session persona and speaking-style switcher in pure Python 3.12 standard library.

基于纯 Python 3.12 标准库实现的会话内角色与语言风格切换器：**只换说话方式，不动工具、技能与模型。**

---

## Overview / 概述

**English**  
`superai-persona-switcher` layers a namespaced, per-session persona prompt section (`persona-switcher:persona`, `order=137`) beside the base assistant identity. Conversations can switch characters independently, explicitly opt out via `NONE_PERSONA`, persist choices across restarts with atomic JSON snapshots, inspect capability invariance with `persona_probe`, and bind lightweight geometric mascots per role.

**中文**  
`superai-persona-switcher` 通过独立的命名空间提示词层（`persona-switcher:persona`，`order=137`）按会话叠加角色人设与语言风格。不同会话互不干扰；显式退出角色时会写入 `NONE_PERSONA` 声明防止默认角色回弹；内置工具/技能不变性自检（`persona_probe`）、忽略危险权限字段的 Markdown 角色解析器，以及可开关、可缩放的吉祥物绑定工作台。

---

## Architecture / 架构

```mermaid
flowchart LR
    MD["ROLE.md Frontmatter\n角色定义解析 (剥离 tools/model)"] --> LIB["Role Library\n角色库"]
    LIB --> BIND["Per-Session Binding\n按会话独立绑定 (order=137)"]
    BIND --> OPT["Explicit NONE_PERSONA\n显式无角色保护"]
    BIND --> PROBE["Capability Probe\n工具/技能不变性校验"]
    LIB --> MASCOT["Mascot Binding Studio\n吉祥物绑定与显示条件"]
```

### Invariants / 核心不变量

| Can Change / 可切换 | Never Altered / 绝不改动 |
|---|---|
| Tone, voice, addressing style, catchphrases | Available tools & permission boundaries |
| Per-session active persona | Loaded skills & workflow policies |
| Optional per-role mascot emblem | Underlying model route & other sessions |

---

## Key Features / 核心特性

- **Isolated Per-Session Prompt Section**: Each session binds its own persona text without affecting sibling sessions or the base identity line.
- **Explicit `none` vs Unset Distinction**: Choosing "No persona" records `role_id=null` explicitly so `default_role` never silently re-claims the session, and installs `NONE_PERSONA` guidance so the role list stays a menu.
- **Capability-Stripping Role Parser**: `parse_role_markdown()` rejects empty bodies and ignores forbidden fields (`tools`, `allowTools`, `denyTools`, `skillsDir`, `model`, `provider`, `permissions`, `plugins`), returning them in `ignored_fields`.
- **Mascot Binding Studio**: Per-role shape/label emblems (`star`, `diamond`, `wave`, `prism`, `ring`), master toggle, scale (`0.5x–2.5x`), animation mode (`auto`/`on`/`off`), and 3-condition visibility evaluation.
- **Self-Check Probe**: `persona_probe` reports active role, binding source, explicit-none guard status, mascot visibility, switch notices, and unchanged `capabilities_digest`.
- **Zero-Trust Ready**: Pure Python stdlib, atomic JSON persistence, zero network/subprocess imports, zero external UI assets.

---

## MCP Tools / 工具清单

| Tool | Description (EN) | 说明 (中文) |
|---|---|---|
| `persona_role_manage` | Create, update, get, delete, or parse Markdown role definitions | 创建、更新、读取、删除或解析 Markdown 角色定义 |
| `persona_role_list` | List and search available personas with tone and mascot flags | 查询与检索角色库（含语气标签与吉祥物状态） |
| `persona_session_switch` | Switch role, clear to `NONE_PERSONA`, inspect, or set `default_role` | 切换会话角色、显式清空为无角色、查询或设置默认角色 |
| `persona_mascot_bind` | Bind/unbind mascots, update prefs (`enabled`/`scale`/`animation`), check visibility | 绑定/解绑角色吉祥物、更新显示偏好并评估可见性 |
| `persona_probe` | Self-check active role, none-guard, notices, and capability invariance | 自检当前角色、无角色保护、切换通知与能力不变性摘要 |
| `persona_status` | Return role count, session bindings, default role, and prefs | 查询角色库数量、活跃会话数、默认角色与偏好设置 |

---

## CLI & Python Usage / 命令行与 API 示例

### List MCP Tool Spec

```sh
python src/superai_persona_switcher.py --list-tools
```

### Switch Persona & Probe

```sh
python src/superai_persona_switcher.py --store persona_state.json --tool persona_session_switch --args '{"session_id":"chat-1","role_id":"reviewer-sharp"}'

python src/superai_persona_switcher.py --store persona_state.json --tool persona_probe --args '{"session_id":"chat-1"}'
```

### Python API

```python
from src.superai_persona_switcher import PersonaSwitcherEngine, handle_tool

engine = PersonaSwitcherEngine()
res = handle_tool("persona_session_switch", {
    "session_id": "s-101",
    "role_id": "mentor-calm",
}, engine=engine)
print(res["role_id"], res["capabilities_unchanged"], res["section"]["order"])
```

---

## Interactive UI / 交互界面

Open `ui/index.html` directly in any browser. It is a single self-contained HTML+CSS+JS studio matching the SuperAI minimalist monochrome palette (`#FFFFFF` background, `#F9FAFB` surface, `#E5E7EB` borders, `#0F172A` primary ink, `#16A34A` metric accent):

1. **Session Switcher**: Switch between independent sessions, filter/select personas (or explicit "No persona"), verify `Capabilities: UNCHANGED`, inspect the rendered `order=137` prompt section, view switch notices, and preview the live inline SVG mascot card.
2. **Role Library**: Create/delete roles with live frontmatter parsing that warns when forbidden `tools`/`model` fields are detected.
3. **Mascot Studio**: Toggle master switch, adjust scale (`0.5x–2.5x`), select animation mode, assign geometric SVG emblems per role, and check the 3 visibility conditions.

---

## License & Links / 许可与链接

- License: [MIT](LICENSE) (`Copyright (c) 2026 SuperAI Open-Source Community`)
- Homepage: https://superai.fan/plugins/superai-persona-switcher
- Platform: https://superai.fan
- Repository: https://github.com/superai-fan
