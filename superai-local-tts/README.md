# SuperAI Local TTS / SuperAI 本地语音合成桥

> Zero-trust local TTS protocol builder, safe IndexTTS 2.5 & GPT-SoVITS launcher profile validator, natural sentence chunker, and deduplicated synthesis queue scheduler.
>
> 面向本地语音合成引擎的零信任协议引擎：支持通用 HTTP/JSONL 报文构建、IndexTTS 2.5 与 GPT-SoVITS 启动参数校验、自然分句与去重播放队列调度。

- **Plugin ID**: `superai-local-tts`
- **Category**: `语音与音频`
- **Execution Mode**: `local_bridge`
- **Compatibility**: `superai`, `mcp`, `dsh`
- **License**: MIT ([LICENSE](LICENSE))
- **Homepage**: <https://superai.fan/plugins/superai-local-tts>
- **Registry**: <https://superai.fan>
- **Community**: <https://github.com/superai-fan>

---

## Architecture / 架构

```mermaid
flowchart LR
  Text["Assistant Reply Text"] --> Split["Sentence Splitter (55/70 chars)"]
  Split --> Queue["Deduplicated Synthesis Queue"]
  Queue --> Proto["HTTP / JSONL Payload Builder"]
  Profiles["IndexTTS / GPT-SoVITS Profiles"] --> Validate["Safe Launcher Spec Validator"]
  Proto --> UI["ui/index.html Control Panel"]
  Validate --> UI
```

---

## Key Features / 核心能力

1. **Natural Sentence Chunker / 自然流式分句**
   - Splits bilingual EN/ZH text on sentence boundaries with a 55-character soft target and 70-character hard cap without merging short sentences.
   - Optionally strips Markdown emphasis, code fences, and list prefixes before synthesis.
2. **Engine Profiles & Safe Launcher Spec Builder / 引擎配置与安全启动校验**
   - Built-in profiles for `indextts` (IndexTTS 2.5 `duration_factor` 0.50–2.00), `gptsovits` (GPT-SoVITS `speed_factor` 0.60–1.65), `universal_http`, and `jsonl_worker`.
   - Validates paths against traversal and shell metacharacters, enforces `localhost`-only endpoints unless LAN consent is explicitly enabled, and outputs safe argv lists without executing processes.
3. **Universal HTTP & JSONL Protocol Builder / 通用 HTTP 与 JSONL 协议**
   - Constructs normalized request bodies per backend and encodes/decodes bounded JSONL worker frames (64 KB frame limit).
4. **Deduplicated Synthesis Queue / 去重播放队列**
   - Tracks `queued`, `synthesizing`, `ready`, `playing`, `done`, `cancelled`, and `failed` states.
   - Suppresses duplicate `(session_id, message_id, seq)` replay and distinguishes manual reads from auto-read queues on cancel.
5. **Zero-Dependency Local UI / 零依赖本地控制面板**
   - Self-contained `ui/index.html` using SuperAI minimalist monochrome styling (`#FFFFFF`, `#F9FAFB`, `#E5E7EB`, `#0F172A`, `#16A34A`) with live sentence preview, HTTP/JSONL payload inspector, launcher profile builder, and queue controls.

---

## MCP Tool Specification / 工具列表

| Tool | Description (EN) | 描述 (ZH) |
| --- | --- | --- |
| `tts_list_profiles` | List supported local TTS engine profiles, speed ranges, and protocol metadata. | 列出内置本地 TTS 引擎配置、语速范围与协议元数据。 |
| `tts_split_sentences` | Split reply text into streaming sentences with soft/hard length limits. | 按软/硬长度阈值将回复文本拆分为流式朗读句块。 |
| `tts_build_payload` | Build a validated HTTP or JSONL synthesis request payload for a local TTS engine. | 为本地 TTS 引擎构建经过校验的 HTTP 或 JSONL 合成报文。 |
| `tts_build_launcher_spec` | Validate paths/endpoints and build an argv launcher profile without running binaries. | 校验路径与端点并生成安全的 argv 启动配置（不实际执行进程）。 |
| `tts_queue_manage` | Enqueue, pause, resume, advance, cancel, or inspect the deduplicated playback queue. | 入队、暂停、恢复、推进、取消或查看去重播放队列状态。 |

---

## CLI & Python Examples / 命令行与 Python 示例

```bash
# List MCP tool definitions
python -m src.superai_local_tts --list-tools

# Split text into streaming sentences
python -m src.superai_local_tts --tool tts_split_sentences --args '{"text":"你好，欢迎使用本地语音。第二句话会单独请求合成。"}'

# Build an IndexTTS 2.5 JSONL payload
python -m src.superai_local_tts --tool tts_build_payload --args '{"engine":"indextts","text":"Ready to synthesize.","language":"en","speed":1.0,"voice_id":"default"}'
```

```python
from src import handle_tool

spec = handle_tool(
    "tts_build_launcher_spec",
    {"engine": "gptsovits", "project_dir": "/models/gptsovits", "ref_audio": "/voices/sample.wav", "port": 9880},
)
print(spec["argv"])
```

---

## Zero-Trust Guarantee / 零信任声明

This package uses pure Python 3.12 standard library modules only. It does not bundle weights, download models, make outbound network calls, or execute subprocesses.

本插件仅使用 Python 3.12 标准库，不包含模型权重、外发网络请求或子进程执行逻辑。

---

## License / 许可证

Released under the **MIT License**. Copyright (c) 2026 SuperAI Open-Source Community.
