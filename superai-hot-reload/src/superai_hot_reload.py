"""SuperAI Hot Reload — pure stdlib lossless reload planner, guard, rollback, and telemetry engine.

Provides zero-dependency runtime reload safety primitives:
- Module reload DAG planner using Kahn topological sort with cycle detection and left-out tracking
- Active-session preservation guard protecting turns, subagents, terminals, drafts, and attachments
- Trusted-origin host validator (loopback, .local, private host rules, wildcard suffix allowlist)
- Point-in-time snapshot and rollback manager with SHA-256 manifest digests
- Memory, lag, frame-time, and error-rate health probe with actionable recommendations
- MCP TOOL_SPEC dispatch and CLI entrypoint
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass, field
import hashlib
import json
import math
import re
import sys
import time
from typing import Any

PLUGIN_ID = "superai-hot-reload"
PLUGIN_VERSION = "1.0.0"

_HOST_PORT_RE = re.compile(r"^(\*\.)?([a-z0-9](?:[a-z0-9.-]*[a-z0-9])?)(?::([0-9]{1,5}))?$")
_MODULE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:@/-]{0,80}$")


def _as_non_neg_float(value: Any, field_name: str, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"Field '{field_name}' must be numeric, not bool")
    if isinstance(value, (int, float)):
        fv = float(value)
        if not math.isfinite(fv) or fv < 0.0:
            raise ValueError(f"Field '{field_name}' must be a finite non-negative number")
        return fv
    raise ValueError(f"Field '{field_name}' must be numeric")


def _as_non_neg_int(value: Any, field_name: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"Field '{field_name}' must be an integer, not bool")
    if isinstance(value, (int, float)):
        iv = int(value)
        if iv < 0:
            raise ValueError(f"Field '{field_name}' must be non-negative")
        return iv
    raise ValueError(f"Field '{field_name}' must be numeric")


def _digest_manifest(modules: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        sorted(
            (
                {
                    "id": m.get("id", ""),
                    "version": m.get("version", "0.0.0"),
                    "revision": m.get("revision", "r0"),
                    "status": m.get("status", "active"),
                }
                for m in modules
            ),
            key=lambda x: x["id"],
        ),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _normalize_host_entry(raw: str) -> tuple[str, int | None, bool] | None:
    text = raw.strip().lower()
    if not text or text.startswith("#") or text == "*":
        return None
    m = _HOST_PORT_RE.match(text)
    if not m:
        return None
    is_wild = bool(m.group(1))
    host = m.group(2)
    port_str = m.group(3)
    if is_wild and "." not in host:
        return None
    port = int(port_str) if port_str is not None else None
    if port is not None and not (1 <= port <= 65535):
        return None
    return host, port, is_wild


def validate_origin(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate a reload request origin host against loopback, .local, and trusted allowlist rules."""
    raw_origin = str(arguments.get("origin") or "").strip().lower()
    if not raw_origin:
        return {
            "plugin_id": PLUGIN_ID,
            "allowed": False,
            "status_code": 403,
            "reason": "Missing request origin header.",
            "rejected_patterns": [],
        }

    # Strip scheme if caller passed a full URL origin
    stripped = raw_origin
    if "://" in stripped:
        stripped = stripped.split("://", 1)[1]
    stripped = stripped.split("/", 1)[0]

    parsed = _normalize_host_entry(stripped)
    if parsed is None or parsed[2]:
        return {
            "plugin_id": PLUGIN_ID,
            "origin": raw_origin,
            "allowed": False,
            "status_code": 403,
            "reason": f"Malformed or disallowed origin '{raw_origin}'.",
            "rejected_patterns": [],
        }
    req_host, req_port, _ = parsed

    same_origin = arguments.get("same_origin")
    if same_origin is False:
        return {
            "plugin_id": PLUGIN_ID,
            "origin": raw_origin,
            "allowed": False,
            "status_code": 403,
            "reason": "Cross-origin reload request rejected.",
            "rejected_patterns": [],
        }

    if arguments.get("has_reload_header", True) is False:
        return {
            "plugin_id": PLUGIN_ID,
            "origin": raw_origin,
            "allowed": False,
            "status_code": 403,
            "reason": "Missing required reload confirmation header.",
            "rejected_patterns": [],
        }

    is_loopback = req_host == "localhost" or req_host.endswith(".localhost") or req_host == "ip6-localhost"
    is_local_mdns = req_host.endswith(".local")
    if is_loopback or is_local_mdns:
        return {
            "plugin_id": PLUGIN_ID,
            "origin": raw_origin,
            "host": req_host,
            "port": req_port,
            "allowed": True,
            "status_code": 200,
            "matched_rule": "loopback" if is_loopback else "local-mdns",
            "reason": "Origin belongs to trusted local host namespace.",
            "rejected_patterns": [],
        }

    trusted_hosts = arguments.get("trusted_hosts") or []
    if not isinstance(trusted_hosts, list):
        raise ValueError("Field 'trusted_hosts' must be a list of host patterns")

    rejected_patterns: list[str] = []
    for entry in trusted_hosts:
        raw_pat = str(entry).strip()
        if not raw_pat or raw_pat.startswith("#"):
            continue
        if raw_pat == "*":
            rejected_patterns.append("Bare '*' wildcard is ignored for safety.")
            continue
        pat = _normalize_host_entry(raw_pat)
        if pat is None:
            rejected_patterns.append(f"Ignored invalid pattern '{raw_pat}'.")
            continue
        p_host, p_port, p_wild = pat
        if p_port is not None and p_port != req_port:
            continue
        if p_wild:
            if req_host.endswith("." + p_host) and req_host != p_host:
                return {
                    "plugin_id": PLUGIN_ID,
                    "origin": raw_origin,
                    "host": req_host,
                    "port": req_port,
                    "allowed": True,
                    "status_code": 200,
                    "matched_rule": raw_pat,
                    "reason": f"Origin matched trusted wildcard rule '{raw_pat}'.",
                    "rejected_patterns": rejected_patterns,
                }
        elif req_host == p_host:
            return {
                "plugin_id": PLUGIN_ID,
                "origin": raw_origin,
                "host": req_host,
                "port": req_port,
                "allowed": True,
                "status_code": 200,
                "matched_rule": raw_pat,
                "reason": f"Origin matched trusted host rule '{raw_pat}'.",
                "rejected_patterns": rejected_patterns,
            }

    return {
        "plugin_id": PLUGIN_ID,
        "origin": raw_origin,
        "host": req_host,
        "port": req_port,
        "allowed": False,
        "status_code": 403,
        "matched_rule": None,
        "reason": f"Refused reload press from untrusted host '{req_host}'.",
        "rejected_patterns": rejected_patterns,
    }


def plan_reload_dag(arguments: dict[str, Any]) -> dict[str, Any]:
    """Compute topological reload order, cycle detection, and left-out / broken module checks."""
    raw_modules = arguments.get("modules")
    if not isinstance(raw_modules, list):
        raise ValueError("Field 'modules' must be a list of module descriptors")

    target_ids_raw = arguments.get("target_ids")
    target_set = set(str(x) for x in target_ids_raw) if isinstance(target_ids_raw, list) and target_ids_raw else None

    modules_by_id: dict[str, dict[str, Any]] = {}
    left_out: list[str] = []
    broken: list[str] = []
    boot_failures: list[str] = []

    for idx, entry in enumerate(raw_modules):
        if not isinstance(entry, dict):
            raise ValueError(f"Module entry at index {idx} must be an object")
        mod_id = str(entry.get("id") or "").strip()
        if not mod_id or not _MODULE_ID_RE.match(mod_id):
            raise ValueError(f"Invalid module id at index {idx}: '{mod_id}'")
        status = str(entry.get("status") or "active").lower()
        deps = [str(d).strip() for d in (entry.get("depends_on") or []) if str(d).strip()]
        normalized = {
            "id": mod_id,
            "version": str(entry.get("version") or "1.0.0"),
            "revision": str(entry.get("revision") or "r1"),
            "status": status,
            "depends_on": deps,
            "required": bool(entry.get("required", True)),
            "owns_tasks": bool(entry.get("owns_tasks", False)),
            "boot_failed": bool(entry.get("boot_failed", False)),
        }
        modules_by_id[mod_id] = normalized
        if status in ("removed", "disabled", "left_out"):
            left_out.append(mod_id)
        elif status in ("broken", "error", "failed"):
            if normalized["required"]:
                broken.append(mod_id)
        if normalized["boot_failed"]:
            boot_failures.append(mod_id)

    missing_deps: list[dict[str, str]] = []
    adj: dict[str, list[str]] = {mid: [] for mid in modules_by_id}
    in_degree: dict[str, int] = {mid: 0 for mid in modules_by_id}

    for mid, mod in modules_by_id.items():
        if mod["status"] in ("removed", "disabled", "left_out"):
            continue
        for dep in mod["depends_on"]:
            if dep not in modules_by_id:
                missing_deps.append({"module": mid, "missing": dep})
            elif modules_by_id[dep]["status"] in ("removed", "disabled", "left_out"):
                missing_deps.append({"module": mid, "missing": dep})
            else:
                adj[dep].append(mid)
                in_degree[mid] += 1

    active_ids = [mid for mid, m in modules_by_id.items() if m["status"] not in ("removed", "disabled", "left_out")]
    queue: deque[str] = deque(sorted(mid for mid in active_ids if in_degree[mid] == 0))
    order: list[str] = []

    while queue:
        cur = queue.popleft()
        order.append(cur)
        for nxt in sorted(adj[cur]):
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    cycle_nodes = sorted(mid for mid in active_ids if mid not in order)

    # Expand impacted targets downstream through dependents
    impacted_set: set[str]
    if target_set is None:
        impacted_set = set(order)
    else:
        impacted_set = set()
        bfs = deque([tid for tid in target_set if tid in modules_by_id])
        while bfs:
            node = bfs.popleft()
            if node in impacted_set:
                continue
            impacted_set.add(node)
            for nxt in adj.get(node, []):
                bfs.append(nxt)
    reload_order = [mid for mid in order if mid in impacted_set]

    rehearsal_ok = len(cycle_nodes) == 0 and len(missing_deps) == 0 and len(broken) == 0
    return {
        "plugin_id": PLUGIN_ID,
        "manifest_digest": _digest_manifest(list(modules_by_id.values())),
        "total_modules": len(modules_by_id),
        "active_count": len(active_ids),
        "reload_order": reload_order,
        "teardown_order": list(reversed(reload_order)),
        "cycle_nodes": cycle_nodes,
        "missing_dependencies": missing_deps,
        "broken_required": sorted(broken),
        "boot_failures": sorted(boot_failures),
        "left_out": sorted(left_out),
        "rehearsal_ok": rehearsal_ok,
        "verdict": "ok" if rehearsal_ok else "blocked",
    }


def check_session_guard(arguments: dict[str, Any]) -> dict[str, Any]:
    """Evaluate active-session preservation rules before executing reload or UI rebuild."""
    initiator = str(arguments.get("initiator") or "human").lower()
    if initiator not in ("human", "agent"):
        raise ValueError("Field 'initiator' must be 'human' or 'agent'")

    swap_code = bool(arguments.get("swap_plugin_code", True))
    rebuild_ui = bool(arguments.get("rebuild_interface", True))
    allow_agent = bool(arguments.get("allow_agent_reload", False))

    running_turns = _as_non_neg_int(arguments.get("running_turns"), "running_turns", 0)
    running_subagents = _as_non_neg_int(arguments.get("running_subagents"), "running_subagents", 0)
    running_terminals = _as_non_neg_int(arguments.get("running_terminals"), "running_terminals", 0)
    queued_messages = _as_non_neg_int(arguments.get("queued_messages"), "queued_messages", 0)
    draft_chars = _as_non_neg_int(arguments.get("draft_chars"), "draft_chars", 0)
    draft_attachments = _as_non_neg_int(arguments.get("draft_attachments"), "draft_attachments", 0)
    unsaved_changes = bool(arguments.get("unsaved_changes", False))
    open_modal = bool(arguments.get("open_modal", False))
    flags_readable = bool(arguments.get("flags_readable", True))
    broken_required = arguments.get("broken_required") or []

    blockers: list[dict[str, str]] = []
    warnings: list[str] = []

    if not flags_readable:
        blockers.append({"code": "flags_unreadable", "message": "Reload control flags could not be read safely."})

    if not swap_code and not rebuild_ui:
        blockers.append({"code": "noop_disabled", "message": "Both plugin swap and interface rebuild are turned off."})

    if initiator == "agent":
        if not allow_agent:
            blockers.append({
                "code": "agent_disabled",
                "message": "Agent-initiated reload is disabled; enable the toggle first.",
            })
        if running_subagents > 0:
            blockers.append({
                "code": "subagents_active",
                "message": f"{running_subagents} active subagent(s) running; wait for completion or reload manually.",
            })
        if rebuild_ui:
            warnings.append("Agent reload applies host plugin code only; interface rebuild stays user-controlled.")
            rebuild_ui = False

    if rebuild_ui:
        if unsaved_changes:
            blockers.append({"code": "unsaved_changes", "message": "Unsaved edits detected; save before rebuilding UI."})
        if open_modal:
            blockers.append({"code": "modal_open", "message": "Close active modal dialogs before rebuilding UI."})
        if draft_attachments > 0:
            blockers.append({
                "code": "draft_attachments",
                "message": f"{draft_attachments} unsent attachment(s) live in page memory; send or remove before rebuild.",
            })

    if isinstance(broken_required, list) and broken_required:
        blockers.append({
            "code": "broken_required_modules",
            "message": f"Required module(s) unhealthy: {', '.join(str(x) for x in broken_required)}.",
        })

    if arguments.get("origin"):
        origin_res = validate_origin(
            {
                "origin": arguments["origin"],
                "trusted_hosts": arguments.get("trusted_hosts", []),
                "same_origin": arguments.get("same_origin", True),
                "has_reload_header": arguments.get("has_reload_header", True),
            }
        )
        if not origin_res["allowed"]:
            blockers.append({"code": "origin_refused", "message": origin_res["reason"]})

    if running_turns > 0:
        warnings.append(f"{running_turns} host turn(s) will continue running undisturbed.")
    if draft_chars > 0:
        warnings.append(f"Unsent text draft ({draft_chars} chars) will be flushed and preserved.")

    allowed = len(blockers) == 0
    return {
        "plugin_id": PLUGIN_ID,
        "allowed": allowed,
        "initiator": initiator,
        "effective_actions": {
            "swap_plugin_code": swap_code if allowed else False,
            "rebuild_interface": rebuild_ui if allowed else False,
        },
        "preserved_state": {
            "running_turns": running_turns,
            "running_subagents": running_subagents,
            "running_terminals": running_terminals,
            "queued_messages": queued_messages,
            "draft_chars_saved": draft_chars,
        },
        "blockers": blockers,
        "warnings": warnings,
    }


def probe_health(arguments: dict[str, Any]) -> dict[str, Any]:
    """Score runtime health from memory, event-loop lag, frame p95, and error metrics."""
    lag_ms = _as_non_neg_float(arguments.get("event_loop_lag_ms"), "event_loop_lag_ms", 8.0)
    memory_mb = _as_non_neg_float(arguments.get("memory_mb"), "memory_mb", 180.0)
    baseline_mb = max(1.0, _as_non_neg_float(arguments.get("baseline_memory_mb"), "baseline_memory_mb", 120.0))
    frame_p95_ms = _as_non_neg_float(arguments.get("frame_p95_ms"), "frame_p95_ms", 16.0)
    error_count = _as_non_neg_int(arguments.get("error_count"), "error_count", 0)
    uptime_hours = _as_non_neg_float(arguments.get("uptime_hours"), "uptime_hours", 1.0)

    mem_ratio = memory_mb / baseline_mb
    score = 100
    issues: list[str] = []

    if lag_ms >= 150.0:
        score -= 35
        issues.append(f"High event-loop lag ({lag_ms:.1f} ms)")
    elif lag_ms >= 60.0:
        score -= 18
        issues.append(f"Elevated event-loop lag ({lag_ms:.1f} ms)")

    if mem_ratio >= 2.8:
        score -= 30
        issues.append(f"Memory grew {mem_ratio:.2f}x over baseline")
    elif mem_ratio >= 1.8:
        score -= 14
        issues.append(f"Memory grew {mem_ratio:.2f}x over baseline")

    if frame_p95_ms >= 50.0:
        score -= 22
        issues.append(f"Sluggish frame rendering p95 ({frame_p95_ms:.1f} ms)")
    elif frame_p95_ms >= 28.0:
        score -= 10
        issues.append(f"Moderate frame jitter p95 ({frame_p95_ms:.1f} ms)")

    if error_count >= 5:
        score -= 25
        issues.append(f"Repeated module errors ({error_count})")
    elif error_count > 0:
        score -= 8 * error_count
        issues.append(f"Recent module error(s) ({error_count})")

    score = max(0, min(100, score))
    if score >= 80:
        status = "healthy"
        recommendation = "No reload needed; runtime responsiveness is healthy."
    elif score >= 50:
        status = "degraded"
        recommendation = "Trigger an interface rebuild to reclaim UI memory and smooth frame times."
    else:
        status = "critical"
        recommendation = "Rollback recent changes or run a guarded plugin swap + interface rebuild."

    return {
        "plugin_id": PLUGIN_ID,
        "health_score": score,
        "status": status,
        "metrics": {
            "event_loop_lag_ms": lag_ms,
            "memory_mb": memory_mb,
            "memory_growth_ratio": round(mem_ratio, 2),
            "frame_p95_ms": frame_p95_ms,
            "error_count": error_count,
            "uptime_hours": uptime_hours,
        },
        "issues": issues,
        "recommendation": recommendation,
    }


@dataclass
class _ReloadStore:
    snapshots: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    page_gen: int = 1


_DEFAULT_STORE = _ReloadStore()


def manage_snapshots(arguments: dict[str, Any], store: _ReloadStore | None = None) -> dict[str, Any]:
    """Create, list, or rollback immutable module snapshots."""
    st = _DEFAULT_STORE if store is None else store
    action = str(arguments.get("action") or "list").lower()
    if action not in ("create", "list", "rollback", "reset"):
        raise ValueError("Field 'action' must be one of: create, list, rollback, reset")

    if action == "reset":
        st.snapshots.clear()
        st.events.clear()
        st.page_gen = 1
        return {"plugin_id": PLUGIN_ID, "action": "reset", "snapshot_count": 0}

    if action == "list":
        return {
            "plugin_id": PLUGIN_ID,
            "action": "list",
            "page_generation": st.page_gen,
            "snapshot_count": len(st.snapshots),
            "snapshots": list(st.snapshots),
            "recent_events": list(st.events[-12:]),
        }

    if action == "create":
        modules = arguments.get("modules") or []
        if not isinstance(modules, list):
            raise ValueError("Field 'modules' must be a list")
        snap_id = f"snap-{len(st.snapshots) + 1:03d}-{_digest_manifest(modules)[:6]}"
        snap = {
            "snapshot_id": snap_id,
            "created_at": int(time.time()),
            "note": str(arguments.get("note") or "manual snapshot"),
            "page_generation": st.page_gen,
            "manifest_digest": _digest_manifest(modules),
            "modules": [dict(m) for m in modules if isinstance(m, dict)],
        }
        st.snapshots.append(snap)
        return {
            "plugin_id": PLUGIN_ID,
            "action": "create",
            "snapshot": snap,
            "snapshot_count": len(st.snapshots),
        }

    # rollback
    target_id = str(arguments.get("snapshot_id") or "").strip()
    target = None
    if target_id:
        for snap in st.snapshots:
            if snap["snapshot_id"] == target_id:
                target = snap
                break
        if target is None:
            raise ValueError(f"Snapshot '{target_id}' not found")
    elif st.snapshots:
        target = st.snapshots[-1]
    else:
        raise ValueError("No snapshots available to rollback")

    st.page_gen += 1
    ev = {
        "kind": "rollback",
        "snapshot_id": target["snapshot_id"],
        "restored_count": len(target["modules"]),
        "page_generation": st.page_gen,
        "timestamp": int(time.time()),
    }
    st.events.append(ev)
    return {
        "plugin_id": PLUGIN_ID,
        "action": "rollback",
        "restored_snapshot_id": target["snapshot_id"],
        "restored_digest": target["manifest_digest"],
        "restored_modules": target["modules"],
        "page_generation": st.page_gen,
    }


def execute_reload(arguments: dict[str, Any], store: _ReloadStore | None = None) -> dict[str, Any]:
    """Execute a guarded reload transaction with snapshot capture, rehearsal, probe, and rollback."""
    st = _DEFAULT_STORE if store is None else store
    t0 = time.perf_counter()

    modules = arguments.get("modules") or []
    dag = plan_reload_dag({"modules": modules, "target_ids": arguments.get("target_ids")})

    guard_args = dict(arguments.get("guard") or {})
    if arguments.get("initiator") is not None:
        guard_args["initiator"] = arguments["initiator"]
    if arguments.get("allow_agent_reload") is not None:
        guard_args["allow_agent_reload"] = arguments["allow_agent_reload"]
    if arguments.get("origin") is not None:
        guard_args["origin"] = arguments["origin"]
    if arguments.get("trusted_hosts") is not None:
        guard_args["trusted_hosts"] = arguments["trusted_hosts"]
    guard_args["broken_required"] = dag["broken_required"]
    guard = check_session_guard(guard_args)

    if not dag["rehearsal_ok"] or not guard["allowed"]:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        ev = {
            "kind": "blocked",
            "reason": "dag_failed" if not dag["rehearsal_ok"] else guard["blockers"][0]["code"],
            "latency_ms": elapsed_ms,
            "page_generation": st.page_gen,
            "timestamp": int(time.time()),
        }
        st.events.append(ev)
        return {
            "plugin_id": PLUGIN_ID,
            "status": "blocked",
            "rolled_back": False,
            "latency_ms": elapsed_ms,
            "dag": dag,
            "guard": guard,
            "page_generation": st.page_gen,
        }

    snap = manage_snapshots({"action": "create", "modules": modules, "note": "pre-reload auto snapshot"}, store=st)["snapshot"]
    probe_args = arguments.get("health_probe") or {}
    health = probe_health(probe_args)

    if arguments.get("simulate_probe_failure", False) or health["status"] == "critical":
        rb = manage_snapshots({"action": "rollback", "snapshot_id": snap["snapshot_id"]}, store=st)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        st.events.append(
            {
                "kind": "auto_rollback",
                "snapshot_id": snap["snapshot_id"],
                "latency_ms": elapsed_ms,
                "page_generation": rb["page_generation"],
                "timestamp": int(time.time()),
            }
        )
        return {
            "plugin_id": PLUGIN_ID,
            "status": "rolled_back",
            "rolled_back": True,
            "snapshot_id": snap["snapshot_id"],
            "latency_ms": elapsed_ms,
            "dag": dag,
            "guard": guard,
            "health": health,
            "page_generation": rb["page_generation"],
        }

    if guard["effective_actions"]["rebuild_interface"]:
        st.page_gen += 1

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    st.events.append(
        {
            "kind": "reloaded",
            "swapped_count": len(dag["reload_order"]),
            "snapshot_id": snap["snapshot_id"],
            "latency_ms": elapsed_ms,
            "page_generation": st.page_gen,
            "timestamp": int(time.time()),
        }
    )
    return {
        "plugin_id": PLUGIN_ID,
        "status": "reloaded",
        "rolled_back": False,
        "snapshot_id": snap["snapshot_id"],
        "reloaded_modules": dag["reload_order"],
        "latency_ms": elapsed_ms,
        "dag": dag,
        "guard": guard,
        "health": health,
        "page_generation": st.page_gen,
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "reload_plan_dag",
        "description": "Compute topological plugin reload order, detect dependency cycles, missing dependencies, broken required modules, and left-out entries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "modules": {"type": "array", "items": {"type": "object"}},
                "target_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["modules"],
        },
    },
    {
        "name": "reload_check_guard",
        "description": "Evaluate the active-session preservation fence for running turns, subagents, terminals, unsaved edits, modals, draft attachments, and initiator rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "initiator": {"type": "string", "enum": ["human", "agent"]},
                "swap_plugin_code": {"type": "boolean"},
                "rebuild_interface": {"type": "boolean"},
                "allow_agent_reload": {"type": "boolean"},
                "running_turns": {"type": "integer", "minimum": 0},
                "running_subagents": {"type": "integer", "minimum": 0},
                "running_terminals": {"type": "integer", "minimum": 0},
                "queued_messages": {"type": "integer", "minimum": 0},
                "draft_chars": {"type": "integer", "minimum": 0},
                "draft_attachments": {"type": "integer", "minimum": 0},
                "unsaved_changes": {"type": "boolean"},
                "open_modal": {"type": "boolean"},
                "flags_readable": {"type": "boolean"},
                "origin": {"type": "string"},
                "trusted_hosts": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "reload_execute",
        "description": "Execute a guarded hot-reload transaction with DAG rehearsal, session fence, pre-reload snapshot, health probe, and automatic rollback on failure.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "modules": {"type": "array", "items": {"type": "object"}},
                "target_ids": {"type": "array", "items": {"type": "string"}},
                "guard": {"type": "object"},
                "health_probe": {"type": "object"},
                "simulate_probe_failure": {"type": "boolean"},
            },
            "required": ["modules"],
        },
    },
    {
        "name": "reload_snapshot_rollback",
        "description": "Create, list, reset, or rollback immutable plugin module snapshots.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "list", "rollback", "reset"]},
                "snapshot_id": {"type": "string"},
                "note": {"type": "string"},
                "modules": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
    {
        "name": "reload_health_probe",
        "description": "Score runtime health from event-loop lag, memory growth ratio, frame p95 latency, and error count.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_loop_lag_ms": {"type": "number", "minimum": 0},
                "memory_mb": {"type": "number", "minimum": 0},
                "baseline_memory_mb": {"type": "number", "minimum": 1},
                "frame_p95_ms": {"type": "number", "minimum": 0},
                "error_count": {"type": "integer", "minimum": 0},
                "uptime_hours": {"type": "number", "minimum": 0},
            },
        },
    },
    {
        "name": "reload_validate_origin",
        "description": "Validate a reload request origin host against loopback, .local, and trusted-host patterns.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "origin": {"type": "string"},
                "trusted_hosts": {"type": "array", "items": {"type": "string"}},
                "same_origin": {"type": "boolean"},
                "has_reload_header": {"type": "boolean"},
            },
            "required": ["origin"],
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be a JSON object")

    if name == "reload_plan_dag":
        return plan_reload_dag(args)
    if name == "reload_check_guard":
        return check_session_guard(args)
    if name == "reload_execute":
        return execute_reload(args)
    if name == "reload_snapshot_rollback":
        return manage_snapshots(args)
    if name == "reload_health_probe":
        return probe_health(args)
    if name == "reload_validate_origin":
        return validate_origin(args)
    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(
        prog=PLUGIN_ID,
        description="SuperAI Hot Reload CLI — plan reload DAGs, check session guards, probe health, and manage snapshots.",
    )
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Invoke a tool by name.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string passed to --tool.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0

    if not ns.tool:
        parser.print_help(sys.stderr)
        return 2

    try:
        parsed_args = json.loads(ns.args) if ns.args else {}
        result = handle_tool(ns.tool, parsed_args)
    except (json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
