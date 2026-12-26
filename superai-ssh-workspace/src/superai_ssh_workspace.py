"""SuperAI SSH Workspace — pure stdlib multi-host remote workspace, editor, search, and diff engine.

Zero-dependency remote development simulation & planning engine:
- Multi-host profile registry using abstract key-profile-ref & ssh-host-alias identifiers
- Strict traversal-safe POSIX workspace path validator preventing escapes outside project root
- Per-host isolated file tree, editor buffers, baseline snapshots, and unified diff viewer
- Recursive filename & content search with ignore filters and line-number snippets
- Workspace-bound terminal session queue, port-forward descriptor planner, and agent RPC envelopes
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import difflib
import hashlib
import json
import posixpath
import re
import sys
import time
from typing import Any

PLUGIN_ID = "superai-ssh-workspace"
PLUGIN_VERSION = "1.0.0"

_ALIAS_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,48}$")
_HOST_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9.-]{1,120}$")
_RAW_IPV4_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_DEFAULT_IGNORES = frozenset({".git", "node_modules", "__pycache__", "dist", "build"})


@dataclass
class _WorkspaceState:
    hosts: dict[str, dict[str, Any]] = field(default_factory=dict)
    files: dict[str, dict[str, str]] = field(default_factory=dict)
    baselines: dict[str, dict[str, str]] = field(default_factory=dict)
    terminals: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    forwards: list[dict[str, Any]] = field(default_factory=list)
    seeded: bool = False


_DEFAULT_STATE = _WorkspaceState()


def _seed_defaults(state: _WorkspaceState) -> None:
    if state.seeded:
        return
    state.seeded = True
    state.hosts = {
        "dev-linux": {
            "alias": "dev-linux",
            "hostname": "dev.example.com",
            "port": 22,
            "username": "engineer",
            "key_profile_ref": "key-profile-primary",
            "jump_host_alias": None,
            "workspace_root": "/srv/projects/api-service",
            "status": "connected",
        },
        "staging-node": {
            "alias": "staging-node",
            "hostname": "staging.example.com",
            "port": 2222,
            "username": "deploy",
            "key_profile_ref": "key-profile-staging",
            "jump_host_alias": "bastion-alias",
            "workspace_root": "/srv/projects/web-console",
            "status": "standby",
        },
    }
    dev_files = {
        "README.md": "# API Service\n\nRemote build and test workspace.\n",
        "src/main.py": "def start_server(port: int = 8080) -> str:\n    return f'listening:{port}'\n",
        "src/router.py": "def route(path: str) -> str:\n    if path == '/health':\n        return 'ok'\n    return 'not_found'\n",
        "tests/test_router.py": "from src.router import route\n\ndef test_health():\n    assert route('/health') == 'ok'\n",
    }
    staging_files = {
        "README.md": "# Web Console\n\nStaging environment workspace.\n",
        "config/app.json": '{\n  "env": "staging",\n  "log_level": "info"\n}\n',
    }
    state.files = {"dev-linux": dict(dev_files), "staging-node": dict(staging_files)}
    state.baselines = {"dev-linux": dict(dev_files), "staging-node": dict(staging_files)}
    state.terminals = {
        "dev-linux": [
            {
                "job_id": "term_0001",
                "command": "python -m pytest -q",
                "cwd": "/srv/projects/api-service",
                "status": "completed",
                "exit_code": 0,
                "created_at": int(time.time()) - 120,
            }
        ],
        "staging-node": [],
    }


def _require_host(state: _WorkspaceState, raw_alias: Any) -> dict[str, Any]:
    _seed_defaults(state)
    alias = str(raw_alias or "dev-linux").strip()
    host = state.hosts.get(alias)
    if host is None:
        raise ValueError(f"Unknown ssh-host-alias '{alias}'. Available: {', '.join(sorted(state.hosts))}")
    return host


def _safe_rel_path(raw_path: Any) -> str:
    """Validate and normalize a relative POSIX workspace path, blocking traversal attacks."""
    text = str(raw_path or "").strip()
    if not text:
        raise ValueError("Path must be non-empty")
    if "\x00" in text:
        raise ValueError("Path must not contain null bytes")
    if "\\" in text or (len(text) >= 2 and text[1] == ":"):
        raise ValueError(f"Disallowed Windows/backslash path: '{text}'")
    if text.startswith("/"):
        raise ValueError(f"Expected workspace-relative path, got absolute path: '{text}'")
    norm = posixpath.normpath(text)
    if norm in ("", ".") or norm == ".." or norm.startswith("../"):
        raise ValueError(f"Path traversal blocked: '{text}'")
    return norm


def manage_hosts(arguments: dict[str, Any], state: _WorkspaceState | None = None) -> dict[str, Any]:
    """List, register, update status, or remove abstract SSH host profiles."""
    st = _DEFAULT_STATE if state is None else state
    _seed_defaults(st)
    action = str(arguments.get("action") or "list").lower()

    if action == "reset":
        st.seeded = False
        st.hosts.clear()
        st.files.clear()
        st.baselines.clear()
        st.terminals.clear()
        st.forwards.clear()
        _seed_defaults(st)
        return {"plugin_id": PLUGIN_ID, "action": "reset", "host_count": len(st.hosts)}

    if action == "list":
        return {
            "plugin_id": PLUGIN_ID,
            "action": "list",
            "host_count": len(st.hosts),
            "hosts": list(st.hosts.values()),
        }

    if action == "add":
        alias = str(arguments.get("alias") or "").strip()
        hostname = str(arguments.get("hostname") or "").strip().lower()
        username = str(arguments.get("username") or "developer").strip()
        workspace_root = str(arguments.get("workspace_root") or "/srv/projects/app").strip()
        key_ref = str(arguments.get("key_profile_ref") or "key-profile-default").strip()
        jump_alias = str(arguments.get("jump_host_alias") or "").strip() or None
        port = arguments.get("port", 22)

        if not _ALIAS_RE.match(alias):
            raise ValueError(f"Invalid ssh-host-alias '{alias}'")
        if not _HOST_RE.match(hostname) or _RAW_IPV4_RE.match(hostname):
            raise ValueError(f"Hostname must be a valid DNS alias (RFC 2606 recommended), not '{hostname}'")
        if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
            raise ValueError("Port must be an integer between 1 and 65535")
        if not workspace_root.startswith("/") or ".." in workspace_root.split("/"):
            raise ValueError("workspace_root must be a clean absolute POSIX path without '..'")

        profile = {
            "alias": alias,
            "hostname": hostname,
            "port": port,
            "username": username,
            "key_profile_ref": key_ref,
            "jump_host_alias": jump_alias,
            "workspace_root": posixpath.normpath(workspace_root),
            "status": "standby",
        }
        st.hosts[alias] = profile
        st.files.setdefault(alias, {"README.md": f"# {alias}\n\nBound workspace at {profile['workspace_root']}.\n"})
        st.baselines.setdefault(alias, dict(st.files[alias]))
        st.terminals.setdefault(alias, [])
        return {"plugin_id": PLUGIN_ID, "action": "add", "host": profile}

    if action == "connect":
        host = _require_host(st, arguments.get("alias"))
        host["status"] = "connected"
        return {"plugin_id": PLUGIN_ID, "action": "connect", "host": dict(host)}

    if action == "disconnect":
        host = _require_host(st, arguments.get("alias"))
        host["status"] = "standby"
        return {"plugin_id": PLUGIN_ID, "action": "disconnect", "host": dict(host)}

    if action == "remove":
        alias = str(arguments.get("alias") or "").strip()
        if alias not in st.hosts:
            raise ValueError(f"Unknown ssh-host-alias '{alias}'")
        del st.hosts[alias]
        st.files.pop(alias, None)
        st.baselines.pop(alias, None)
        st.terminals.pop(alias, None)
        return {"plugin_id": PLUGIN_ID, "action": "remove", "removed_alias": alias, "host_count": len(st.hosts)}

    raise ValueError(f"Unsupported host action '{action}'. Use list, add, connect, disconnect, remove, or reset.")


def workspace_fs(arguments: dict[str, Any], state: _WorkspaceState | None = None) -> dict[str, Any]:
    """Perform traversal-safe list, read, write, stat, or delete on a host's bound workspace."""
    st = _DEFAULT_STATE if state is None else state
    host = _require_host(st, arguments.get("host_alias"))
    alias = host["alias"]
    files = st.files.setdefault(alias, {})
    action = str(arguments.get("action") or "list").lower()

    if action == "list":
        entries = []
        for path_key in sorted(files):
            content = files[path_key]
            dirty = st.baselines.get(alias, {}).get(path_key) != content
            entries.append(
                {
                    "path": path_key,
                    "bytes": len(content.encode("utf-8")),
                    "lines": len(content.splitlines()),
                    "dirty": dirty,
                    "sha256_prefix": hashlib.sha256(content.encode("utf-8")).hexdigest()[:12],
                }
            )
        return {
            "plugin_id": PLUGIN_ID,
            "host_alias": alias,
            "workspace_root": host["workspace_root"],
            "file_count": len(entries),
            "files": entries,
        }

    rel_path = _safe_rel_path(arguments.get("path"))

    if action == "stat":
        if rel_path not in files:
            raise ValueError(f"File not found in '{alias}': {rel_path}")
        content = files[rel_path]
        return {
            "plugin_id": PLUGIN_ID,
            "host_alias": alias,
            "path": rel_path,
            "bytes": len(content.encode("utf-8")),
            "lines": len(content.splitlines()),
            "dirty": st.baselines.get(alias, {}).get(rel_path) != content,
            "sha256_prefix": hashlib.sha256(content.encode("utf-8")).hexdigest()[:12],
        }

    if action == "read":
        if rel_path not in files:
            raise ValueError(f"File not found in '{alias}': {rel_path}")
        return {
            "plugin_id": PLUGIN_ID,
            "host_alias": alias,
            "path": rel_path,
            "content": files[rel_path],
            "dirty": st.baselines.get(alias, {}).get(rel_path) != files[rel_path],
        }

    if action == "write":
        content = arguments.get("content")
        if not isinstance(content, str):
            raise ValueError("Field 'content' must be a string")
        files[rel_path] = content
        return {
            "plugin_id": PLUGIN_ID,
            "host_alias": alias,
            "path": rel_path,
            "bytes": len(content.encode("utf-8")),
            "lines": len(content.splitlines()),
            "saved": True,
        }

    if action == "delete":
        if rel_path not in files:
            raise ValueError(f"File not found in '{alias}': {rel_path}")
        del files[rel_path]
        return {"plugin_id": PLUGIN_ID, "host_alias": alias, "deleted": rel_path}

    raise ValueError(f"Unsupported fs action '{action}'. Use list, stat, read, write, or delete.")


def search_workspace(arguments: dict[str, Any], state: _WorkspaceState | None = None) -> dict[str, Any]:
    """Recursively search filenames and file contents inside a host's bound workspace."""
    st = _DEFAULT_STATE if state is None else state
    host = _require_host(st, arguments.get("host_alias"))
    alias = host["alias"]
    query = str(arguments.get("query") or "").strip()
    if not query:
        raise ValueError("Field 'query' must be non-empty")
    case_sensitive = bool(arguments.get("case_sensitive", False))
    max_matches = max(1, min(200, int(arguments.get("max_matches", 50))))
    ignore_dirs = set(_DEFAULT_IGNORES) | {str(d).strip() for d in (arguments.get("ignore_dirs") or []) if str(d).strip()}

    needle = query if case_sensitive else query.lower()
    matches: list[dict[str, Any]] = []
    scanned_files = 0

    for path_key in sorted(st.files.get(alias, {})):
        parts = path_key.split("/")[:-1]
        if any(seg in ignore_dirs for seg in parts):
            continue
        scanned_files += 1
        cmp_path = path_key if case_sensitive else path_key.lower()
        if needle in cmp_path:
            matches.append({"path": path_key, "kind": "filename", "line": 0, "snippet": path_key})
            if len(matches) >= max_matches:
                break

        for line_no, line in enumerate(st.files[alias][path_key].splitlines(), start=1):
            cmp_line = line if case_sensitive else line.lower()
            if needle in cmp_line:
                matches.append(
                    {
                        "path": path_key,
                        "kind": "content",
                        "line": line_no,
                        "snippet": line.strip()[:160],
                    }
                )
                if len(matches) >= max_matches:
                    break
        if len(matches) >= max_matches:
            break

    return {
        "plugin_id": PLUGIN_ID,
        "host_alias": alias,
        "query": query,
        "case_sensitive": case_sensitive,
        "scanned_files": scanned_files,
        "match_count": len(matches),
        "matches": matches,
    }


def diff_workspace(arguments: dict[str, Any], state: _WorkspaceState | None = None) -> dict[str, Any]:
    """Compute unified Git-style diffs between baseline and current workspace buffers."""
    st = _DEFAULT_STATE if state is None else state
    host = _require_host(st, arguments.get("host_alias"))
    alias = host["alias"]
    base_map = st.baselines.get(alias, {})
    cur_map = st.files.get(alias, {})

    target_paths: list[str]
    if arguments.get("path"):
        target_paths = [_safe_rel_path(arguments["path"])]
    else:
        target_paths = sorted(set(base_map.keys()) | set(cur_map.keys()))

    file_diffs: list[dict[str, Any]] = []
    total_added = 0
    total_removed = 0

    for rel_path in target_paths:
        old_text = base_map.get(rel_path, "")
        new_text = cur_map.get(rel_path, "")
        if old_text == new_text:
            continue
        diff_lines = list(
            difflib.unified_diff(
                old_text.splitlines(),
                new_text.splitlines(),
                fromfile=f"a/{rel_path}",
                tofile=f"b/{rel_path}",
                lineterm="",
            )
        )
        added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        total_added += added
        total_removed += removed
        status = "added" if rel_path not in base_map else ("deleted" if rel_path not in cur_map else "modified")
        file_diffs.append(
            {
                "path": rel_path,
                "status": status,
                "added": added,
                "removed": removed,
                "patch": "\n".join(diff_lines),
            }
        )

    return {
        "plugin_id": PLUGIN_ID,
        "host_alias": alias,
        "changed_file_count": len(file_diffs),
        "total_added": total_added,
        "total_removed": total_removed,
        "files": file_diffs,
    }


def terminal_queue(arguments: dict[str, Any], state: _WorkspaceState | None = None) -> dict[str, Any]:
    """Queue workspace-bound terminal commands and manage abstract port-forward descriptors."""
    st = _DEFAULT_STATE if state is None else state
    host = _require_host(st, arguments.get("host_alias"))
    alias = host["alias"]
    jobs = st.terminals.setdefault(alias, [])
    action = str(arguments.get("action") or "list").lower()

    if action == "list":
        return {
            "plugin_id": PLUGIN_ID,
            "host_alias": alias,
            "job_count": len(jobs),
            "jobs": list(jobs),
            "forwards": [f for f in st.forwards if f["host_alias"] == alias],
        }

    if action == "enqueue":
        command = str(arguments.get("command") or "").strip()
        if not command:
            raise ValueError("Field 'command' must be non-empty")
        job = {
            "job_id": f"term_{len(jobs) + 1:04d}",
            "command": command,
            "cwd": host["workspace_root"],
            "status": "queued",
            "exit_code": None,
            "created_at": int(time.time()),
        }
        jobs.append(job)
        return {"plugin_id": PLUGIN_ID, "host_alias": alias, "job": job}

    if action == "forward":
        direction = str(arguments.get("direction") or "local").lower()
        if direction not in ("local", "reverse"):
            raise ValueError("Field 'direction' must be 'local' or 'reverse'")
        local_port = arguments.get("local_port", 3000)
        remote_port = arguments.get("remote_port", 3000)
        for p_name, p_val in (("local_port", local_port), ("remote_port", remote_port)):
            if isinstance(p_val, bool) or not isinstance(p_val, int) or not (1 <= p_val <= 65535):
                raise ValueError(f"Field '{p_name}' must be an integer between 1 and 65535")
        auto_reconnect = bool(arguments.get("auto_reconnect", False))
        warning = (
            "Reverse forward opens a listener on the remote host; confirm explicitly before enabling auto-reconnect."
            if direction == "reverse" and auto_reconnect
            else None
        )
        fwd = {
            "forward_id": f"fwd_{len(st.forwards) + 1:03d}",
            "host_alias": alias,
            "direction": direction,
            "local_port": local_port,
            "remote_port": remote_port,
            "auto_reconnect": auto_reconnect,
            "state": "planned",
            "warning": warning,
        }
        st.forwards.append(fwd)
        return {"plugin_id": PLUGIN_ID, "host_alias": alias, "forward": fwd}

    raise ValueError(f"Unsupported terminal action '{action}'. Use list, enqueue, or forward.")


def agent_exec_envelope(arguments: dict[str, Any], state: _WorkspaceState | None = None) -> dict[str, Any]:
    """Build a strictly workspace-bound RPC envelope for remote agent tool execution."""
    st = _DEFAULT_STATE if state is None else state
    host = _require_host(st, arguments.get("host_alias"))
    operation = str(arguments.get("operation") or "read").strip().lower()
    if operation not in ("list", "read", "write", "search", "diff", "exec"):
        raise ValueError("Field 'operation' must be one of: list, read, write, search, diff, exec")

    rel_path = _safe_rel_path(arguments["path"]) if arguments.get("path") else None
    risk_tier = "low" if operation in ("list", "read", "search", "diff") else ("medium" if operation == "write" else "high")
    requires_confirm = risk_tier == "high"
    approved = bool(arguments.get("approved", risk_tier != "high"))

    return {
        "plugin_id": PLUGIN_ID,
        "envelope": {
            "session_scope": f"{host['alias']}:{host['workspace_root']}",
            "ssh_host_alias": host["alias"],
            "hostname": host["hostname"],
            "key_profile_ref": host["key_profile_ref"],
            "workspace_root": host["workspace_root"],
            "operation": operation,
            "target_path": rel_path,
            "risk_tier": risk_tier,
            "requires_confirm": requires_confirm,
            "approved": approved,
            "payload_digest": hashlib.sha256(
                json.dumps(arguments, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()[:16],
        },
        "allowed": (not requires_confirm) or approved,
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "ssh_manage_hosts",
        "description": "List, add, connect, disconnect, remove, or reset multi-host SSH workspace profiles using abstract key-profile-ref aliases.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "add", "connect", "disconnect", "remove", "reset"]},
                "alias": {"type": "string"},
                "hostname": {"type": "string"},
                "port": {"type": "integer", "minimum": 1, "maximum": 65535},
                "username": {"type": "string"},
                "key_profile_ref": {"type": "string"},
                "jump_host_alias": {"type": "string"},
                "workspace_root": {"type": "string"},
            },
        },
    },
    {
        "name": "ssh_workspace_fs",
        "description": "Traversal-safe list, stat, read, write, or delete operations inside a host's bound workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host_alias": {"type": "string"},
                "action": {"type": "string", "enum": ["list", "stat", "read", "write", "delete"]},
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
        },
    },
    {
        "name": "ssh_search_workspace",
        "description": "Recursively search filenames and file contents inside a host's bound workspace with ignore directory filters.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host_alias": {"type": "string"},
                "query": {"type": "string"},
                "case_sensitive": {"type": "boolean"},
                "max_matches": {"type": "integer", "minimum": 1, "maximum": 200},
                "ignore_dirs": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["query"],
        },
    },
    {
        "name": "ssh_diff_workspace",
        "description": "Generate unified diffs between baseline and edited buffers on a remote host workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host_alias": {"type": "string"},
                "path": {"type": "string"},
            },
        },
    },
    {
        "name": "ssh_terminal_queue",
        "description": "Queue workspace-bound terminal commands or plan local/reverse port-forward descriptors.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host_alias": {"type": "string"},
                "action": {"type": "string", "enum": ["list", "enqueue", "forward"]},
                "command": {"type": "string"},
                "direction": {"type": "string", "enum": ["local", "reverse"]},
                "local_port": {"type": "integer", "minimum": 1, "maximum": 65535},
                "remote_port": {"type": "integer", "minimum": 1, "maximum": 65535},
                "auto_reconnect": {"type": "boolean"},
            },
        },
    },
    {
        "name": "ssh_agent_envelope",
        "description": "Build a strictly workspace-bound RPC envelope with risk-tier gating for remote agent operations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host_alias": {"type": "string"},
                "operation": {"type": "string", "enum": ["list", "read", "write", "search", "diff", "exec"]},
                "path": {"type": "string"},
                "approved": {"type": "boolean"},
            },
            "required": ["operation"],
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be a JSON object")

    if name == "ssh_manage_hosts":
        return manage_hosts(args)
    if name == "ssh_workspace_fs":
        return workspace_fs(args)
    if name == "ssh_search_workspace":
        return search_workspace(args)
    if name == "ssh_diff_workspace":
        return diff_workspace(args)
    if name == "ssh_terminal_queue":
        return terminal_queue(args)
    if name == "ssh_agent_envelope":
        return agent_exec_envelope(args)
    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(
        prog=PLUGIN_ID,
        description="SuperAI SSH Workspace CLI — manage host profiles, remote files, search, diffs, and terminal queues.",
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
