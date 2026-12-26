# SuperAI Pet Companion · SuperAI 桌面伴宠

An original minimalist floating desktop companion pet powered by pure Python 3.12 stdlib and an animated inline SVG mascot (`Kubo` / 库宝) with zero binary assets, zero external dependencies, an 8-state vitals machine, snack/toy coin wallet ledger, work-status mirroring, and viewport bounds clamping.

原创极简悬浮桌面伴宠，采用纯 Python 3.12 标准库与零外部资源的纯内联动画 SVG 吉祥物（库宝 Kubo），内置八态状态机、精力/饱腹/心情/亲密度模拟、零食玩具虚拟钱包账本、智能体工作态镜像与拖拽边界钳制。

- Homepage / 主页: https://superai.fan/plugins/superai-pet-companion
- Ecosystem / 生态: https://superai.fan
- Community / 社区: https://github.com/superai-fan

## Architecture · 架构

```mermaid
flowchart LR
    U["User / Agent (CLI · MCP · UI)"] --> T["TOOL_SPEC & handle_tool"]
    T --> E["PetCompanionEngine"]
    E --> S["8-State Machine & Vitals Tick"]
    E --> W["Snack/Toy Shop & Wallet Ledger"]
    E --> M["Work Mirroring & Chatter Bubbles"]
    E --> P["Viewport Clamp Physics"]
```

## MCP Tools · 工具列表

| Tool | Description (EN / 中文) |
| --- | --- |
| `pet_get_status` | Get vitals, state, XP/level, wallet & inventory / 获取状态、生命值、等级、钱包与背包 |
| `pet_interact` | Perform `pat`, `feed`, `play`, `nap`, `wake`, `walk`, or `buy` / 互动与商店购买 |
| `pet_tick` | Advance virtual time for decay or nap recovery / 推进时间模拟衰减或充电 |
| `pet_mirror_work` | Mirror agent work status and reward coins / 镜像智能体工作态并发放任务奖励 |
| `pet_move_and_clamp` | Drag coordinates with viewport bounds clamping / 拖拽位置与视口边界钳制 |
| `pet_chatter` | Context-aware bilingual chatter bubble / 双语情境气泡生成 |

## CLI & Python API Examples · 命令行与 API 示例

```bash
python -m src.superai_pet_companion --list-tools
python -m src.superai_pet_companion --tool pet_get_status --args '{}'
python -m src.superai_pet_companion --tool pet_interact --args '{"action":"pat"}'
python -m src.superai_pet_companion --tool pet_mirror_work --args '{"work_status":"completed","reward_coins":20}'
```

```python
from src import PetCompanionEngine

pet = PetCompanionEngine()
assert pet.interact("pat")["ok"]
assert pet.set_work_status("completed")["earned_coins"] == 15
```

## Visual UI · 可视化界面

Open `ui/index.html` directly in a browser for the interactive minimalist B&W stage (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`):

- Drag-and-drop floating SVG mascot with live viewport clamping & facing flip
- Expressive animated eyes/mouth per state (`idle`, `walk`, `snack`, `play`, `nap`, `busy`, `chatter`, `dragged`)
- Live vitals meters, snack/toy shop, and virtual coin wallet ledger

## License · 许可证

MIT License — Copyright (c) 2026 SuperAI Open-Source Community. See `LICENSE`.
