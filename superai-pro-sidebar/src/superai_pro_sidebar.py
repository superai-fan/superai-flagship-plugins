"""Pure Python 3.12 stdlib engine for the SuperAI Pro Sidebar workbench.

Provides:
- Strictly isolated per-conversation sidebar workspace state
- Virtual file tree builder & path traversal protection
- Buffered file editor with dirty tracking, save, and revert
- Structured unified/row line diff generator (Changes tab)
- Task checklist & subagent card tracker (Tasks tab)
- Isolated side-chat message queue with revoke & promote actions
- Extensible plugin tab & file-viewer registry service
- MCP TOOL_SPEC / handle_tool dispatcher and JSON CLI
"""

from __future__ import annotations

import argparse
import copy
import difflib
import json
import posixpath
import re
import sys
from typing import Any

PLUGIN_ID = "superai-pro-sidebar"
PLUGIN_VERSION = "1.0.0"

CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9:_-]{1,48}$")
DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
EXCLUDED_SEGMENTS = frozenset({".git", "node_modules", "__pycache__"})

DEFAULT_TABS: list[dict[str, Any]] = [
    {"id": "files", "title": "Files", "title_zh": "文件", "order": 10, "builtin": True, "enabled": True},
    {"id": "editor", "title": "Editor", "title_zh": "编辑", "order": 20, "builtin": True, "enabled": True},
    {"id": "changes", "title": "Changes", "title_zh": "变更", "order": 30, "builtin": True, "enabled": True},
    {"id": "tasks", "title": "Tasks", "title_zh": "任务", "order": 40, "builtin": True, "enabled": True},
    {"id": "sidechat", "title": "Side Chat", "title_zh": "侧聊", "order": 50, "builtin": True, "enabled": True},
]

DEFAULT_VIEWERS: list[dict[str, Any]] = [
    {"id": "markdown-preview", "title": "Markdown Preview", "extensions": [".md", ".markdown"], "priority": 20, "builtin": True},
    {"id": "html-sandbox", "title": "Sandboxed HTML", "extensions": [".html", ".htm"], "priority": 20, "builtin": True},
    {"id": "jsonl-cards", "title": "JSONL Records", "extensions": [".jsonl"], "priority": 20, "builtin": True},
    {"id": "code-diff", "title": "Diff Viewer", "extensions": [".diff", ".patch"], "priority": 20, "builtin": True},
    {"id": "media-preview", "title": "Media Preview", "extensions": [".png", ".jpg", ".jpeg", ".svg", ".webp", ".mp4", ".mp3"], "priority": 15, "builtin": True},
    {"id": "text-editor", "title": "Text Editor", "extensions": ["*"], "priority": 1, "builtin": True},
]

DEFAULT_WORKSPACE_FILES: dict[str, str] = {
    "README.md": "# Project Workspace\n\nWelcome to the isolated sidebar workbench.\n",
    "src/app.py": 'def greet(name: str) -> str:\n    return f"Hello, {name}!"\n',
    "src/config.json": '{\n  "mode": "safe",\n  "sidebar": "enabled"\n}\n',
    "docs/notes.md": "## Notes\n\n- Review open changes before merging.\n- Keep side-chat questions scoped.\n",
}


def normalize_workspace_path(path: str) -> str:
    """Validate and normalize a virtual workspace path against traversal attacks."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("Workspace path must be a non-empty string")
    raw = path.strip()
    if CONTROL_CHAR_RE.search(raw):
        raise ValueError(f"Control characters rejected in path: {raw!r}")
    if DRIVE_PREFIX_RE.match(raw):
        raise ValueError(f"Absolute drive paths rejected in virtual workspace: {raw!r}")

    normalized = raw.replace("\\", "/")
    if normalized.startswith("/"):
        raise ValueError(f"Absolute paths rejected in virtual workspace: {raw!r}")

    parts = [seg for seg in normalized.split("/") if seg and seg != "."]
    if not parts:
        raise ValueError(f"Invalid workspace path: {raw!r}")
    if ".." in parts:
        raise ValueError(f"Path traversal ('..') rejected: {raw!r}")
    if any(seg in EXCLUDED_SEGMENTS for seg in parts):
        raise ValueError(f"Access to excluded directory rejected: {raw!r}")

    clean = posixpath.normpath("/".join(parts))
    if clean in ("", ".", "..") or clean.startswith("../"):
        raise ValueError(f"Invalid normalized path: {raw!r}")
    return clean


def create_default_registry() -> dict[str, Any]:
    """Create a fresh tab & file-viewer extension registry seeded with built-ins."""
    return {
        "tabs": {tab["id"]: copy.deepcopy(tab) for tab in DEFAULT_TABS},
        "viewers": {viewer["id"]: copy.deepcopy(viewer) for viewer in DEFAULT_VIEWERS},
    }


def register_tab(registry: dict[str, Any], tab: dict[str, Any]) -> dict[str, Any]:
    """Register or update an extensible sidebar tab entry."""
    tab_id = str(tab.get("id", "")).strip().lower()
    if not ID_RE.match(tab_id):
        raise ValueError(f"Invalid tab id '{tab_id}'. Must match {ID_RE.pattern}")
    title = str(tab.get("title", "")).strip()
    if not title:
        raise ValueError("Tab 'title' must be non-empty")

    existing = registry["tabs"].get(tab_id)
    if existing and existing.get("builtin"):
        raise ValueError(f"Cannot overwrite built-in tab '{tab_id}'")

    order = tab.get("order", 100)
    if isinstance(order, bool) or not isinstance(order, int):
        raise ValueError("Tab 'order' must be an integer")

    entry = {
        "id": tab_id,
        "title": title,
        "title_zh": str(tab.get("title_zh", title)).strip() or title,
        "order": order,
        "builtin": False,
        "enabled": bool(tab.get("enabled", True)),
        "source_plugin": str(tab.get("source_plugin", "external")).strip() or "external",
    }
    registry["tabs"][tab_id] = entry
    return copy.deepcopy(entry)


def register_viewer(registry: dict[str, Any], viewer: dict[str, Any]) -> dict[str, Any]:
    """Register a custom file-viewer plugin for specific extensions."""
    viewer_id = str(viewer.get("id", "")).strip().lower()
    if not ID_RE.match(viewer_id):
        raise ValueError(f"Invalid viewer id '{viewer_id}'.")
    title = str(viewer.get("title", "")).strip()
    if not title:
        raise ValueError("Viewer 'title' must be non-empty")
    exts = viewer.get("extensions")
    if not isinstance(exts, list) or not exts:
        raise ValueError("Viewer 'extensions' must be a non-empty list")

    norm_exts: list[str] = []
    for ext in exts:
        s = str(ext).strip().lower()
        if s != "*" and not s.startswith("."):
            s = "." + s
        norm_exts.append(s)

    existing = registry["viewers"].get(viewer_id)
    if existing and existing.get("builtin"):
        raise ValueError(f"Cannot overwrite built-in viewer '{viewer_id}'")

    priority = viewer.get("priority", 50)
    if isinstance(priority, bool) or not isinstance(priority, int):
        raise ValueError("Viewer 'priority' must be an integer")

    entry = {
        "id": viewer_id,
        "title": title,
        "extensions": sorted(set(norm_exts)),
        "priority": priority,
        "builtin": False,
        "source_plugin": str(viewer.get("source_plugin", "external")).strip() or "external",
    }
    registry["viewers"][viewer_id] = entry
    return copy.deepcopy(entry)


def resolve_viewer(registry: dict[str, Any], path: str) -> dict[str, Any]:
    """Select the highest-priority viewer matching a workspace file extension."""
    clean = normalize_workspace_path(path)
    ext = posixpath.splitext(clean)[1].lower()
    matches: list[dict[str, Any]] = []
    for viewer in registry["viewers"].values():
        exts = viewer.get("extensions", [])
        if ext in exts or "*" in exts:
            score = viewer.get("priority", 0) + (100 if ext in exts else 0)
            matches.append({"viewer": viewer, "score": score})
    if not matches:
        return {"id": "text-editor", "title": "Text Editor", "extensions": ["*"], "priority": 1, "builtin": True}
    matches.sort(key=lambda item: (-item["score"], item["viewer"]["id"]))
    return copy.deepcopy(matches[0]["viewer"])


def build_file_tree(buffers: dict[str, dict[str, Any]], registry: dict[str, Any] | None = None) -> dict[str, Any]:
    """Convert flat virtual file buffers into a sorted folders-first nested tree."""
    reg = registry or create_default_registry()
    root: dict[str, Any] = {"name": "", "path": "", "type": "dir", "children": {}}

    for raw_path in sorted(buffers.keys()):
        meta = buffers[raw_path]
        parts = raw_path.split("/")
        cursor = root
        for idx, segment in enumerate(parts):
            is_last = idx == len(parts) - 1
            cur_path = "/".join(parts[: idx + 1])
            if is_last:
                status = "A" if meta.get("is_new") else ("M" if meta.get("dirty") else "clean")
                content = str(meta.get("content", ""))
                cursor["children"][segment] = {
                    "name": segment,
                    "path": cur_path,
                    "type": "file",
                    "size_bytes": len(content.encode("utf-8")),
                    "git_status": status,
                    "dirty": bool(meta.get("dirty", False)),
                    "viewer": resolve_viewer(reg, cur_path)["id"],
                }
            else:
                if segment not in cursor["children"]:
                    cursor["children"][segment] = {
                        "name": segment,
                        "path": cur_path,
                        "type": "dir",
                        "children": {},
                    }
                cursor = cursor["children"][segment]

    def finalize(node: dict[str, Any]) -> dict[str, Any]:
        if node["type"] == "file":
            return node
        entries = [finalize(child) for child in node["children"].values()]
        entries.sort(key=lambda e: (0 if e["type"] == "dir" else 1, e["name"].lower()))
        has_dirty = any(
            e.get("dirty") or (e["type"] == "dir" and e.get("has_dirty"))
            for e in entries
        )
        return {
            "name": node["name"],
            "path": node["path"],
            "type": "dir",
            "has_dirty": has_dirty,
            "children": entries,
        }

    return finalize(root)


def search_files(
    buffers: dict[str, dict[str, Any]],
    query: str,
    case_sensitive: bool = False,
    max_results: int = 50,
) -> list[dict[str, Any]]:
    """Search virtual workspace filenames and text contents."""
    q = (query or "").strip()
    if not q:
        return []
    needle = q if case_sensitive else q.lower()
    results: list[dict[str, Any]] = []

    for path in sorted(buffers.keys()):
        target_name = path if case_sensitive else path.lower()
        if needle in target_name:
            results.append({"path": path, "line": 0, "kind": "filename", "snippet": path})
            if len(results) >= max_results:
                return results
        content = str(buffers[path].get("content", ""))
        for lineno, line in enumerate(content.splitlines(), start=1):
            hay = line if case_sensitive else line.lower()
            if needle in hay:
                results.append({"path": path, "line": lineno, "kind": "content", "snippet": line.strip()[:120]})
                if len(results) >= max_results:
                    return results
    return results


def compute_file_diff(
    path: str,
    base_content: str,
    current_content: str,
    context_lines: int = 3,
) -> dict[str, Any]:
    """Generate unified diff text and structured row objects for a single file."""
    clean_path = normalize_workspace_path(path)
    base_lines = base_content.splitlines()
    cur_lines = current_content.splitlines()

    unified = list(
        difflib.unified_diff(
            base_lines,
            cur_lines,
            fromfile=f"a/{clean_path}",
            tofile=f"b/{clean_path}",
            n=context_lines,
            lineterm="",
        )
    )

    added = 0
    removed = 0
    rows: list[dict[str, Any]] = []
    old_no = 0
    new_no = 0
    hunk_re = re.compile(r"^@@\s+-(\d+)(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@")

    for line in unified:
        if line.startswith(("--- ", "+++ ")):
            continue
        if line.startswith("@@"):
            m = hunk_re.match(line)
            if m:
                old_no = int(m.group(1))
                new_no = int(m.group(2))
            rows.append({"kind": "hunk", "old_line": None, "new_line": None, "text": line})
        elif line.startswith("+"):
            added += 1
            rows.append({"kind": "insert", "old_line": None, "new_line": new_no, "text": line[1:]})
            new_no += 1
        elif line.startswith("-"):
            removed += 1
            rows.append({"kind": "delete", "old_line": old_no, "new_line": None, "text": line[1:]})
            old_no += 1
        elif line.startswith(" "):
            rows.append({"kind": "equal", "old_line": old_no, "new_line": new_no, "text": line[1:]})
            old_no += 1
            new_no += 1

    return {
        "path": clean_path,
        "changed": base_content != current_content,
        "added": added,
        "removed": removed,
        "unified": "\n".join(unified),
        "rows": rows,
    }


def _make_conversation_state(conversation_id: str, seed_files: dict[str, str] | None = None) -> dict[str, Any]:
    files = seed_files if seed_files is not None else DEFAULT_WORKSPACE_FILES
    buffers = {
        normalize_workspace_path(p): {
            "content": c,
            "base_content": c,
            "cursor_line": 1,
            "dirty": False,
            "is_new": False,
            "version": 1,
            "staged": False,
        }
        for p, c in files.items()
    }
    return {
        "conversation_id": conversation_id,
        "sidebar_open": True,
        "active_tab": "files",
        "expanded_dirs": ["src", "docs"],
        "open_files": [],
        "active_file": None,
        "buffers": buffers,
        "tasks": [],
        "side_chat": [],
        "bottom_panel": {"open": False, "height_pct": 28, "tabs": ["console"]},
        "next_seq": 1,
    }


class SidebarManager:
    """In-memory per-conversation isolated enhanced sidebar controller."""

    def __init__(self, registry: dict[str, Any] | None = None) -> None:
        self.registry: dict[str, Any] = registry or create_default_registry()
        self._conversations: dict[str, dict[str, Any]] = {}

    def _ensure(self, conversation_id: str) -> dict[str, Any]:
        cid = str(conversation_id or "").strip()
        if not ID_RE.match(cid.lower()):
            raise ValueError(f"Invalid conversation_id '{cid}'.")
        if cid not in self._conversations:
            self._conversations[cid] = _make_conversation_state(cid)
        return self._conversations[cid]

    def list_conversations(self) -> list[str]:
        return sorted(self._conversations.keys())

    def get_snapshot(self, conversation_id: str) -> dict[str, Any]:
        state = self._ensure(conversation_id)
        tabs = sorted(self.registry["tabs"].values(), key=lambda t: (t["order"], t["id"]))
        return {
            "conversation_id": state["conversation_id"],
            "sidebar_open": state["sidebar_open"],
            "active_tab": state["active_tab"],
            "expanded_dirs": list(state["expanded_dirs"]),
            "open_files": list(state["open_files"]),
            "active_file": state["active_file"],
            "dirty_count": sum(1 for b in state["buffers"].values() if b["dirty"]),
            "file_tree": build_file_tree(state["buffers"], self.registry),
            "tasks": copy.deepcopy(state["tasks"]),
            "side_chat": copy.deepcopy(state["side_chat"]),
            "bottom_panel": copy.deepcopy(state["bottom_panel"]),
            "tabs": copy.deepcopy(tabs),
        }

    def set_active_tab(self, conversation_id: str, tab_id: str) -> dict[str, Any]:
        state = self._ensure(conversation_id)
        if tab_id not in self.registry["tabs"]:
            raise ValueError(f"Tab '{tab_id}' is not registered.")
        state["active_tab"] = tab_id
        return self.get_snapshot(conversation_id)

    def open_file(self, conversation_id: str, path: str, line: int = 1) -> dict[str, Any]:
        state = self._ensure(conversation_id)
        clean = normalize_workspace_path(path)
        if clean not in state["buffers"]:
            raise FileNotFoundError(f"File not found in conversation workspace: {clean}")
        if clean not in state["open_files"]:
            state["open_files"].append(clean)
        state["active_file"] = clean
        state["active_tab"] = "editor"
        state["buffers"][clean]["cursor_line"] = max(1, int(line))
        return {
            "conversation_id": conversation_id,
            "path": clean,
            "viewer": resolve_viewer(self.registry, clean),
            "buffer": copy.deepcopy(state["buffers"][clean]),
        }

    def edit_file(self, conversation_id: str, path: str, content: str) -> dict[str, Any]:
        state = self._ensure(conversation_id)
        clean = normalize_workspace_path(path)
        if clean not in state["buffers"]:
            state["buffers"][clean] = {
                "content": "",
                "base_content": "",
                "cursor_line": 1,
                "dirty": True,
                "is_new": True,
                "version": 0,
                "staged": False,
            }
        buf = state["buffers"][clean]
        buf["content"] = str(content)
        buf["dirty"] = buf["content"] != buf["base_content"] or buf["is_new"]
        buf["version"] += 1
        if clean not in state["open_files"]:
            state["open_files"].append(clean)
        state["active_file"] = clean
        return {"conversation_id": conversation_id, "path": clean, "buffer": copy.deepcopy(buf)}

    def save_file(self, conversation_id: str, path: str) -> dict[str, Any]:
        state = self._ensure(conversation_id)
        clean = normalize_workspace_path(path)
        if clean not in state["buffers"]:
            raise FileNotFoundError(f"File not found: {clean}")
        buf = state["buffers"][clean]
        buf["base_content"] = buf["content"]
        buf["dirty"] = False
        buf["is_new"] = False
        buf["staged"] = False
        buf["version"] += 1
        return {"conversation_id": conversation_id, "path": clean, "saved": True, "buffer": copy.deepcopy(buf)}

    def revert_file(self, conversation_id: str, path: str) -> dict[str, Any]:
        state = self._ensure(conversation_id)
        clean = normalize_workspace_path(path)
        if clean not in state["buffers"]:
            raise FileNotFoundError(f"File not found: {clean}")
        buf = state["buffers"][clean]
        if buf["is_new"]:
            del state["buffers"][clean]
            state["open_files"] = [f for f in state["open_files"] if f != clean]
            if state["active_file"] == clean:
                state["active_file"] = state["open_files"][-1] if state["open_files"] else None
            return {"conversation_id": conversation_id, "path": clean, "removed": True}
        buf["content"] = buf["base_content"]
        buf["dirty"] = False
        buf["version"] += 1
        return {"conversation_id": conversation_id, "path": clean, "reverted": True, "buffer": copy.deepcopy(buf)}

    def diff_changes(self, conversation_id: str, path: str | None = None) -> dict[str, Any]:
        state = self._ensure(conversation_id)
        if path is not None:
            clean = normalize_workspace_path(path)
            if clean not in state["buffers"]:
                raise FileNotFoundError(f"File not found: {clean}")
            buf = state["buffers"][clean]
            diff = compute_file_diff(clean, buf["base_content"], buf["content"])
            return {"conversation_id": conversation_id, "file_count": 1, "files": [diff]}

        diffs: list[dict[str, Any]] = []
        total_added = 0
        total_removed = 0
        for p in sorted(state["buffers"].keys()):
            buf = state["buffers"][p]
            if buf["dirty"] or buf["is_new"]:
                d = compute_file_diff(p, buf["base_content"], buf["content"])
                diffs.append(d)
                total_added += d["added"]
                total_removed += d["removed"]
        return {
            "conversation_id": conversation_id,
            "file_count": len(diffs),
            "total_added": total_added,
            "total_removed": total_removed,
            "files": diffs,
        }

    def add_task(self, conversation_id: str, title: str, kind: str = "checklist") -> dict[str, Any]:
        state = self._ensure(conversation_id)
        text = str(title or "").strip()
        if not text:
            raise ValueError("Task title must be non-empty")
        task_id = f"task-{state['next_seq']}"
        state["next_seq"] += 1
        item = {"id": task_id, "title": text, "kind": kind, "status": "pending"}
        state["tasks"].append(item)
        return copy.deepcopy(item)

    def update_task(self, conversation_id: str, task_id: str, status: str) -> dict[str, Any]:
        if status not in ("pending", "running", "done", "blocked"):
            raise ValueError(f"Invalid task status '{status}'.")
        state = self._ensure(conversation_id)
        for item in state["tasks"]:
            if item["id"] == task_id:
                item["status"] = status
                return copy.deepcopy(item)
        raise KeyError(f"Task '{task_id}' not found in conversation '{conversation_id}'.")

    def enqueue_side_chat(self, conversation_id: str, message: str, model: str = "session-default") -> dict[str, Any]:
        state = self._ensure(conversation_id)
        text = str(message or "").strip()
        if not text:
            raise ValueError("Side-chat message must be non-empty")
        msg_id = f"msg-{state['next_seq']}"
        state["next_seq"] += 1
        entry = {
            "id": msg_id,
            "role": "user",
            "content": text,
            "model": str(model).strip() or "session-default",
            "status": "queued",
            "promoted": False,
        }
        state["side_chat"].append(entry)
        return copy.deepcopy(entry)

    def revoke_side_chat(self, conversation_id: str, msg_id: str) -> dict[str, Any]:
        state = self._ensure(conversation_id)
        for item in state["side_chat"]:
            if item["id"] == msg_id:
                if item["status"] != "queued":
                    raise ValueError(f"Only queued messages can be revoked (current={item['status']}).")
                item["status"] = "revoked"
                return copy.deepcopy(item)
        raise KeyError(f"Side-chat message '{msg_id}' not found.")

    def promote_side_chat(self, conversation_id: str, msg_id: str) -> dict[str, Any]:
        state = self._ensure(conversation_id)
        for item in state["side_chat"]:
            if item["id"] == msg_id:
                item["promoted"] = True
                item["status"] = "promoted"
                return copy.deepcopy(item)
        raise KeyError(f"Side-chat message '{msg_id}' not found.")


_DEFAULT_MANAGER = SidebarManager()

TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "sidebar_get_workspace",
        "description": "Get isolated per-conversation sidebar snapshot including file tree, open tabs, tasks, and side-chat.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id"],
            "properties": {
                "conversation_id": {"type": "string"},
                "search": {"type": "string", "description": "Optional filename/content search query."},
            },
        },
    },
    {
        "name": "sidebar_open_or_edit_file",
        "description": "Open, edit, save, or revert a virtual workspace file buffer with traversal protection.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id", "action", "path"],
            "properties": {
                "conversation_id": {"type": "string"},
                "action": {"type": "string", "enum": ["open", "edit", "save", "revert"]},
                "path": {"type": "string"},
                "content": {"type": "string"},
                "line": {"type": "integer", "default": 1},
            },
        },
    },
    {
        "name": "sidebar_diff_changes",
        "description": "Compute unified and structured line-level diffs for a single file or all dirty buffers.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id"],
            "properties": {
                "conversation_id": {"type": "string"},
                "path": {"type": "string"},
            },
        },
    },
    {
        "name": "sidebar_manage_tasks",
        "description": "Add, update, or list tasks inside a conversation's isolated Tasks tab.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id", "action"],
            "properties": {
                "conversation_id": {"type": "string"},
                "action": {"type": "string", "enum": ["list", "add", "update"]},
                "title": {"type": "string"},
                "kind": {"type": "string", "default": "checklist"},
                "task_id": {"type": "string"},
                "status": {"type": "string", "enum": ["pending", "running", "done", "blocked"]},
            },
        },
    },
    {
        "name": "sidebar_manage_side_chat",
        "description": "Queue, revoke, promote, or list messages in an isolated side-chat thread.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id", "action"],
            "properties": {
                "conversation_id": {"type": "string"},
                "action": {"type": "string", "enum": ["list", "enqueue", "revoke", "promote"]},
                "message": {"type": "string"},
                "model": {"type": "string", "default": "session-default"},
                "msg_id": {"type": "string"},
            },
        },
    },
    {
        "name": "sidebar_registry_op",
        "description": "List registered tabs/viewers, register custom extensions, or resolve a file viewer.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["list", "register_tab", "register_viewer", "resolve_viewer"]},
                "entry": {"type": "object"},
                "path": {"type": "string"},
            },
        },
    },
]


def handle_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    manager: SidebarManager | None = None,
) -> dict[str, Any]:
    """Dispatch an MCP tool call against the provided or default SidebarManager."""
    mgr = manager or _DEFAULT_MANAGER
    args = arguments or {}

    if name == "sidebar_get_workspace":
        cid = args["conversation_id"]
        snap = mgr.get_snapshot(cid)
        if args.get("search"):
            state = mgr._ensure(cid)
            snap["search_results"] = search_files(state["buffers"], str(args["search"]))
        return snap

    if name == "sidebar_open_or_edit_file":
        cid = args["conversation_id"]
        action = str(args["action"]).strip().lower()
        path = args["path"]
        if action == "open":
            return mgr.open_file(cid, path, int(args.get("line", 1)))
        if action == "edit":
            return mgr.edit_file(cid, path, str(args.get("content", "")))
        if action == "save":
            return mgr.save_file(cid, path)
        if action == "revert":
            return mgr.revert_file(cid, path)
        raise ValueError(f"Unsupported file action: {action}")

    if name == "sidebar_diff_changes":
        return mgr.diff_changes(args["conversation_id"], args.get("path"))

    if name == "sidebar_manage_tasks":
        cid = args["conversation_id"]
        action = str(args["action"]).strip().lower()
        if action == "list":
            return {"conversation_id": cid, "tasks": mgr.get_snapshot(cid)["tasks"]}
        if action == "add":
            return mgr.add_task(cid, args["title"], str(args.get("kind", "checklist")))
        if action == "update":
            return mgr.update_task(cid, args["task_id"], args["status"])
        raise ValueError(f"Unsupported task action: {action}")

    if name == "sidebar_manage_side_chat":
        cid = args["conversation_id"]
        action = str(args["action"]).strip().lower()
        if action == "list":
            return {"conversation_id": cid, "side_chat": mgr.get_snapshot(cid)["side_chat"]}
        if action == "enqueue":
            return mgr.enqueue_side_chat(cid, args["message"], str(args.get("model", "session-default")))
        if action == "revoke":
            return mgr.revoke_side_chat(cid, args["msg_id"])
        if action == "promote":
            return mgr.promote_side_chat(cid, args["msg_id"])
        raise ValueError(f"Unsupported side-chat action: {action}")

    if name == "sidebar_registry_op":
        action = str(args["action"]).strip().lower()
        if action == "list":
            return {
                "tabs": sorted(mgr.registry["tabs"].values(), key=lambda t: (t["order"], t["id"])),
                "viewers": sorted(mgr.registry["viewers"].values(), key=lambda v: (-v["priority"], v["id"])),
            }
        if action == "register_tab":
            return {"registered": register_tab(mgr.registry, dict(args["entry"]))}
        if action == "register_viewer":
            return {"registered": register_viewer(mgr.registry, dict(args["entry"]))}
        if action == "resolve_viewer":
            return {"viewer": resolve_viewer(mgr.registry, str(args["path"]))}
        raise ValueError(f"Unsupported registry action: {action}")

    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(description="SuperAI Pro Sidebar CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of arguments.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps(TOOL_SPEC, ensure_ascii=False, indent=2))
        return 0
    if ns.tool:
        try:
            payload = json.loads(ns.args)
            if not isinstance(payload, dict):
                raise ValueError("--args must decode to a JSON object")
            result = handle_tool(ns.tool, payload)
        except (ValueError, KeyError, FileNotFoundError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
