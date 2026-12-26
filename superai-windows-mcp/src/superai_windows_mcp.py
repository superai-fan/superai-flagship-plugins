"""SuperAI Windows MCP Bridge — pure Python stdlib desktop automation MCP bridge engine.

Clean-room implementation modeling a zero-trust local bridge (`win-mcp-bridge`):
- MCP JSON-RPC 2.0 stdio envelope encoder/decoder
- Risk-tiered desktop automation tool catalog (safe-default exclusions)
- Hard master switch (starts OFF) + per-session lazy tool revelation
- Risk-tier ceiling, explicit confirmation for high-risk actions, sliding-window rate limiter
- Timeout/retry backoff planner and mockable local bridge dispatcher with redacted audit log
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

PLUGIN_ID = "superai-windows-mcp"
PLUGIN_VERSION = "1.0.0"

RISK_TIERS: tuple[str, ...] = ("low", "medium", "high")
RISK_RANK: dict[str, int] = {"low": 1, "medium": 2, "high": 3}

SUPPORTED_RPC_METHODS: frozenset[str] = frozenset({"initialize", "tools/list", "tools/call", "ping"})
RETRYABLE_ERROR_CODES: frozenset[str] = frozenset(
    {"bridge_timeout", "transport_reset", "adapter_busy", "transient_io"}
)
ALWAYS_PINNED_TOOL = "control_status"
DEFAULT_EXCLUDED: frozenset[str] = frozenset({"app_launch", "process_stop", "config_write"})

BRIDGE_CATALOG: dict[str, dict[str, Any]] = {
    "control_status": {
        "name": "control_status",
        "adapter": "win-mcp-bridge",
        "risk": "low",
        "description": "Inspect bridge loop health and active desktop session state.",
        "pinned": True,
    },
    "snapshot": {
        "name": "snapshot",
        "adapter": "ui-tree-adapter",
        "risk": "low",
        "description": "Capture accessibility tree text snapshot bounded by max_tree_elements.",
    },
    "screenshot": {
        "name": "screenshot",
        "adapter": "display-capture-adapter",
        "risk": "low",
        "description": "Plan scaled display capture using screenshot_scale preference.",
    },
    "display_inventory": {
        "name": "display_inventory",
        "adapter": "display-capture-adapter",
        "risk": "low",
        "description": "List connected display geometry and scale factors.",
    },
    "wait_for": {
        "name": "wait_for",
        "adapter": "win-mcp-bridge",
        "risk": "low",
        "description": "Wait until a bounded UI condition or timer expires.",
    },
    "click": {
        "name": "click",
        "adapter": "ui-input-adapter",
        "risk": "medium",
        "description": "Send a pointer click action envelope at target coordinates.",
    },
    "drag": {
        "name": "drag",
        "adapter": "ui-input-adapter",
        "risk": "medium",
        "description": "Send a drag gesture envelope between two coordinate points.",
    },
    "scroll": {
        "name": "scroll",
        "adapter": "ui-input-adapter",
        "risk": "medium",
        "description": "Send a directional scroll envelope to the active viewport.",
    },
    "type_text": {
        "name": "type_text",
        "adapter": "ui-input-adapter",
        "risk": "medium",
        "sensitive_args": True,
        "description": "Send text input to the focused element (redacted in audit logs).",
    },
    "clipboard_read": {
        "name": "clipboard_read",
        "adapter": "clipboard-adapter",
        "risk": "low",
        "description": "Read current clipboard payload summary via clipboard-adapter.",
    },
    "clipboard_write": {
        "name": "clipboard_write",
        "adapter": "clipboard-adapter",
        "risk": "medium",
        "sensitive_args": True,
        "description": "Write payload to clipboard via clipboard-adapter (redacted in audit logs).",
    },
    "process_list": {
        "name": "process_list",
        "adapter": "process-catalog",
        "risk": "low",
        "description": "Enumerate running desktop process summaries via process-catalog.",
    },
    "window_focus": {
        "name": "window_focus",
        "adapter": "window-adapter",
        "risk": "medium",
        "description": "Bring a matching desktop window to focus.",
    },
    "window_resize": {
        "name": "window_resize",
        "adapter": "window-adapter",
        "risk": "medium",
        "description": "Resize or reposition a target desktop window.",
    },
    "config_read": {
        "name": "config_read",
        "adapter": "config-store-hive",
        "risk": "low",
        "description": "Read non-sensitive configuration keys from config-store-hive.",
    },
    "app_launch": {
        "name": "app_launch",
        "adapter": "process-catalog",
        "risk": "high",
        "description": "Launch an allowlisted desktop application (excluded by default).",
    },
    "process_stop": {
        "name": "process_stop",
        "adapter": "process-catalog",
        "risk": "high",
        "description": "Terminate a target process identifier (excluded by default).",
    },
    "config_write": {
        "name": "config_write",
        "adapter": "config-store-hive",
        "risk": "high",
        "sensitive_args": True,
        "description": "Update a configuration entry in config-store-hive (excluded by default).",
    },
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(value: Any, length: int = 16) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:length]


def _clamp_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def _clamp_float(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def encode_jsonrpc_request(
    method: str,
    params: dict[str, Any] | None = None,
    req_id: int | str = 1,
) -> dict[str, Any]:
    """Build a valid MCP JSON-RPC 2.0 request envelope."""
    method_name = str(method or "").strip()
    if method_name not in SUPPORTED_RPC_METHODS:
        return {
            "ok": False,
            "error": {
                "code": -32601,
                "message": f"Unsupported MCP method '{method_name}'. Expected one of {sorted(SUPPORTED_RPC_METHODS)}",
            },
        }
    envelope = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": method_name,
        "params": dict(params) if isinstance(params, dict) else {},
    }
    return {"ok": True, "envelope": envelope, "wire": json.dumps(envelope, ensure_ascii=False)}


def decode_jsonrpc_message(raw_line: str) -> dict[str, Any]:
    """Validate and decode an MCP JSON-RPC 2.0 stdio message."""
    if not isinstance(raw_line, str) or not raw_line.strip():
        return {"ok": False, "error": {"code": -32700, "message": "Empty JSON-RPC message"}}
    try:
        parsed = json.loads(raw_line)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": {"code": -32700, "message": f"JSON parse error: {exc}"}}
    if not isinstance(parsed, dict) or parsed.get("jsonrpc") != "2.0":
        return {"ok": False, "error": {"code": -32600, "message": "Invalid Request: jsonrpc must be '2.0'"}}
    if "method" in parsed:
        method = str(parsed.get("method", ""))
        if method not in SUPPORTED_RPC_METHODS:
            return {"ok": False, "error": {"code": -32601, "message": f"Method not found: {method}"}}
        params = parsed.get("params", {})
        if params is not None and not isinstance(params, dict):
            return {"ok": False, "error": {"code": -32602, "message": "params must be an object"}}
        return {"ok": True, "kind": "request", "message": parsed}
    if "result" in parsed or "error" in parsed:
        return {"ok": True, "kind": "response", "message": parsed}
    return {"ok": False, "error": {"code": -32600, "message": "Invalid Request: missing method, result, or error"}}


class WindowsMcpBridgeEngine:
    """Zero-trust MCP bridge engine with hard switch, lazy exposure, risk gate & limiter."""

    def __init__(
        self,
        storage_path: str | Path | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._clock = clock or time.monotonic
        self.policy: dict[str, Any] = {
            "desktop_enabled": False,
            "lazy_tools": True,
            "max_risk_tier": "medium",
            "max_calls_per_minute": 30,
            "screenshot_scale": 0.75,
            "max_tree_elements": 500,
            "timeout_ms": 15000,
            "max_retries": 2,
            "backoff_ms": 250,
            "disable_flash": True,
        }
        self.excluded_tools: set[str] = set(DEFAULT_EXCLUDED)
        self.revealed_by_session: dict[str, set[str]] = {}
        self.call_timestamps: deque[float] = deque()
        self.audit_log: list[dict[str, Any]] = []
        self._seq: int = 0
        self.storage_path: Path | None = Path(storage_path).resolve() if storage_path else None
        if self.storage_path and self.storage_path.exists():
            self.load_snapshot(self.storage_path)

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def _record_audit(self, tool_name: str, session_id: str, outcome: str, reason: str, digest: str) -> dict[str, Any]:
        entry = {
            "audit_id": self._next_id("aud"),
            "tool": tool_name,
            "session_id": session_id,
            "outcome": outcome,
            "reason": reason,
            "digest": digest,
            "timestamp": _utc_now(),
        }
        self.audit_log.append(entry)
        if len(self.audit_log) > 100:
            self.audit_log = self.audit_log[-100:]
        return entry

    def snapshot_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": PLUGIN_ID,
            "version": PLUGIN_VERSION,
            "seq": self._seq,
            "policy": dict(self.policy),
            "excluded_tools": sorted(self.excluded_tools),
            "revealed_by_session": {sid: sorted(names) for sid, names in self.revealed_by_session.items()},
            "audit_log": list(self.audit_log[-50:]),
        }

    def save_snapshot(self, path: Path | None = None) -> Path:
        target = path or self.storage_path
        if target is None:
            raise ValueError("storage_path is required to persist state")
        resolved = Path(target).resolve()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.snapshot_dict(), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(dir=str(resolved.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, resolved)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return resolved

    def load_snapshot(self, path: Path) -> None:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self._seq = int(raw.get("seq", 0))
        if isinstance(raw.get("policy"), dict):
            self.policy.update(raw["policy"])
        if isinstance(raw.get("excluded_tools"), list):
            self.excluded_tools = {str(x) for x in raw["excluded_tools"] if str(x) != ALWAYS_PINNED_TOOL}
        if isinstance(raw.get("revealed_by_session"), dict):
            self.revealed_by_session = {
                str(sid): {str(t) for t in names}
                for sid, names in raw["revealed_by_session"].items()
                if isinstance(names, list)
            }
        if isinstance(raw.get("audit_log"), list):
            self.audit_log = list(raw["audit_log"])[-100:]

    def _maybe_persist(self) -> None:
        if self.storage_path is not None:
            self.save_snapshot(self.storage_path)

    def _prune_rate_window(self, now: float) -> None:
        cutoff = now - 60.0
        while self.call_timestamps and self.call_timestamps[0] < cutoff:
            self.call_timestamps.popleft()

    def catalog_ops(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "list")).strip().lower()
        session_id = str(args.get("session_id", "default")).strip() or "default"

        if action == "exclude":
            name = str(args.get("tool_name", "")).strip()
            if name == ALWAYS_PINNED_TOOL:
                return {"ok": False, "error": f"Tool '{ALWAYS_PINNED_TOOL}' is pinned and cannot be excluded"}
            if name not in BRIDGE_CATALOG:
                return {"ok": False, "error": f"Unknown bridge tool: {name}"}
            self.excluded_tools.add(name)
            self._maybe_persist()
            return {"ok": True, "excluded_tools": sorted(self.excluded_tools)}

        if action == "include":
            name = str(args.get("tool_name", "")).strip()
            if name not in BRIDGE_CATALOG:
                return {"ok": False, "error": f"Unknown bridge tool: {name}"}
            self.excluded_tools.discard(name)
            self._maybe_persist()
            return {"ok": True, "excluded_tools": sorted(self.excluded_tools)}

        if action == "reveal":
            if not self.policy["desktop_enabled"]:
                return {"ok": False, "error": "desktop_disabled", "message": "Enable desktop_enabled before revealing tools"}
            query = str(args.get("query", "")).strip().lower()
            req_names = args.get("names")
            target_names: list[str] = []
            for tname, spec in sorted(BRIDGE_CATALOG.items()):
                if tname in self.excluded_tools:
                    continue
                if isinstance(req_names, list) and req_names:
                    if tname not in req_names:
                        continue
                elif query:
                    hay = f"{tname} {spec['adapter']} {spec['description']}".lower()
                    if query not in hay:
                        continue
                target_names.append(tname)
            revealed = self.revealed_by_session.setdefault(session_id, set())
            revealed.update(target_names)
            self._maybe_persist()
            return {
                "ok": True,
                "session_id": session_id,
                "revealed_now": target_names,
                "revealed_total": sorted(revealed),
            }

        if action == "list":
            risk_filter = str(args.get("risk", "")).strip().lower()
            query = str(args.get("query", "")).strip().lower()
            include_excluded = bool(args.get("include_excluded", False))
            revealed = self.revealed_by_session.get(session_id, set())
            items: list[dict[str, Any]] = []
            for tname, spec in sorted(BRIDGE_CATALOG.items()):
                is_excl = tname in self.excluded_tools
                if is_excl and not include_excluded:
                    continue
                if risk_filter and spec["risk"] != risk_filter:
                    continue
                if query:
                    hay = f"{tname} {spec['adapter']} {spec['description']}".lower()
                    if query not in hay:
                        continue
                items.append(
                    {
                        **spec,
                        "excluded": is_excl,
                        "revealed": (not self.policy["lazy_tools"]) or (tname in revealed),
                    }
                )
            return {"ok": True, "count": len(items), "tools": items}

        return {"ok": False, "error": f"Unsupported catalog action: {action}"}

    def policy_ops(self, args: dict[str, Any]) -> dict[str, Any]:
        clamped_notes: list[str] = []
        if "desktop_enabled" in args:
            self.policy["desktop_enabled"] = bool(args["desktop_enabled"])
        if "lazy_tools" in args:
            self.policy["lazy_tools"] = bool(args["lazy_tools"])
        if "disable_flash" in args:
            self.policy["disable_flash"] = bool(args["disable_flash"])
        if "max_risk_tier" in args:
            tier = str(args["max_risk_tier"]).strip().lower()
            if tier not in RISK_TIERS:
                return {"ok": False, "error": f"Invalid max_risk_tier '{tier}'. Expected {list(RISK_TIERS)}"}
            self.policy["max_risk_tier"] = tier
        if "max_calls_per_minute" in args:
            val = _clamp_int(args["max_calls_per_minute"], 30, 1, 300)
            if val != args["max_calls_per_minute"]:
                clamped_notes.append(f"max_calls_per_minute clamped to {val}")
            self.policy["max_calls_per_minute"] = val
        if "screenshot_scale" in args:
            val_f = round(_clamp_float(args["screenshot_scale"], 0.75, 0.1, 1.0), 2)
            self.policy["screenshot_scale"] = val_f
        if "max_tree_elements" in args:
            self.policy["max_tree_elements"] = _clamp_int(args["max_tree_elements"], 500, 50, 2000)
        if "timeout_ms" in args:
            self.policy["timeout_ms"] = _clamp_int(args["timeout_ms"], 15000, 100, 60000)
        if "max_retries" in args:
            self.policy["max_retries"] = _clamp_int(args["max_retries"], 2, 0, 5)
        if "backoff_ms" in args:
            self.policy["backoff_ms"] = _clamp_int(args["backoff_ms"], 250, 50, 5000)

        self._maybe_persist()
        return {"ok": True, "policy": dict(self.policy), "warnings": clamped_notes}

    def retry_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        error_code = str(args.get("error_code", "bridge_timeout")).strip().lower()
        max_retries = _clamp_int(args.get("max_retries", self.policy["max_retries"]), 2, 0, 5)
        base_ms = _clamp_int(args.get("backoff_ms", self.policy["backoff_ms"]), 250, 50, 5000)
        retryable = error_code in RETRYABLE_ERROR_CODES
        schedule: list[dict[str, Any]] = []
        if retryable:
            for attempt in range(1, max_retries + 1):
                delay = min(base_ms * (2 ** (attempt - 1)), 15000)
                schedule.append({"attempt": attempt, "delay_ms": delay})
        return {
            "ok": True,
            "error_code": error_code,
            "retryable": retryable,
            "max_retries": max_retries if retryable else 0,
            "total_wait_ms": sum(item["delay_ms"] for item in schedule),
            "schedule": schedule,
        }

    def dispatch(self, args: dict[str, Any]) -> dict[str, Any]:
        tool_name = str(args.get("tool_name", "")).strip()
        session_id = str(args.get("session_id", "default")).strip() or "default"
        call_args = dict(args.get("arguments", {})) if isinstance(args.get("arguments"), dict) else {}
        confirmed = bool(args.get("confirmed", False))
        req_digest = _digest({"tool": tool_name, "session": session_id, "args_keys": sorted(call_args.keys())}, 16)

        if tool_name not in BRIDGE_CATALOG:
            audit = self._record_audit(tool_name, session_id, "denied", "unknown_tool", req_digest)
            return {"ok": False, "error": "unknown_tool", "message": f"Unknown bridge tool: {tool_name}", "audit": audit}

        spec = BRIDGE_CATALOG[tool_name]
        if not self.policy["desktop_enabled"]:
            audit = self._record_audit(tool_name, session_id, "denied", "desktop_disabled", req_digest)
            return {"ok": False, "error": "desktop_disabled", "message": "Bridge master switch is OFF", "audit": audit}

        if tool_name in self.excluded_tools:
            audit = self._record_audit(tool_name, session_id, "denied", "tool_excluded", req_digest)
            return {"ok": False, "error": "tool_excluded", "message": f"Tool '{tool_name}' is excluded by policy", "audit": audit}

        if self.policy["lazy_tools"]:
            revealed = self.revealed_by_session.get(session_id, set())
            if tool_name not in revealed:
                audit = self._record_audit(tool_name, session_id, "denied", "tool_not_revealed", req_digest)
                return {
                    "ok": False,
                    "error": "tool_not_revealed",
                    "message": f"Reveal '{tool_name}' via win_mcp_catalog(action='reveal') before calling",
                    "audit": audit,
                }

        tool_rank = RISK_RANK[spec["risk"]]
        ceiling_rank = RISK_RANK[self.policy["max_risk_tier"]]
        if tool_rank > ceiling_rank:
            audit = self._record_audit(tool_name, session_id, "denied", "risk_tier_exceeded", req_digest)
            return {
                "ok": False,
                "error": "risk_tier_exceeded",
                "tool_risk": spec["risk"],
                "max_risk_tier": self.policy["max_risk_tier"],
                "audit": audit,
            }

        if spec["risk"] == "high" and not confirmed:
            audit = self._record_audit(tool_name, session_id, "denied", "confirmation_required", req_digest)
            return {
                "ok": False,
                "error": "confirmation_required",
                "message": "High-risk tool requires confirmed=true",
                "audit": audit,
            }

        now = self._clock()
        self._prune_rate_window(now)
        if len(self.call_timestamps) >= self.policy["max_calls_per_minute"]:
            audit = self._record_audit(tool_name, session_id, "denied", "rate_limited", req_digest)
            return {
                "ok": False,
                "error": "rate_limited",
                "limit_per_minute": self.policy["max_calls_per_minute"],
                "audit": audit,
            }
        self.call_timestamps.append(now)

        rpc_env = encode_jsonrpc_request("tools/call", {"name": tool_name, "arguments": call_args}, req_id=self._seq + 1)
        audit = self._record_audit(tool_name, session_id, "simulated_ok", "dispatched", req_digest)
        self._maybe_persist()
        return {
            "ok": True,
            "simulated": True,
            "tool_name": tool_name,
            "adapter": spec["adapter"],
            "risk": spec["risk"],
            "request_digest": req_digest,
            "timeout_ms": self.policy["timeout_ms"],
            "rpc_envelope": rpc_env["envelope"],
            "args_redacted": bool(spec.get("sensitive_args", False)),
            "result": {
                "status": "ok",
                "adapter": spec["adapter"],
                "summary": f"Simulated {tool_name} call completed via {spec['adapter']}",
                "screenshot_scale": self.policy["screenshot_scale"] if tool_name == "screenshot" else None,
                "max_tree_elements": self.policy["max_tree_elements"] if tool_name == "snapshot" else None,
            },
            "audit": audit,
        }

    def doctor(self) -> dict[str, Any]:
        now = self._clock()
        self._prune_rate_window(now)
        active_count = len(BRIDGE_CATALOG) - len(self.excluded_tools)
        return {
            "ok": True,
            "plugin_id": PLUGIN_ID,
            "version": PLUGIN_VERSION,
            "bridge_name": "win-mcp-bridge",
            "desktop_enabled": bool(self.policy["desktop_enabled"]),
            "lazy_tools": bool(self.policy["lazy_tools"]),
            "catalog_total": len(BRIDGE_CATALOG),
            "active_tools": active_count,
            "excluded_tools": sorted(self.excluded_tools),
            "pinned_tool": ALWAYS_PINNED_TOOL,
            "policy": dict(self.policy),
            "rate_window_used": len(self.call_timestamps),
            "revealed_sessions": {sid: len(names) for sid, names in self.revealed_by_session.items()},
            "recent_audit": list(self.audit_log[-10:]),
            "persistence_enabled": self.storage_path is not None,
        }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "win_mcp_catalog",
        "description": "List, filter, exclude, include, or lazily reveal Windows desktop bridge tools per session.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "reveal", "exclude", "include"], "default": "list"},
                "session_id": {"type": "string", "default": "default"},
                "tool_name": {"type": "string"},
                "risk": {"type": "string", "enum": list(RISK_TIERS)},
                "query": {"type": "string"},
                "names": {"type": "array", "items": {"type": "string"}},
                "include_excluded": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "win_mcp_policy",
        "description": "Configure hard desktop_enabled switch, lazy_tools mode, max_risk_tier, rate limit, screenshot_scale, and timeout/retry settings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "desktop_enabled": {"type": "boolean"},
                "lazy_tools": {"type": "boolean"},
                "disable_flash": {"type": "boolean"},
                "max_risk_tier": {"type": "string", "enum": list(RISK_TIERS)},
                "max_calls_per_minute": {"type": "integer", "minimum": 1, "maximum": 300},
                "screenshot_scale": {"type": "number", "minimum": 0.1, "maximum": 1.0},
                "max_tree_elements": {"type": "integer", "minimum": 50, "maximum": 2000},
                "timeout_ms": {"type": "integer", "minimum": 100, "maximum": 60000},
                "max_retries": {"type": "integer", "minimum": 0, "maximum": 5},
                "backoff_ms": {"type": "integer", "minimum": 50, "maximum": 5000},
            },
        },
    },
    {
        "name": "win_mcp_codec",
        "description": "Encode or decode MCP JSON-RPC 2.0 stdio bridge envelopes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["encode", "decode"], "default": "encode"},
                "method": {"type": "string"},
                "params": {"type": "object"},
                "req_id": {"type": ["integer", "string"], "default": 1},
                "raw_line": {"type": "string"},
            },
        },
    },
    {
        "name": "win_mcp_dispatch",
        "description": "Dispatch a desktop bridge tool call through the hard switch, exclusion list, lazy revelation gate, risk ceiling, rate limiter, and mockable runner.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tool_name": {"type": "string"},
                "session_id": {"type": "string", "default": "default"},
                "arguments": {"type": "object"},
                "confirmed": {"type": "boolean", "default": False},
            },
            "required": ["tool_name"],
        },
    },
    {
        "name": "win_mcp_retry_plan",
        "description": "Compute exponential backoff retry schedule for transient vs non-retryable bridge error codes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "error_code": {"type": "string", "default": "bridge_timeout"},
                "max_retries": {"type": "integer", "minimum": 0, "maximum": 5},
                "backoff_ms": {"type": "integer", "minimum": 50, "maximum": 5000},
            },
        },
    },
    {
        "name": "win_mcp_doctor",
        "description": "Return diagnostic health snapshot of win-mcp-bridge policy, exclusions, rate window, and redacted audit trail.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

_DEFAULT_ENGINE = WindowsMcpBridgeEngine()


def handle_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    engine: WindowsMcpBridgeEngine | None = None,
) -> dict[str, Any]:
    """Dispatch an MCP tool call to the Windows MCP bridge engine."""
    args = arguments if isinstance(arguments, dict) else {}
    target = engine if engine is not None else _DEFAULT_ENGINE
    if name == "win_mcp_catalog":
        return target.catalog_ops(args)
    if name == "win_mcp_policy":
        return target.policy_ops(args)
    if name == "win_mcp_codec":
        if str(args.get("action", "encode")).lower() == "decode":
            return decode_jsonrpc_message(str(args.get("raw_line", "")))
        return encode_jsonrpc_request(str(args.get("method", "tools/list")), args.get("params"), args.get("req_id", 1))
    if name == "win_mcp_dispatch":
        return target.dispatch(args)
    if name == "win_mcp_retry_plan":
        return target.retry_plan(args)
    if name == "win_mcp_doctor":
        return target.doctor()
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Windows MCP Bridge CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON string of tool arguments.")
    parser.add_argument("--store", type=str, default=None, help="Optional JSON snapshot file path.")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0

    if not parsed.tool:
        parser.error("Provide --list-tools or --tool <name>")

    try:
        tool_args = json.loads(parsed.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"Invalid --args JSON: {exc}"}, ensure_ascii=False))
        return 2

    if not isinstance(tool_args, dict):
        print(json.dumps({"ok": False, "error": "--args must decode to a JSON object"}, ensure_ascii=False))
        return 2

    engine = WindowsMcpBridgeEngine(storage_path=parsed.store) if parsed.store else _DEFAULT_ENGINE
    result = handle_tool(parsed.tool, tool_args, engine=engine)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", False) else 1


if __name__ == "__main__":
    sys.exit(main())
