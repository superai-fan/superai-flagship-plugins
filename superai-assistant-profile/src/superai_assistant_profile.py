"""SuperAI Assistant Profile — pure stdlib global persona, memory vault, and session cleaner.

Provides:
- Global persona profile (name, language, persona prompt) with 3 built-in + custom presets
- Ordered system-prompt segment rendering (persona:prefix @ 0, memory:assistant @ 500)
  with subagent exclusion, minimal-mode `complete` mirroring, and prefix-cache metadata
- Markdown long-term memory vault with fail-closed conversation distillation and
  Jaccard near-duplicate timestamp refresh
- Safe session cleanup manager enforcing running-session refusal and strict
  `<project>/<session_id>` layout fencing inside `store_dir/sessions/`

Zero third-party dependencies and zero network/shell calls.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sys
from typing import Any

PLUGIN_ID = "superai-assistant-profile"
PLUGIN_VERSION = "1.0.0"
PERSONA_WARN_CHARS = 2000
DEDUP_JACCARD_THRESHOLD = 0.72
MAX_MEMORY_ENTRIES = 200

BUILTIN_PRESETS: dict[str, dict[str, str]] = {
    "default-1": {
        "id": "default-1",
        "label": "Concise Engineer",
        "name": "Nova",
        "language": "English",
        "persona": "Respond concisely with concrete steps, verified evidence, and minimal filler. State uncertainty clearly instead of guessing.",
    },
    "default-2": {
        "id": "default-2",
        "label": "Evidence Analyst",
        "name": "Atlas",
        "language": "English",
        "persona": "Prioritize traceable reasoning, edge-case checks, and explicit assumptions. Always separate observed facts from hypotheses.",
    },
    "default-3": {
        "id": "default-3",
        "label": "Warm Collaborator",
        "name": "Lumi",
        "language": "简体中文",
        "persona": "你是清晰、冷静、乐于协作的长期助理。优先给出可直接执行的方案，不确定时坦诚说明并给出验证路径。",
    },
}

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")
_MEM_LINE_RE = re.compile(r"^-\s*\[(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\]\s+(.+)$")

_FACT_CUE_RE = re.compile(
    r"\b(prefer|always|never|use|schedule|every|deadline|timezone|language|name is|my name|role is|call me|remember|avoid|keep|default)\b"
    r"|喜欢|偏好|总是|不要|记住|我的名字|叫我|默认|每周|每天|时区|语言|习惯|要求",
    re.IGNORECASE,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_mem_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


def _validate_id(value: str, label: str = "id") -> str:
    cleaned = str(value or "").strip()
    if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned or not _SAFE_ID_RE.match(cleaned):
        raise ValueError(f"Invalid {label}: {value!r}")
    return cleaned


def _tokenize(text: str) -> set[str]:
    tokens: set[str] = set()
    for chunk in _TOKEN_RE.findall(str(text or "").lower()):
        if _CJK_RE.search(chunk):
            if len(chunk) == 1:
                tokens.add(chunk)
            else:
                for i in range(len(chunk) - 1):
                    tokens.add(chunk[i : i + 2])
        else:
            if len(chunk) >= 2:
                tokens.add(chunk)
    return tokens


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def render_memory_markdown(entries: list[dict[str, str]]) -> str:
    return "\n".join(f"- [{e['ts']}] {e['text']}" for e in entries if e.get("text", "").strip())


def parse_memory_markdown(text: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _MEM_LINE_RE.match(line)
        if m:
            entries.append({"ts": m.group(1), "text": m.group(2).strip()})
        elif line.startswith("- "):
            entries.append({"ts": _utc_mem_stamp(), "text": line[2:].strip()})
    return entries


def extract_stable_facts(messages: list[dict[str, Any]], max_facts: int = 5) -> list[str]:
    """Deterministically distill stable preference/fact sentences from conversation messages."""
    facts: list[str] = []
    seen_toks: list[set[str]] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        if msg.get("selected", True) is False:
            continue
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        for part in re.split(r"[.!?\n。！？；;]+", content):
            sentence = " ".join(part.split()).strip()
            if len(sentence) < 6 or len(sentence) > 220:
                continue
            if not _FACT_CUE_RE.search(sentence):
                continue
            toks = _tokenize(sentence)
            if not toks:
                continue
            if any(_jaccard(toks, prev) >= DEDUP_JACCARD_THRESHOLD for prev in seen_toks):
                continue
            seen_toks.append(toks)
            facts.append(sentence)
            if len(facts) >= max(1, int(max_facts)):
                return facts
    return facts


class AssistantProfileManager:
    """Manages global persona profile, presets, memory vault, and safe session cleanup."""

    def __init__(self, store_dir: str | Path | None = None) -> None:
        self.store_dir: Path | None = Path(store_dir).resolve() if store_dir else None
        self.state: dict[str, Any] = {
            "profile": {
                "name": BUILTIN_PRESETS["default-3"]["name"],
                "language": BUILTIN_PRESETS["default-3"]["language"],
                "persona": BUILTIN_PRESETS["default-3"]["persona"],
                "revision": 1,
                "updated_at": _utc_now_iso(),
            },
            "settings": {
                "memory_enabled": True,
                "auto_memory": False,
                "cache_mode": "in_history",
            },
            "custom_presets": {},
            "memory": [],
            "sessions": {},
        }
        if self.store_dir:
            self.store_dir.mkdir(parents=True, exist_ok=True)
            self._load()

    def _state_file(self) -> Path:
        if not self.store_dir:
            raise RuntimeError("store_dir not configured.")
        return self.store_dir / "profile_state.json"

    def _load(self) -> None:
        if not self.store_dir:
            return
        path = self._state_file()
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.state.update(loaded)
            except (OSError, json.JSONDecodeError):
                pass

    def _save(self) -> None:
        if not self.store_dir:
            return
        self._state_file().write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")

    # --- Profile & Presets ---
    def get_profile(self) -> dict[str, Any]:
        prof = self.state["profile"]
        char_count = len(str(prof.get("persona") or ""))
        return {
            "ok": True,
            "profile": dict(prof),
            "settings": dict(self.state["settings"]),
            "persona_chars": char_count,
            "persona_over_warn": char_count > PERSONA_WARN_CHARS,
            "builtin_presets": list(BUILTIN_PRESETS.values()),
            "custom_presets": list(self.state["custom_presets"].values()),
        }

    def update_profile(
        self,
        *,
        name: str | None = None,
        language: str | None = None,
        persona: str | None = None,
        memory_enabled: bool | None = None,
        auto_memory: bool | None = None,
        cache_mode: str | None = None,
    ) -> dict[str, Any]:
        prof = self.state["profile"]
        if name is not None:
            prof["name"] = str(name).strip()[:80]
        if language is not None:
            prof["language"] = str(language).strip()[:40]
        if persona is not None:
            prof["persona"] = str(persona).strip()
        prof["revision"] = int(prof.get("revision", 1)) + 1
        prof["updated_at"] = _utc_now_iso()

        settings = self.state["settings"]
        if memory_enabled is not None:
            settings["memory_enabled"] = bool(memory_enabled)
        if auto_memory is not None:
            settings["auto_memory"] = bool(auto_memory)
        if cache_mode in ("in_history", "prefix_reset"):
            settings["cache_mode"] = cache_mode

        self._save()
        return self.get_profile()

    def apply_preset(self, preset_id: str) -> dict[str, Any]:
        pid = str(preset_id or "").strip()
        preset = BUILTIN_PRESETS.get(pid) or self.state["custom_presets"].get(pid)
        if not preset:
            return {"ok": False, "code": "E_PRESET_NOT_FOUND", "error": f"Preset not found: {pid!r}"}
        return self.update_profile(name=preset["name"], language=preset["language"], persona=preset["persona"])

    def save_custom_preset(self, preset_id: str, label: str = "") -> dict[str, Any]:
        pid = _validate_id(preset_id, "preset_id")
        if pid in BUILTIN_PRESETS:
            return {"ok": False, "code": "E_BUILTIN_LOCKED", "error": "Cannot overwrite a built-in preset."}
        prof = self.state["profile"]
        entry = {
            "id": pid,
            "label": str(label or prof.get("name") or pid).strip()[:40],
            "name": prof.get("name", ""),
            "language": prof.get("language", ""),
            "persona": prof.get("persona", ""),
        }
        self.state["custom_presets"][pid] = entry
        self._save()
        return {"ok": True, "preset": entry}

    def delete_custom_preset(self, preset_id: str) -> dict[str, Any]:
        pid = _validate_id(preset_id, "preset_id")
        if pid in BUILTIN_PRESETS:
            return {"ok": False, "code": "E_BUILTIN_LOCKED", "error": "Cannot delete a built-in preset."}
        removed = self.state["custom_presets"].pop(pid, None)
        if not removed:
            return {"ok": False, "code": "E_PRESET_NOT_FOUND", "error": f"Custom preset not found: {pid!r}"}
        self._save()
        return {"ok": True, "deleted": pid}

    # --- System Prompt Rendering ---
    def render_prompt_segments(self, *, mode: str = "standard", is_subagent: bool = False) -> dict[str, Any]:
        prof = self.state["profile"]
        settings = self.state["settings"]
        segments: list[dict[str, Any]] = []

        if not is_subagent:
            parts: list[str] = []
            if prof.get("name"):
                parts.append(f"Your name is {prof['name']}.")
            if prof.get("language"):
                parts.append(f"Reply in {prof['language']} throughout.")
            if prof.get("persona"):
                parts.append(str(prof["persona"]))
            persona_text = "\n\n".join(parts)
            if persona_text:
                segments.append(
                    {
                        "id": "persona:prefix",
                        "order": 0,
                        "complete": mode == "minimal",
                        "text": persona_text,
                    }
                )

        if settings.get("memory_enabled") and self.state["memory"]:
            segments.append(
                {
                    "id": "memory:assistant",
                    "order": 500,
                    "complete": False,
                    "text": render_memory_markdown(self.state["memory"]),
                }
            )

        auto_tool_registered = bool(settings.get("memory_enabled") and settings.get("auto_memory"))
        return {
            "ok": True,
            "mode": mode,
            "is_subagent": is_subagent,
            "cache_mode": settings.get("cache_mode", "in_history"),
            "preserves_history_prefix": settings.get("cache_mode") == "in_history",
            "auto_memory_tool_enabled": auto_tool_registered,
            "segments": segments,
        }

    # --- Memory Vault & Fail-Closed Distillation ---
    def memory_add(self, fact: str, *, require_auto: bool = False, ts: str | None = None) -> dict[str, Any]:
        settings = self.state["settings"]
        if require_auto and not (settings.get("memory_enabled") and settings.get("auto_memory")):
            return {"ok": False, "code": "E_AUTO_MEMORY_DISABLED", "error": "Enable both memory_enabled and auto_memory for automatic writes."}
        cleaned = " ".join(str(fact or "").split()).strip()
        if not cleaned:
            return {"ok": False, "code": "E_EMPTY_FACT", "error": "Memory fact must not be empty."}
        stamp = ts or _utc_mem_stamp()
        toks = _tokenize(cleaned)
        for entry in self.state["memory"]:
            if _jaccard(toks, _tokenize(entry["text"])) >= DEDUP_JACCARD_THRESHOLD:
                entry["ts"] = stamp
                self._save()
                return {"ok": True, "deduplicated": True, "entry": entry, "total": len(self.state["memory"])}
        new_entry = {"ts": stamp, "text": cleaned}
        self.state["memory"].append(new_entry)
        if len(self.state["memory"]) > MAX_MEMORY_ENTRIES:
            del self.state["memory"][: len(self.state["memory"]) - MAX_MEMORY_ENTRIES]
        self._save()
        return {"ok": True, "deduplicated": False, "entry": new_entry, "total": len(self.state["memory"])}

    def memory_delete(self, index: int) -> dict[str, Any]:
        idx = int(index)
        if idx < 0 or idx >= len(self.state["memory"]):
            return {"ok": False, "code": "E_INDEX_OUT_OF_RANGE", "error": f"Memory index out of range: {idx}"}
        removed = self.state["memory"].pop(idx)
        self._save()
        return {"ok": True, "removed": removed, "total": len(self.state["memory"])}

    def memory_replace_markdown(self, markdown_text: str) -> dict[str, Any]:
        parsed = parse_memory_markdown(markdown_text)
        self.state["memory"] = parsed[-MAX_MEMORY_ENTRIES:]
        self._save()
        return {"ok": True, "total": len(self.state["memory"]), "markdown": render_memory_markdown(self.state["memory"])}

    def memory_list(self) -> dict[str, Any]:
        return {
            "ok": True,
            "total": len(self.state["memory"]),
            "entries": list(self.state["memory"]),
            "markdown": render_memory_markdown(self.state["memory"]),
        }

    def distill_messages(self, messages: list[dict[str, Any]], *, max_facts: int = 5, apply: bool = True) -> dict[str, Any]:
        """Fail-closed distillation: writes nothing if no usable durable facts are extracted."""
        if not self.state["settings"].get("memory_enabled"):
            return {"ok": False, "code": "E_MEMORY_DISABLED", "error": "Assistant memory is disabled."}
        if not messages:
            return {"ok": False, "code": "E_NO_MESSAGES", "error": "No messages provided for distillation."}
        facts = extract_stable_facts(messages, max_facts=max_facts)
        if not facts:
            return {"ok": False, "code": "E_NO_USABLE_FACTS", "error": "No durable facts detected; memory unchanged."}
        added: list[dict[str, Any]] = []
        refreshed = 0
        if apply:
            for fact in facts:
                res = self.memory_add(fact)
                if res.get("ok"):
                    if res.get("deduplicated"):
                        refreshed += 1
                    else:
                        added.append(res["entry"])
        return {
            "ok": True,
            "extracted": facts,
            "added_count": len(added),
            "refreshed_count": refreshed,
            "applied": apply,
        }

    # --- Safe Session Cleanup ---
    def register_session(self, project: str, session_id: str, title: str = "", status: str = "idle", size_kb: int = 64) -> dict[str, Any]:
        proj = _validate_id(project, "project")
        sid = _validate_id(session_id, "session_id")
        st = str(status or "idle").strip().lower()
        if st not in ("running", "idle", "archived"):
            return {"ok": False, "code": "E_INVALID_STATUS", "error": f"Unknown session status: {st!r}"}
        key = f"{proj}/{sid}"
        rec = {
            "key": key,
            "project": proj,
            "session_id": sid,
            "title": str(title or sid).strip(),
            "status": st,
            "size_kb": max(0, int(size_kb)),
            "updated_at": _utc_now_iso(),
        }
        self.state["sessions"][key] = rec
        if self.store_dir:
            sdir = self.store_dir / "sessions" / proj / sid
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "session.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        self._save()
        return {"ok": True, "session": rec}

    def list_sessions(self) -> dict[str, Any]:
        items = sorted(self.state["sessions"].values(), key=lambda s: s["updated_at"], reverse=True)
        return {"ok": True, "total": len(items), "sessions": items}

    def delete_session(self, project: str, session_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        """Safely remove a `<project>/<session_id>` entry and sandboxed dir unless running."""
        try:
            proj = _validate_id(project, "project")
            sid = _validate_id(session_id, "session_id")
        except ValueError as exc:
            return {"ok": False, "code": "E_INVALID_LAYOUT", "error": str(exc)}

        key = f"{proj}/{sid}"
        rec = self.state["sessions"].get(key)
        if not rec:
            return {"ok": False, "code": "E_SESSION_NOT_FOUND", "error": f"Session not found: {key}"}
        if rec.get("status") == "running":
            return {"ok": False, "code": "E_SESSION_RUNNING", "error": f"Session {key} is running; stop it before deletion."}
        if dry_run:
            return {"ok": True, "dry_run": True, "would_delete": key, "freed_kb": rec.get("size_kb", 0)}

        if self.store_dir:
            sessions_root = (self.store_dir / "sessions").resolve()
            target = (sessions_root / proj / sid).resolve()
            if sessions_root in target.parents and target.exists():
                shutil.rmtree(target)
        del self.state["sessions"][key]
        self._save()
        return {"ok": True, "deleted": key, "freed_kb": rec.get("size_kb", 0), "detached_from_idle": rec.get("status") == "idle"}


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "profile_manage",
        "description": "Get/update global assistant persona profile, settings, and built-in or custom presets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["get", "update", "apply_preset", "save_preset", "delete_preset"], "default": "get"},
                "name": {"type": "string"},
                "language": {"type": "string"},
                "persona": {"type": "string"},
                "memory_enabled": {"type": "boolean"},
                "auto_memory": {"type": "boolean"},
                "cache_mode": {"type": "string", "enum": ["in_history", "prefix_reset"]},
                "preset_id": {"type": "string"},
                "label": {"type": "string"},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "profile_render",
        "description": "Render ordered system-prompt segments (persona:prefix @ 0, memory:assistant @ 500) with subagent/minimal handling.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["standard", "ptc", "minimal", "creative"], "default": "standard"},
                "is_subagent": {"type": "boolean", "default": False},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "memory_vault",
        "description": "List, add, delete, or replace Markdown entries in the assistant long-term memory vault.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["list", "add", "delete", "replace_markdown"], "default": "list"},
                "fact": {"type": "string"},
                "require_auto": {"type": "boolean", "default": False},
                "index": {"type": "integer"},
                "markdown": {"type": "string"},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "memory_distill",
        "description": "Fail-closed distillation of durable facts from selected conversation messages into the memory vault.",
        "inputSchema": {
            "type": "object",
            "required": ["messages"],
            "properties": {
                "messages": {"type": "array", "items": {"type": "object"}},
                "max_facts": {"type": "integer", "default": 5},
                "apply": {"type": "boolean", "default": True},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "session_list",
        "description": "Register or list sessions tracked by the assistant profile cleanup manager.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["list", "register"], "default": "list"},
                "project": {"type": "string"},
                "session_id": {"type": "string"},
                "title": {"type": "string"},
                "status": {"type": "string", "enum": ["running", "idle", "archived"]},
                "size_kb": {"type": "integer"},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "session_cleanup",
        "description": "Safely delete an idle/archived `<project>/<session_id>` session (blocks running sessions and traversal).",
        "inputSchema": {
            "type": "object",
            "required": ["project", "session_id"],
            "properties": {
                "project": {"type": "string"},
                "session_id": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
                "store_dir": {"type": "string"},
            },
        },
    },
]

_DEFAULT_MGR = AssistantProfileManager()


def _resolve_mgr(args: dict[str, Any]) -> AssistantProfileManager:
    store_dir = args.get("store_dir")
    return AssistantProfileManager(store_dir=str(store_dir)) if store_dir else _DEFAULT_MGR


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the assistant profile manager."""
    args = dict(arguments or {})
    try:
        mgr = _resolve_mgr(args)
        if name == "profile_manage":
            op = str(args.get("op", "get")).strip().lower()
            if op == "get":
                return mgr.get_profile()
            if op == "update":
                return mgr.update_profile(
                    name=args.get("name"),
                    language=args.get("language"),
                    persona=args.get("persona"),
                    memory_enabled=args.get("memory_enabled"),
                    auto_memory=args.get("auto_memory"),
                    cache_mode=args.get("cache_mode"),
                )
            if op == "apply_preset":
                return mgr.apply_preset(args.get("preset_id", ""))
            if op == "save_preset":
                return mgr.save_custom_preset(args.get("preset_id", ""), args.get("label", ""))
            if op == "delete_preset":
                return mgr.delete_custom_preset(args.get("preset_id", ""))
            return {"ok": False, "code": "E_UNKNOWN_OP", "error": f"Unknown op: {op!r}"}
        if name == "profile_render":
            return mgr.render_prompt_segments(mode=str(args.get("mode", "standard")), is_subagent=bool(args.get("is_subagent", False)))
        if name == "memory_vault":
            op = str(args.get("op", "list")).strip().lower()
            if op == "list":
                return mgr.memory_list()
            if op == "add":
                return mgr.memory_add(args.get("fact", ""), require_auto=bool(args.get("require_auto", False)))
            if op == "delete":
                return mgr.memory_delete(int(args.get("index", -1)))
            if op == "replace_markdown":
                return mgr.memory_replace_markdown(args.get("markdown", ""))
            return {"ok": False, "code": "E_UNKNOWN_OP", "error": f"Unknown op: {op!r}"}
        if name == "memory_distill":
            return mgr.distill_messages(args.get("messages") or [], max_facts=int(args.get("max_facts", 5)), apply=bool(args.get("apply", True)))
        if name == "session_list":
            op = str(args.get("op", "list")).strip().lower()
            if op == "register":
                return mgr.register_session(args.get("project", ""), args.get("session_id", ""), args.get("title", ""), args.get("status", "idle"), int(args.get("size_kb", 64)))
            return mgr.list_sessions()
        if name == "session_cleanup":
            return mgr.delete_session(args.get("project", ""), args.get("session_id", ""), dry_run=bool(args.get("dry_run", False)))
        return {"ok": False, "code": "E_UNKNOWN_TOOL", "error": f"Unknown tool: {name!r}"}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return {"ok": False, "code": "E_INVALID_INPUT", "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Assistant Profile CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments.")
    parser.add_argument("--store-dir", type=str, default="", help="Optional profile storage directory.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0
    if not ns.tool:
        parser.print_help()
        return 1
    try:
        parsed_args = json.loads(ns.args) if ns.args else {}
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "code": "E_BAD_JSON", "error": str(exc)}), file=sys.stderr)
        return 1
    if not isinstance(parsed_args, dict):
        print(json.dumps({"ok": False, "code": "E_BAD_ARGS", "error": "--args must be a JSON object"}), file=sys.stderr)
        return 1
    if ns.store_dir and "store_dir" not in parsed_args:
        parsed_args["store_dir"] = ns.store_dir
    result = handle_tool(ns.tool, parsed_args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
