"""SuperAI WSL Workspace — Pure stdlib in-distro agent protocol & path engine.

Models a persistent in-distro agent substrate (`wsl-distro-agent`) replacing slow
9P share polling and per-call process spawns:
- JSONL and 4-byte length-prefixed RPC framing with bounded payload checks
- Pure bidirectional POSIX / host-mount / UNC path translation & traversal guard
- Distro channel health state machine protecting active in-flight requests
- 9P-bypass batch stat/read/write/search coalescer with mockable virtual FS
- Optimistic-concurrency version tokens and substrate throughput comparator

Zero subprocess invocations, zero sockets, zero network imports.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import posixpath
import re
import sys
from typing import Any

PLUGIN_ID = "superai-wsl-workspace"
PLUGIN_VERSION = "1.0.0"

DEFAULT_IDLE_TTL_SEC = 600
MAX_FRAME_BYTES = 8 * 1024 * 1024
HOST_MOUNT_ROOT = "/mnt"

RPC_ERROR_CODES = {
    "unknown_op": "EOP",
    "bad_reply": "EBADREPLY",
    "channel_closed": "ECHANNEL",
    "timeout": "ETIMEDOUT",
    "aborted": "EABORTED",
    "agent_path": "EAGENTPATH",
    "traversal": "ETRAVERSAL",
    "not_found": "ENOENT",
    "too_big": "ETOOBIG",
    "stale_version": "FS_STALE_VERSION",
}

DEFAULT_DISTROS: dict[str, dict[str, Any]] = {
    "Ubuntu": {
        "name": "Ubuntu",
        "state": "stopped",
        "wsl_version": 2,
        "runtime_hint": "available",
        "in_flight": 0,
        "idle_sec": 0,
        "idle_ttl_sec": DEFAULT_IDLE_TTL_SEC,
        "generation": 1,
        "requests_served": 0,
        "total_latency_ms": 0.0,
    },
    "Debian": {
        "name": "Debian",
        "state": "stopped",
        "wsl_version": 2,
        "runtime_hint": "available",
        "in_flight": 0,
        "idle_sec": 0,
        "idle_ttl_sec": DEFAULT_IDLE_TTL_SEC,
        "generation": 1,
        "requests_served": 0,
        "total_latency_ms": 0.0,
    },
}

DEFAULT_VIRTUAL_FS: dict[str, dict[str, Any]] = {
    "/srv/workspace/README.md": {
        "kind": "file",
        "content": "# Demo Workspace\nFast persistent agent workspace inside distro.\n",
        "ino": 1001,
        "mtime_ms": 1_760_000_001_000,
        "ctime_ms": 1_760_000_001_000,
    },
    "/srv/workspace/src/app.py": {
        "kind": "file",
        "content": "def greet(name: str) -> str:\n    return f'hello {name}'\n",
        "ino": 1002,
        "mtime_ms": 1_760_000_002_000,
        "ctime_ms": 1_760_000_002_000,
    },
    "/srv/workspace/config.json": {
        "kind": "file",
        "content": "{\n  \"mode\": \"persistent_agent\"\n}\n",
        "ino": 1003,
        "mtime_ms": 1_760_000_003_000,
        "ctime_ms": 1_760_000_003_000,
    },
}

# Measured baseline cost model (milliseconds per operation)
SUBSTRATE_COSTS_MS: dict[str, dict[str, float]] = {
    "9p_share": {"stat": 4.3, "readdir": 2.8, "read": 5.5, "write": 6.2, "search": 440.0, "exec": 240.0},
    "spawn_per_call": {"stat": 235.0, "readdir": 235.0, "read": 245.0, "write": 250.0, "search": 310.0, "exec": 245.0},
    "persistent_agent": {"stat": 0.2, "readdir": 0.25, "read": 0.45, "write": 0.65, "search": 12.0, "exec": 16.0},
}

_DRIVE_PATH_RE = re.compile(r"^([A-Za-z]):[\\/](.*)$")
_MOUNT_PATH_RE = re.compile(r"^/mnt/([A-Za-z])(?:/(.*))?$")
_UNC_PATH_RE = re.compile(r"^(?:\\\\|//)(?:wsl\.localhost|wsl\$)[\\/]([^\\/]+)(?:[\\/](.*))?$", re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _compute_version_token(ino: int, size: int, mtime_ms: int, ctime_ms: int = 0) -> str:
    return f"{ino}:{size}:{mtime_ms}:{ctime_ms}"


def _has_traversal(raw_path: str) -> bool:
    if "\x00" in raw_path:
        return True
    unified = raw_path.replace("\\", "/")
    parts = [p for p in unified.split("/") if p]
    return ".." in parts


def _normalize_posix(path: str) -> str:
    unified = path.replace("\\", "/")
    if not unified.startswith("/"):
        unified = "/" + unified
    norm = posixpath.normpath(unified)
    return norm if norm.startswith("/") else "/" + norm


def _is_within_root(candidate_posix: str, root_posix: str) -> bool:
    norm_root = _normalize_posix(root_posix).rstrip("/") or "/"
    norm_cand = _normalize_posix(candidate_posix)
    if norm_root == "/":
        return True
    return norm_cand == norm_root or norm_cand.startswith(norm_root + "/")


def translate_path(
    path: str,
    target_style: str = "posix",
    distro: str = "Ubuntu",
    workspace_root: str = "",
) -> dict[str, Any]:
    """Translate paths between POSIX, host mount (/mnt/<drive>), drive path, and UNC."""
    raw = str(path or "").strip()
    if not raw:
        return {"ok": False, "code": RPC_ERROR_CODES["not_found"], "error": "Path must be non-empty."}
    if _has_traversal(raw):
        return {
            "ok": False,
            "code": RPC_ERROR_CODES["traversal"],
            "error": "Path contains disallowed traversal segment or NUL byte.",
        }

    style = (target_style or "posix").strip().lower()
    if style not in {"posix", "drive", "unc", "all"}:
        return {"ok": False, "error": f"Unsupported target_style: {target_style}. Use posix, drive, unc, or all."}

    detected_distro = (distro or "Ubuntu").strip() or "Ubuntu"
    kind = "posix"
    posix_path = ""
    drive_path = ""
    unc_path = ""

    unc_match = _UNC_PATH_RE.match(raw)
    drive_match = _DRIVE_PATH_RE.match(raw) if not unc_match else None
    mount_match = _MOUNT_PATH_RE.match(raw.replace("\\", "/")) if not (unc_match or drive_match) else None

    if unc_match:
        kind = "unc"
        detected_distro = unc_match.group(1)
        tail = (unc_match.group(2) or "").replace("\\", "/").lstrip("/")
        posix_path = _normalize_posix("/" + tail)
    elif drive_match:
        kind = "drive"
        letter = drive_match.group(1).lower()
        tail = drive_match.group(2).replace("\\", "/").lstrip("/")
        posix_path = _normalize_posix(f"{HOST_MOUNT_ROOT}/{letter}/{tail}")
    elif mount_match:
        kind = "host_mount"
        letter = mount_match.group(1).lower()
        tail = (mount_match.group(2) or "").lstrip("/")
        posix_path = _normalize_posix(f"{HOST_MOUNT_ROOT}/{letter}/{tail}" if tail else f"{HOST_MOUNT_ROOT}/{letter}")
    elif raw.startswith("/") or raw.startswith("\\"):
        kind = "posix"
        posix_path = _normalize_posix(raw)
    else:
        return {
            "ok": False,
            "code": RPC_ERROR_CODES["agent_path"],
            "error": "Relative path cannot be translated without a root prefix.",
        }

    if workspace_root:
        if _has_traversal(workspace_root):
            return {"ok": False, "code": RPC_ERROR_CODES["traversal"], "error": "Invalid workspace_root."}
        if not _is_within_root(posix_path, workspace_root):
            return {
                "ok": False,
                "code": RPC_ERROR_CODES["traversal"],
                "error": f"Path escapes workspace_root boundary: {workspace_root}",
            }

    m_out = _MOUNT_PATH_RE.match(posix_path)
    if m_out:
        letter_u = m_out.group(1).upper()
        tail = (m_out.group(2) or "").lstrip("/")
        drive_path = f"{letter_u}:/{tail}" if tail else f"{letter_u}:/"
    unc_tail = posix_path.lstrip("/")
    unc_path = f"//wsl.localhost/{detected_distro}/{unc_tail}" if unc_tail else f"//wsl.localhost/{detected_distro}"

    result: dict[str, Any] = {
        "ok": True,
        "input_path": raw,
        "detected_kind": kind,
        "distro": detected_distro,
        "posix": posix_path,
        "drive": drive_path,
        "unc": unc_path,
        "mount_root": HOST_MOUNT_ROOT,
    }
    if style == "posix":
        result["translated"] = posix_path
    elif style == "drive":
        if not drive_path:
            return {
                "ok": False,
                "code": RPC_ERROR_CODES["agent_path"],
                "error": "Path is inside distro ext4 root; use UNC style rather than drive letter.",
            }
        result["translated"] = drive_path
    elif style == "unc":
        result["translated"] = unc_path
    else:
        result["translated"] = {"posix": posix_path, "drive": drive_path, "unc": unc_path}
    return result


def frame_rpc(
    operation: str,
    framing: str = "jsonl",
    payload: dict[str, Any] | None = None,
    raw_frame: str = "",
    request_id: int = 1,
    max_frame_bytes: int = MAX_FRAME_BYTES,
) -> dict[str, Any]:
    """Encode or decode persistent in-distro agent RPC frames (jsonl or len32)."""
    op = (operation or "encode").strip().lower()
    mode = (framing or "jsonl").strip().lower()
    limit = max(64, min(MAX_FRAME_BYTES, int(max_frame_bytes)))
    if mode not in {"jsonl", "len32"}:
        return {"ok": False, "error": f"Unsupported framing: {framing}. Use jsonl or len32."}

    if op == "encode":
        body_obj = dict(payload) if isinstance(payload, dict) else {}
        body_obj.setdefault("id", int(request_id))
        encoded_json = json.dumps(body_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded_json) > limit:
            return {
                "ok": False,
                "code": RPC_ERROR_CODES["too_big"],
                "error": f"Encoded payload ({len(encoded_json)} bytes) exceeds max_frame_bytes ({limit}).",
            }
        if mode == "jsonl":
            frame_text = encoded_json.decode("utf-8") + "\n"
            return {
                "ok": True,
                "operation": "encode",
                "framing": "jsonl",
                "byte_length": len(encoded_json) + 1,
                "frame": frame_text,
            }
        prefix = len(encoded_json).to_bytes(4, "big")
        wire = prefix + encoded_json
        return {
            "ok": True,
            "operation": "encode",
            "framing": "len32",
            "byte_length": len(wire),
            "payload_length": len(encoded_json),
            "frame_hex": wire.hex(),
        }

    if op == "decode":
        if not raw_frame:
            return {"ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": "raw_frame is required for decode."}
        if mode == "jsonl":
            stripped = raw_frame.rstrip("\r\n")
            if "\n" in stripped:
                return {"ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": "JSONL frame must contain exactly one line."}
            raw_bytes = stripped.encode("utf-8")
            if len(raw_bytes) > limit:
                return {"ok": False, "code": RPC_ERROR_CODES["too_big"], "error": "JSONL frame exceeds size limit."}
            try:
                decoded = json.loads(stripped)
            except ValueError:
                return {"ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": "Invalid JSONL frame payload."}
            if not isinstance(decoded, dict):
                return {"ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": "RPC frame must decode to a JSON object."}
            return {"ok": True, "operation": "decode", "framing": "jsonl", "payload": decoded}

        try:
            wire = bytes.fromhex(raw_frame.strip())
        except ValueError:
            return {"ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": "Invalid hex len32 frame."}
        if len(wire) < 4:
            return {"ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": "Truncated len32 header."}
        length = int.from_bytes(wire[:4], "big")
        if length > limit:
            return {"ok": False, "code": RPC_ERROR_CODES["too_big"], "error": f"Declared length {length} exceeds limit {limit}."}
        body = wire[4:]
        if len(body) != length:
            return {"ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": f"Length mismatch: declared {length}, got {len(body)}."}
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return {"ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": "Invalid JSON inside len32 frame."}
        if not isinstance(decoded, dict):
            return {"ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": "RPC frame must decode to a JSON object."}
        return {"ok": True, "operation": "decode", "framing": "len32", "payload": decoded}

    return {"ok": False, "error": f"Unsupported operation: {operation}. Use encode or decode."}


def _clone_channel(raw: dict[str, Any] | None, distro: str) -> dict[str, Any]:
    if isinstance(raw, dict):
        ch = dict(raw)
        ch.setdefault("name", distro)
        return ch
    base = DEFAULT_DISTROS.get(distro)
    if base is not None:
        return dict(base)
    return {
        "name": distro,
        "state": "stopped",
        "wsl_version": 2,
        "runtime_hint": "available",
        "in_flight": 0,
        "idle_sec": 0,
        "idle_ttl_sec": DEFAULT_IDLE_TTL_SEC,
        "generation": 1,
        "requests_served": 0,
        "total_latency_ms": 0.0,
    }


def manage_channel(
    action: str,
    distro: str = "Ubuntu",
    channel_state: dict[str, Any] | None = None,
    elapsed_sec: int = 0,
    latency_ms: float = 0.25,
    runtime_found: bool = True,
) -> dict[str, Any]:
    """Manage persistent in-distro channel health FSM (never closes active in-flight calls)."""
    act = (action or "status").strip().lower()
    ch = _clone_channel(channel_state, distro or "Ubuntu")

    if act == "status":
        return {"ok": True, "action": act, "channel": ch, "distros_catalog": sorted(DEFAULT_DISTROS.keys())}

    if act == "boot":
        if not runtime_found:
            ch["state"] = "degraded"
            ch["runtime_hint"] = "runtime_missing_on_non_login_path"
            return {
                "ok": True,
                "action": act,
                "channel": ch,
                "diagnosis": f"Agent runtime not found on non-login PATH in {ch['name']}; configure an explicit runtimePath.",
            }
        ch["state"] = "ready"
        ch["idle_sec"] = 0
        ch["runtime_hint"] = "available"
        return {"ok": True, "action": act, "channel": ch}

    if act == "request_start":
        if ch["state"] != "ready":
            return {"ok": False, "code": RPC_ERROR_CODES["channel_closed"], "error": f"Channel state is '{ch['state']}', boot first.", "channel": ch}
        ch["in_flight"] = int(ch.get("in_flight", 0)) + 1
        ch["idle_sec"] = 0
        return {"ok": True, "action": act, "channel": ch}

    if act == "request_end":
        ch["in_flight"] = max(0, int(ch.get("in_flight", 0)) - 1)
        ch["requests_served"] = int(ch.get("requests_served", 0)) + 1
        ch["total_latency_ms"] = round(float(ch.get("total_latency_ms", 0.0)) + max(0.0, float(latency_ms)), 3)
        if ch["in_flight"] == 0:
            ch["idle_sec"] = 0
        return {"ok": True, "action": act, "channel": ch}

    if act == "idle_tick":
        step = max(0, int(elapsed_sec))
        if ch["state"] != "ready":
            return {"ok": True, "action": act, "closed": False, "reason": "not_ready", "channel": ch}
        if int(ch.get("in_flight", 0)) > 0:
            # Critical invariant: active long-running request prevents idle shutdown
            ch["idle_sec"] = 0
            return {"ok": True, "action": act, "closed": False, "reason": "in_flight_protected", "channel": ch}
        ch["idle_sec"] = int(ch.get("idle_sec", 0)) + step
        if ch["idle_sec"] >= int(ch.get("idle_ttl_sec", DEFAULT_IDLE_TTL_SEC)):
            ch["state"] = "idle_closed"
            return {"ok": True, "action": act, "closed": True, "reason": "idle_ttl_exceeded", "channel": ch}
        return {"ok": True, "action": act, "closed": False, "reason": "within_ttl", "channel": ch}

    if act == "crash":
        ch["state"] = "degraded"
        ch["in_flight"] = 0
        ch["generation"] = int(ch.get("generation", 1)) + 1
        return {"ok": True, "action": act, "channel": ch, "code": RPC_ERROR_CODES["channel_closed"]}

    if act == "recover":
        ch["state"] = "ready"
        ch["idle_sec"] = 0
        ch["in_flight"] = 0
        ch["generation"] = int(ch.get("generation", 1)) + 1
        return {"ok": True, "action": act, "channel": ch}

    return {"ok": False, "error": f"Unknown channel action: {action}."}


def check_version_token(
    ino: int,
    size: int,
    mtime_ms: int,
    ctime_ms: int = 0,
    expected_token: str = "",
) -> dict[str, Any]:
    """Build an optimistic-concurrency version token and optionally verify it matches."""
    token = _compute_version_token(int(ino), int(size), int(mtime_ms), int(ctime_ms))
    if expected_token:
        matched = expected_token == token
        return {
            "ok": True,
            "token": token,
            "expected_token": expected_token,
            "matched": matched,
            "code": "" if matched else RPC_ERROR_CODES["stale_version"],
        }
    return {"ok": True, "token": token, "matched": True, "code": ""}


def _clone_vfs(vfs: dict[str, dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    source = vfs if isinstance(vfs, dict) else DEFAULT_VIRTUAL_FS
    return {k: dict(v) for k, v in source.items()}


def execute_batch_ops(
    operations: list[dict[str, Any]],
    workspace_root: str = "/srv/workspace",
    virtual_fs: dict[str, dict[str, Any]] | None = None,
    distro: str = "Ubuntu",
) -> dict[str, Any]:
    """Coalesce and execute a batch of workspace ops against a mockable in-distro agent."""
    if not isinstance(operations, list):
        return {"ok": False, "error": "operations must be a list."}
    fs_state = _clone_vfs(virtual_fs)
    results: list[dict[str, Any]] = []
    stat_cache: dict[str, dict[str, Any]] = {}
    coalesced_hits = 0

    for idx, op in enumerate(operations):
        if not isinstance(op, dict):
            results.append({"index": idx, "ok": False, "code": RPC_ERROR_CODES["bad_reply"], "error": "Op must be an object."})
            continue
        kind = str(op.get("op") or "").strip().lower()
        if kind == "ping":
            results.append({"index": idx, "op": "ping", "ok": True, "distro": distro, "at": _now_iso()})
            continue

        raw_path = str(op.get("path") or workspace_root)
        tr = translate_path(raw_path, target_style="posix", distro=distro, workspace_root=workspace_root)
        if not tr["ok"]:
            results.append({"index": idx, "op": kind, "ok": False, "code": tr.get("code", "ETRAVERSAL"), "error": tr["error"]})
            continue
        norm_path = tr["posix"]

        if kind == "stat":
            if norm_path in stat_cache:
                coalesced_hits += 1
                results.append({"index": idx, "op": "stat", "ok": True, "coalesced": True, **stat_cache[norm_path]})
                continue
            entry = fs_state.get(norm_path)
            if entry is None:
                # Check if it's a virtual directory prefix
                is_dir = any(p.startswith(norm_path.rstrip("/") + "/") for p in fs_state)
                if is_dir:
                    payload = {"path": norm_path, "kind": "dir", "size": 0, "version": "dir"}
                else:
                    results.append({"index": idx, "op": "stat", "ok": False, "code": RPC_ERROR_CODES["not_found"], "path": norm_path})
                    continue
            else:
                size = len(entry["content"].encode("utf-8"))
                payload = {
                    "path": norm_path,
                    "kind": "file",
                    "size": size,
                    "version": _compute_version_token(entry["ino"], size, entry["mtime_ms"], entry["ctime_ms"]),
                }
            stat_cache[norm_path] = payload
            results.append({"index": idx, "op": "stat", "ok": True, "coalesced": False, **payload})
            continue

        if kind == "read":
            entry = fs_state.get(norm_path)
            if entry is None:
                results.append({"index": idx, "op": "read", "ok": False, "code": RPC_ERROR_CODES["not_found"], "path": norm_path})
                continue
            size = len(entry["content"].encode("utf-8"))
            results.append(
                {
                    "index": idx,
                    "op": "read",
                    "ok": True,
                    "path": norm_path,
                    "content": entry["content"],
                    "version": _compute_version_token(entry["ino"], size, entry["mtime_ms"], entry["ctime_ms"]),
                }
            )
            continue

        if kind == "write":
            content = str(op.get("content") or "")
            expected_ver = str(op.get("expected_version") or "")
            existing = fs_state.get(norm_path)
            if existing is not None and expected_ver:
                cur_size = len(existing["content"].encode("utf-8"))
                cur_ver = _compute_version_token(existing["ino"], cur_size, existing["mtime_ms"], existing["ctime_ms"])
                if cur_ver != expected_ver:
                    results.append(
                        {
                            "index": idx,
                            "op": "write",
                            "ok": False,
                            "code": RPC_ERROR_CODES["stale_version"],
                            "path": norm_path,
                            "expected_version": expected_ver,
                            "actual_version": cur_ver,
                        }
                    )
                    continue
            ino = existing["ino"] if existing else 2000 + len(fs_state)
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            fs_state[norm_path] = {
                "kind": "file",
                "content": content,
                "ino": ino,
                "mtime_ms": now_ms,
                "ctime_ms": now_ms,
            }
            stat_cache.pop(norm_path, None)
            new_size = len(content.encode("utf-8"))
            results.append(
                {
                    "index": idx,
                    "op": "write",
                    "ok": True,
                    "path": norm_path,
                    "bytes_written": new_size,
                    "version": _compute_version_token(ino, new_size, now_ms, now_ms),
                    "crlf_preserved": "\r\n" in content,
                }
            )
            continue

        if kind == "search":
            pattern = str(op.get("pattern") or "")
            if not pattern:
                results.append({"index": idx, "op": "search", "ok": False, "error": "pattern is required."})
                continue
            prefix = norm_path.rstrip("/") + "/"
            matches: list[dict[str, Any]] = []
            for fpath, entry in sorted(fs_state.items()):
                if not fpath.startswith(prefix) and fpath != norm_path:
                    continue
                for line_no, line in enumerate(entry["content"].splitlines(), start=1):
                    if pattern.lower() in line.lower():
                        matches.append({"path": fpath, "line": line_no, "text": line.strip()})
            results.append({"index": idx, "op": "search", "ok": True, "pattern": pattern, "match_count": len(matches), "matches": matches})
            continue

        results.append({"index": idx, "op": kind, "ok": False, "code": RPC_ERROR_CODES["unknown_op"], "error": f"Unknown op: {kind}"})

    batch_digest = hashlib.sha256(json.dumps(operations, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]
    return {
        "ok": True,
        "batch_id": f"batch-{batch_digest}",
        "distro": distro,
        "total_ops": len(operations),
        "coalesced_hits": coalesced_hits,
        "succeeded": sum(1 for r in results if r.get("ok")),
        "failed": sum(1 for r in results if not r.get("ok")),
        "results": results,
    }


def benchmark_substrates(
    stat_count: int = 200,
    readdir_count: int = 40,
    search_ops: int = 5,
    exec_ops: int = 20,
) -> dict[str, Any]:
    """Compare latency across 9p_share, spawn_per_call, and persistent_agent substrates."""
    workload = {
        "stat": max(0, int(stat_count)),
        "readdir": max(0, int(readdir_count)),
        "search": max(0, int(search_ops)),
        "exec": max(0, int(exec_ops)),
    }
    totals: dict[str, float] = {}
    breakdown: dict[str, dict[str, float]] = {}
    for substrate, costs in SUBSTRATE_COSTS_MS.items():
        sub_detail = {op: round(cnt * costs[op], 2) for op, cnt in workload.items()}
        breakdown[substrate] = sub_detail
        totals[substrate] = round(sum(sub_detail.values()), 2)

    agent_ms = max(0.01, totals["persistent_agent"])
    return {
        "ok": True,
        "workload": workload,
        "totals_ms": totals,
        "breakdown_ms": breakdown,
        "speedup_vs_9p": round(totals["9p_share"] / agent_ms, 2),
        "speedup_vs_spawn": round(totals["spawn_per_call"] / agent_ms, 2),
        "saved_vs_9p_ms": round(totals["9p_share"] - totals["persistent_agent"], 2),
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "wsl_translate_path",
        "description": "Translate paths across POSIX, /mnt/<drive>, host drive, and UNC distro formats with traversal guard.",
        "inputSchema": {
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {"type": "string"},
                "target_style": {"type": "string", "enum": ["posix", "drive", "unc", "all"]},
                "distro": {"type": "string"},
                "workspace_root": {"type": "string"},
            },
        },
    },
    {
        "name": "wsl_frame_rpc",
        "description": "Encode or decode persistent in-distro agent RPC frames (jsonl or len32 length-prefixed hex).",
        "inputSchema": {
            "type": "object",
            "required": ["operation"],
            "properties": {
                "operation": {"type": "string", "enum": ["encode", "decode"]},
                "framing": {"type": "string", "enum": ["jsonl", "len32"]},
                "payload": {"type": "object"},
                "raw_frame": {"type": "string"},
                "request_id": {"type": "integer"},
                "max_frame_bytes": {"type": "integer"},
            },
        },
    },
    {
        "name": "wsl_distro_channel",
        "description": "Manage persistent in-distro channel health state machine with in-flight idle protection.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["status", "boot", "request_start", "request_end", "idle_tick", "crash", "recover"]},
                "distro": {"type": "string"},
                "channel_state": {"type": "object"},
                "elapsed_sec": {"type": "integer"},
                "latency_ms": {"type": "number"},
                "runtime_found": {"type": "boolean"},
            },
        },
    },
    {
        "name": "wsl_batch_ops",
        "description": "Coalesce and execute stat/read/write/search/ping ops against a mockable in-distro virtual FS.",
        "inputSchema": {
            "type": "object",
            "required": ["operations"],
            "properties": {
                "operations": {"type": "array", "items": {"type": "object"}},
                "workspace_root": {"type": "string"},
                "virtual_fs": {"type": "object"},
                "distro": {"type": "string"},
            },
        },
    },
    {
        "name": "wsl_version_token",
        "description": "Compute and optionally verify an optimistic-concurrency file version token.",
        "inputSchema": {
            "type": "object",
            "required": ["ino", "size", "mtime_ms"],
            "properties": {
                "ino": {"type": "integer"},
                "size": {"type": "integer"},
                "mtime_ms": {"type": "integer"},
                "ctime_ms": {"type": "integer"},
                "expected_token": {"type": "string"},
            },
        },
    },
    {
        "name": "wsl_benchmark_compare",
        "description": "Compare estimated latency across 9p_share, spawn_per_call, and persistent_agent substrates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "stat_count": {"type": "integer"},
                "readdir_count": {"type": "integer"},
                "search_ops": {"type": "integer"},
                "exec_ops": {"type": "integer"},
            },
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "wsl_translate_path":
        return translate_path(
            path=str(args.get("path", "")),
            target_style=str(args.get("target_style", "posix")),
            distro=str(args.get("distro", "Ubuntu")),
            workspace_root=str(args.get("workspace_root", "")),
        )
    if name == "wsl_frame_rpc":
        return frame_rpc(
            operation=str(args.get("operation", "encode")),
            framing=str(args.get("framing", "jsonl")),
            payload=args.get("payload"),
            raw_frame=str(args.get("raw_frame", "")),
            request_id=int(args.get("request_id", 1)),
            max_frame_bytes=int(args.get("max_frame_bytes", MAX_FRAME_BYTES)),
        )
    if name == "wsl_distro_channel":
        return manage_channel(
            action=str(args.get("action", "status")),
            distro=str(args.get("distro", "Ubuntu")),
            channel_state=args.get("channel_state"),
            elapsed_sec=int(args.get("elapsed_sec", 0)),
            latency_ms=float(args.get("latency_ms", 0.25)),
            runtime_found=bool(args.get("runtime_found", True)),
        )
    if name == "wsl_batch_ops":
        return execute_batch_ops(
            operations=args.get("operations") if isinstance(args.get("operations"), list) else [],
            workspace_root=str(args.get("workspace_root", "/srv/workspace")),
            virtual_fs=args.get("virtual_fs"),
            distro=str(args.get("distro", "Ubuntu")),
        )
    if name == "wsl_version_token":
        return check_version_token(
            ino=int(args.get("ino", 0)),
            size=int(args.get("size", 0)),
            mtime_ms=int(args.get("mtime_ms", 0)),
            ctime_ms=int(args.get("ctime_ms", 0)),
            expected_token=str(args.get("expected_token", "")),
        )
    if name == "wsl_benchmark_compare":
        return benchmark_substrates(
            stat_count=int(args.get("stat_count", 200)),
            readdir_count=int(args.get("readdir_count", 40)),
            search_ops=int(args.get("search_ops", 5)),
            exec_ops=int(args.get("exec_ops", 20)),
        )
    return {"ok": False, "error": f"Unknown tool: {name}", "available_tools": [t["name"] for t in TOOL_SPEC]}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI WSL Workspace CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP tool specifications as JSON.")
    parser.add_argument("--tool", type=str, help="Invoke a named MCP tool.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of tool arguments.")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin": PLUGIN_ID, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0

    if parsed.tool:
        try:
            payload = json.loads(parsed.args or "{}")
            if not isinstance(payload, dict):
                raise ValueError("--args must decode to a JSON object.")
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 2
        result = handle_tool(parsed.tool, payload)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok", True) else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
