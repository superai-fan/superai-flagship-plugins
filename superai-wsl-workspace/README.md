# SuperAI WSL Workspace · SuperAI WSL 工作区引擎

[![License: MIT](https://img.shields.io/badge/license-MIT-0F172A.svg)](LICENSE)
[![Homepage](https://img.shields.io/badge/superai.fan-plugin-16A34A.svg)](https://superai.fan/plugins/superai-wsl-workspace)

**SuperAI WSL Workspace** is a pure Python 3.12 standard-library interoperability engine modeling a persistent in-distro agent substrate (`wsl-distro-agent`) instead of slow 9P share polling or per-call spawns.

**SuperAI WSL 工作区引擎** 是一个纯 Python 3.12 标准库互操作引擎，采用发行版内长驻代理协议（`wsl-distro-agent`）替代低效的 9P 轮询与逐次拉起进程模式。全程零子进程调用、零网络依赖。

---

## Architecture | 架构概览

```mermaid
flowchart LR
    A["Host Path / UNC / POSIX"] --> B["Path Translator & Traversal Guard"]
    B --> C["Batch Op Coalescer (stat dedup / version check)"]
    C --> D["JSONL / len32 RPC Framer"]
    D --> E["Persistent In-Distro Channel FSM"]
    E --> F["Mockable Distro Virtual FS & Benchmark"]
```

---

## Key Features | 核心特性

| Feature | English | 中文说明 |
| --- | --- | --- |
| RPC Framing | Bi-directional `jsonl` and 4-byte length-prefixed `len32` framing with strict size bounds. | 支持 `jsonl` 与 4 字节长度前缀 `len32` 双向帧编解码与体积限制。 |
| Path Translation | Converts POSIX, host mount (`/mnt/<drive>`), drive letters, and UNC distro paths with strict traversal fencing. | 支持 POSIX、挂载盘、盘符与 UNC 路径互转及越界防护。 |
| Channel Health FSM | Idle TTL closes quiescent channels while protecting active in-flight requests from termination. | 空闲自动休眠通道，同时保护运行中的长请求不被中断。 |
| Batch Coalescer | Deduplicates repeated `stat` calls, enforces optimistic version tokens, and preserves CRLF line endings. | 合并重复 `stat` 查询、校验乐观锁版本令牌并保留 CRLF 换行。 |
| Substrate Benchmark | Compares `9p_share`, `spawn_per_call`, and `persistent_agent` across mixed workloads. | 对比三种传输底座在混合工作负载下的耗时与加速比。 |

---

## MCP Tools | 工具列表

| Tool | Description | Required Args |
| --- | --- | --- |
| `wsl_translate_path` | Translate paths across POSIX, `/mnt/<drive>`, drive path, and UNC with traversal guard. | `path` |
| `wsl_frame_rpc` | Encode or decode `jsonl` / `len32` persistent agent RPC frames. | `operation` |
| `wsl_distro_channel` | Manage distro channel lifecycle (`status`, `boot`, `request_start`, `request_end`, `idle_tick`, `crash`, `recover`). | `action` |
| `wsl_batch_ops` | Coalesce and run `stat`/`read`/`write`/`search`/`ping` ops against the mock in-distro virtual FS. | `operations` |
| `wsl_version_token` | Build and verify optimistic-concurrency file version tokens (`ino:size:mtime_ms:ctime_ms`). | `ino`, `size`, `mtime_ms` |
| `wsl_benchmark_compare` | Compare latency across `9p_share`, `spawn_per_call`, and `persistent_agent`. | *(none)* |

---

## CLI & API Examples | 命令行与调用示例

```bash
# List MCP tool specifications
python -m src.superai_wsl_workspace --list-tools

# Translate a UNC distro path into POSIX format
python -m src.superai_wsl_workspace --tool wsl_translate_path --args '{"path":"//wsl.localhost/Ubuntu/srv/workspace","target_style":"posix"}'

# Compare substrate latencies
python -m src.superai_wsl_workspace --tool wsl_benchmark_compare --args '{"stat_count":200,"search_ops":5}'

# Encode a JSONL RPC request frame
python -m src.superai_wsl_workspace --tool wsl_frame_rpc --args '{"operation":"encode","framing":"jsonl","payload":{"op":"ping"}}'
```

---

## Compatibility & License | 兼容性与许可

- Compatible with SuperAI, MCP, and `dsh` plugin runtimes (`compat: ["superai", "mcp", "dsh"]`).
- Homepage: [https://superai.fan/plugins/superai-wsl-workspace](https://superai.fan/plugins/superai-wsl-workspace)
- Organization: [https://github.com/superai-fan](https://github.com/superai-fan)
- Portal: [https://superai.fan](https://superai.fan)
- Released under the [MIT License](LICENSE) — Copyright (c) 2026 SuperAI Open-Source Community.
