# SuperAI Affective Mind · SuperAI 情感心智引擎

[![License: MIT](https://img.shields.io/badge/license-MIT-0F172A.svg)](LICENSE)
[![Homepage](https://img.shields.io/badge/superai.fan-plugin-16A34A.svg)](https://superai.fan/plugins/superai-affective-mind)

**SuperAI Affective Mind** provides a grounded 33-mood affective vector engine with a calm-zero baseline, hysteresis switching, blended mood view, authenticated encrypted mood journal vault, cross-session taste principle store, and proactive check-in safety valves — built in pure Python 3.12 standard library.

**SuperAI 情感心智引擎** 提供三层 33 种情感向量模型（默认零基线平静状态）、迟滞切换机制、混合心情视图、PBKDF2+SHA256-CTR+HMAC 认证加密日记金库、跨会话审美原则库与主动开口安全阀。全程基于纯 Python 3.12 标准库实现，零外部依赖。

---

## Architecture | 架构概览

```mermaid
flowchart LR
    A["Signals & Elapsed Time"] --> B["33-Mood Layered Vector (Zero Baseline)"]
    B --> C["Hysteresis Switcher & Blended View"]
    D["Journal Entry + Passphrase"] --> E["PBKDF2 + SHA256-CTR + HMAC Vault (SAMV1)"]
    F["Taste Principles (why / unless)"] --> G["Precedence Prompt Digest"]
    H["Time Slots & Idle Context"] --> I["Proactive Check-In Safety Valves"]
```

- **Calm-Zero Baseline**: All 33 moods rest at `0.0` (displayed as `Calm`) with zero artificial random noise; scores decay exponentially back to calm below `reset_below=1.5`.
- **Hysteresis Switching**: Dominant mood switches only when a challenger beats the active mood by at least `margin=5.0`.
- **Authenticated Encryption (`SAMV1`)**: Caller-supplied passphrase derives distinct encryption and MAC keys via `PBKDF2-HMAC-SHA256`, encrypting JSON with `SHA256-CTR` and authenticating with `HMAC-SHA256` (Encrypt-then-MAC). Zero hardcoded keys and zero `pickle`.

---

## Key Features | 核心特性

| Feature | English | 中文说明 |
| --- | --- | --- |
| 33-Mood Catalog | 11 base, 18 compound, and 4 contemporary affective states with valence/arousal metadata. | 基础 11 / 复合 18 / 当代 4 三层共 33 种情感与效价唤醒度参数。 |
| Blended Mood View | Displays primary + up to two co-active secondary moods with normalized shares. | 展示主导情绪与协同次要情绪的归一化占比。 |
| Journal Vault | Pure-stdlib `SAMV1` Encrypt-then-MAC vault rejecting tampered blobs or wrong passphrases. | 纯标准库认证加密金库，防篡改校验且无硬编码密钥。 |
| Taste Vault | Stores aesthetic principles with `why`, `unless` exceptions, and `owner > external > default` precedence. | 记录审美原则、原因与例外场景，按来源权重输出摘要。 |
| Proactive Valves | 7 contiguous 24-hour slots, quiet hours, idle/gap thresholds, daily cap, decoupled restart notice. | 7 段连续时段、静默时间、空闲与间隔阈值、日上限与重启通知解耦。 |

---

## MCP Tools | 工具列表

| Tool | Description | Required Args |
| --- | --- | --- |
| `mind_mood_catalog` | Return the 33-mood layered catalog (`base`, `compound`, `contemporary`). | *(none)* |
| `mind_mood_state` | Update, decay, inspect, or reset the 33-mood vector with hysteresis switching and blended view. | *(none)* |
| `mind_vault_seal` | Encrypt a mood journal entry using PBKDF2-HMAC-SHA256 + SHA256-CTR + HMAC-SHA256. | `entry`, `passphrase` |
| `mind_vault_open` | Verify HMAC integrity and decrypt a `SAMV1` encrypted mood journal vault payload. | `vault_blob`, `passphrase` |
| `mind_taste_vault` | List, summarize, add, or confirm cross-session aesthetic taste principles. | *(none)* |
| `mind_proactive_check` | Evaluate all proactive check-in safety valves and decoupled restart notice eligibility. | *(none)* |

---

## CLI & API Examples | 命令行与调用示例

```bash
# List all MCP tool specifications
python -m src.superai_affective_mind --list-tools

# Inspect the 33-mood catalog
python -m src.superai_affective_mind --tool mind_mood_catalog --args '{}'

# Apply an authentic user message signal and inspect blended mood
python -m src.superai_affective_mind --tool mind_mood_state --args '{"message":"Thank you, that was awesome!"}'

# Evaluate proactive check-in safety valves
python -m src.superai_affective_mind --tool mind_proactive_check --args '{"enabled":true,"hour":15,"idle_minutes":40,"since_last_minutes":60,"pending_restart":true}'
```

```python
from src.superai_affective_mind import handle_tool

sealed = handle_tool("mind_vault_seal", {"entry": {"date": "2026-10-20", "note": "Calm day."}, "passphrase": "your-passphrase-here"})
opened = handle_tool("mind_vault_open", {"vault_blob": sealed["vault_blob"], "passphrase": "your-passphrase-here"})
```

---

## Interactive UI | 可视化界面

Open `ui/index.html` directly in any modern browser — zero build step, server, or external CDN required:

- View and click all 33 layered mood tiles, test message signals, decay by 4-hour steps, and reset to calm zero.
- Watch the blended mood share bar and hysteresis holding/switching badge update live.
- Test journal encryption/decryption (browser SubtleCrypto), manage taste principles, and toggle proactive safety valves.

---

## Compatibility & License | 兼容性与许可

- Compatible with SuperAI, MCP, and `dsh` plugin runtimes (`compat: ["superai", "mcp", "dsh"]`).
- Homepage: [https://superai.fan/plugins/superai-affective-mind](https://superai.fan/plugins/superai-affective-mind)
- Organization: [https://github.com/superai-fan](https://github.com/superai-fan)
- Portal: [https://superai.fan](https://superai.fan)
- Released under the [MIT License](LICENSE) — Copyright (c) 2026 SuperAI Open-Source Community.
