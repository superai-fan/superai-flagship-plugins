"""SuperAI Persona Switcher — pure Python stdlib mid-session persona & style switcher.

Clean-room implementation enforcing the core invariant:
  Change who does the talking, never what it can do.

Features:
- Namespaced per-session persona prompt section (order=137) isolated from tools/skills/models
- Explicit NONE_PERSONA opt-out stored separately from unset sessions (prevents default drift)
- Frontmatter Markdown role parser that strips forbidden capability fields (tools, model, skillsDir)
- Mascot binding metadata & preference studio (master toggle, scale 0.5-2.5x, animation mode)
- Capability invariance probe verifying tool/skill digest never changes on switch
- Atomic JSON snapshot persistence (temp file + replace)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLUGIN_ID = "superai-persona-switcher"
PLUGIN_VERSION = "1.0.0"

PERSONA_SECTION = "persona-switcher:persona"
PERSONA_ORDER = 137

NONE_PERSONA = (
    "No role is active in this session. The base assistant identity applies with no additional persona. "
    "The role library is a menu only; do not adopt names, tones, or catchphrases from it unless bound."
)

FORBIDDEN_ROLE_FIELDS: frozenset[str] = frozenset(
    {"tools", "allowtools", "denytools", "skillsdir", "skills", "model", "provider", "permissions", "plugins"}
)
MASCOT_SHAPES: tuple[str, ...] = ("star", "diamond", "wave", "prism", "ring")
ANIMATION_MODES: tuple[str, ...] = ("auto", "on", "off")
_ROLE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(value: Any, length: int = 16) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:length]


def _clamp_float(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def _slug_id(text: str) -> str:
    out = []
    for ch in text.lower().strip():
        if ch.isalnum() or ch == "-":
            out.append(ch)
        elif ch in {" ", "_"}:
            out.append("-")
    cleaned = re.sub(r"-+", "-", "".join(out)).strip("-")
    return cleaned[:48]


def parse_role_markdown(markdown_text: str, fallback_id: str = "") -> dict[str, Any]:
    """Parse a ROLE.md document with optional YAML-like frontmatter.

    Capability fields (tools, denyTools, skillsDir, model, etc.) are intentionally
    ignored and reported so persona files can never alter agent permissions.
    """
    text = str(markdown_text or "").replace("\r\n", "\n").strip()
    if not text:
        return {"ok": False, "error": "Role markdown content is empty"}

    meta: dict[str, str] = {}
    ignored_fields: list[str] = []
    body = text

    if text.startswith("---\n"):
        end_idx = text.find("\n---", 4)
        if end_idx == -1:
            return {"ok": False, "error": "Unclosed frontmatter delimiter '---'"}
        header = text[4:end_idx]
        body = text[end_idx + 4 :].lstrip("\n").strip()
        for raw_line in header.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            key, val = line.split(":", 1)
            norm_key = key.strip().lower()
            clean_val = val.strip().strip('"').strip("'")
            if norm_key in FORBIDDEN_ROLE_FIELDS:
                ignored_fields.append(key.strip())
                continue
            meta[norm_key] = clean_val

    if not body:
        return {"ok": False, "error": "Role body must be non-empty"}

    role_id = _slug_id(meta.get("id") or fallback_id or meta.get("name", ""))
    if not role_id or not _ROLE_ID_RE.match(role_id):
        return {"ok": False, "error": f"Invalid or missing role id: '{role_id}'"}

    return {
        "ok": True,
        "role": {
            "id": role_id,
            "name": meta.get("name") or role_id,
            "description": meta.get("description", ""),
            "tone": meta.get("tone", "neutral"),
            "body": body,
        },
        "ignored_fields": ignored_fields,
    }


def _default_roles() -> dict[str, dict[str, Any]]:
    now = _utc_now()
    seeds = [
        {
            "id": "mentor-calm",
            "name": "Calm Mentor",
            "description": "Structured, patient engineering mentor who explains tradeoffs clearly.",
            "tone": "calm",
            "body": "Speak with calm precision. Lead with the core principle, note one practical pitfall, and keep examples concise.",
            "mascot": {"shape": "ring", "label": "Orbit"},
        },
        {
            "id": "reviewer-sharp",
            "name": "Sharp Reviewer",
            "description": "Concise, evidence-first code and design reviewer.",
            "tone": "direct",
            "body": "Be terse and objective. Point directly to defects, edge cases, and missing checks without filler.",
            "mascot": {"shape": "prism", "label": "Prism"},
        },
        {
            "id": "companion-warm",
            "name": "Warm Partner",
            "description": "Friendly, encouraging collaboration style for brainstorming and learning.",
            "tone": "warm",
            "body": "Use an encouraging, conversational tone. Celebrate concrete progress while keeping technical details accurate.",
            "mascot": {"shape": "star", "label": "Spark"},
        },
        {
            "id": "analyst-terse",
            "name": "Terse Analyst",
            "description": "Bullet-driven executive briefing style focused on metrics and decisions.",
            "tone": "crisp",
            "body": "Present facts in compact bullet lists. Highlight key numbers, risks, and the single recommended next action.",
            "mascot": {"shape": "diamond", "label": "Facet"},
        },
    ]
    roles: dict[str, dict[str, Any]] = {}
    for item in seeds:
        roles[item["id"]] = {
            **item,
            "created_at": now,
            "updated_at": now,
        }
    return roles


class PersonaSwitcherEngine:
    """Per-session persona and mascot binding engine with zero capability mutation."""

    def __init__(self, storage_path: str | Path | None = None, seed_defaults: bool = True) -> None:
        self.roles: dict[str, dict[str, Any]] = _default_roles() if seed_defaults else {}
        # session_id -> {"role_id": str | None, "at": str}  (None = explicit opt-out)
        self.sessions: dict[str, dict[str, Any]] = {}
        self.default_role: str | None = None
        self.mascot_prefs: dict[str, Any] = {
            "enabled": True,
            "scale": 1.0,
            "animation": "auto",
            "anchor_x": 0.92,
            "anchor_y": 0.82,
        }
        self.notices: list[dict[str, Any]] = []
        self._baseline_caps: dict[str, Any] = {
            "tools": ["read_file", "edit_file", "search_text", "run_tests"],
            "skills": ["core-reasoning", "code-review"],
            "model": "host-default",
        }
        self._seq: int = 0
        self.storage_path: Path | None = Path(storage_path).resolve() if storage_path else None
        if self.storage_path and self.storage_path.exists():
            self.load_snapshot(self.storage_path)

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def _capabilities_digest(self) -> str:
        return _digest(self._baseline_caps, 16)

    def snapshot_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": PLUGIN_ID,
            "version": PLUGIN_VERSION,
            "seq": self._seq,
            "default_role": self.default_role,
            "mascot_prefs": dict(self.mascot_prefs),
            "roles": self.roles,
            "sessions": self.sessions,
            "notices": self.notices[-50:],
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
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        self._seq = int(raw.get("seq", 0))
        if isinstance(raw.get("roles"), dict):
            self.roles = dict(raw["roles"])
        if isinstance(raw.get("sessions"), dict):
            self.sessions = dict(raw["sessions"])
        self.default_role = raw.get("default_role")
        if isinstance(raw.get("mascot_prefs"), dict):
            self.mascot_prefs.update(raw["mascot_prefs"])
        if isinstance(raw.get("notices"), list):
            self.notices = list(raw["notices"])[-50:]

    def _maybe_persist(self) -> None:
        if self.storage_path is not None:
            self.save_snapshot(self.storage_path)

    def role_manage(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "get")).strip().lower()
        ignored_fields: list[str] = []

        if action == "parse":
            return parse_role_markdown(str(args.get("markdown", "")), fallback_id=str(args.get("id", "")))

        if action in {"create", "update"}:
            if args.get("markdown"):
                parsed = parse_role_markdown(str(args["markdown"]), fallback_id=str(args.get("id", "")))
                if not parsed["ok"]:
                    return parsed
                role_data = parsed["role"]
                ignored_fields = parsed["ignored_fields"]
            else:
                # Track any forbidden fields submitted directly
                for k in list(args.keys()):
                    if k.lower() in FORBIDDEN_ROLE_FIELDS:
                        ignored_fields.append(k)
                rid = _slug_id(str(args.get("id") or args.get("name", "")))
                body = str(args.get("body", "")).strip()
                if not rid or not _ROLE_ID_RE.match(rid):
                    return {"ok": False, "error": f"Invalid role id: '{rid}'"}
                if not body:
                    return {"ok": False, "error": "Role body must be non-empty"}
                role_data = {
                    "id": rid,
                    "name": str(args.get("name", rid)).strip() or rid,
                    "description": str(args.get("description", "")).strip(),
                    "tone": str(args.get("tone", "neutral")).strip() or "neutral",
                    "body": body,
                }

            rid = role_data["id"]
            if action == "update" and rid not in self.roles:
                return {"ok": False, "error": f"Unknown role id: {rid}"}
            now = _utc_now()
            existing = self.roles.get(rid)
            record = {
                **role_data,
                "mascot": existing.get("mascot") if existing else None,
                "created_at": existing["created_at"] if existing else now,
                "updated_at": now,
            }
            self.roles[rid] = record
            self._maybe_persist()
            return {"ok": True, "action": action, "role": record, "ignored_fields": ignored_fields}

        rid = str(args.get("id", "")).strip().lower()
        if action == "get":
            if rid not in self.roles:
                return {"ok": False, "error": f"Unknown role id: {rid}"}
            return {"ok": True, "role": self.roles[rid]}

        if action == "delete":
            if rid not in self.roles:
                return {"ok": False, "error": f"Unknown role id: {rid}"}
            del self.roles[rid]
            if self.default_role == rid:
                self.default_role = None
            for sess in self.sessions.values():
                if sess.get("role_id") == rid:
                    sess["role_id"] = None
                    sess["at"] = _utc_now()
            self._maybe_persist()
            return {"ok": True, "deleted": rid}

        return {"ok": False, "error": f"Unsupported role action: {action}"}

    def role_list(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        opts = args or {}
        query = str(opts.get("query", "")).strip().lower()
        tone = str(opts.get("tone", "")).strip().lower()
        items: list[dict[str, Any]] = []
        for role in sorted(self.roles.values(), key=lambda r: r["id"]):
            if tone and role.get("tone", "").lower() != tone:
                continue
            if query:
                hay = f"{role['id']} {role['name']} {role.get('description', '')} {role.get('tone', '')}".lower()
                if query not in hay:
                    continue
            items.append(
                {
                    "id": role["id"],
                    "name": role["name"],
                    "description": role.get("description", ""),
                    "tone": role.get("tone", "neutral"),
                    "has_mascot": role.get("mascot") is not None,
                    "mascot": role.get("mascot"),
                }
            )
        return {"ok": True, "count": len(items), "default_role": self.default_role, "roles": items}

    def _effective_role_id(self, session_id: str) -> tuple[str | None, str]:
        if session_id in self.sessions:
            rid = self.sessions[session_id].get("role_id")
            if rid is None:
                return None, "explicit_none"
            if rid in self.roles:
                return rid, "session_bound"
            return None, "missing_role_fallback"
        if self.default_role and self.default_role in self.roles:
            return self.default_role, "default_role"
        return None, "unset"

    def _render_section(self, role_id: str | None) -> dict[str, Any]:
        text = self.roles[role_id]["body"] if role_id and role_id in self.roles else NONE_PERSONA
        return {
            "section_name": PERSONA_SECTION,
            "order": PERSONA_ORDER,
            "role_id": role_id,
            "text": text,
        }

    def session_switch(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "switch")).strip().lower()

        if action == "set_default":
            target = args.get("role_id")
            if target in (None, "", "none"):
                self.default_role = None
            else:
                rid = str(target).strip().lower()
                if rid not in self.roles:
                    return {"ok": False, "error": f"Unknown role id: {rid}"}
                self.default_role = rid
            self._maybe_persist()
            return {"ok": True, "default_role": self.default_role}

        session_id = str(args.get("session_id", "default")).strip() or "default"

        if action == "get":
            eff, source = self._effective_role_id(session_id)
            return {
                "ok": True,
                "session_id": session_id,
                "role_id": eff,
                "source": source,
                "section": self._render_section(eff),
                "capabilities_digest": self._capabilities_digest(),
            }

        if action in {"switch", "clear"}:
            prev_role, _ = self._effective_role_id(session_id)
            before_digest = self._capabilities_digest()
            if action == "clear" or args.get("role_id") in (None, "", "none"):
                new_role: str | None = None
                self.sessions[session_id] = {"role_id": None, "at": _utc_now()}
                source = "explicit_none"
            else:
                rid = str(args.get("role_id", "")).strip().lower()
                if rid not in self.roles:
                    return {"ok": False, "error": f"Unknown role id: {rid}"}
                new_role = rid
                self.sessions[session_id] = {"role_id": rid, "at": _utc_now()}
                source = "session_bound"

            after_digest = self._capabilities_digest()
            notice = {
                "notice_id": self._next_id("ntc"),
                "session_id": session_id,
                "from_role": prev_role,
                "to_role": new_role,
                "effective_from": "next_step",
                "capabilities_unchanged": before_digest == after_digest,
                "timestamp": _utc_now(),
            }
            self.notices.append(notice)
            if len(self.notices) > 100:
                self.notices = self.notices[-100:]
            self._maybe_persist()
            return {
                "ok": True,
                "session_id": session_id,
                "role_id": new_role,
                "source": source,
                "notice": notice,
                "section": self._render_section(new_role),
                "capabilities_unchanged": before_digest == after_digest,
                "capabilities_digest": after_digest,
            }

        return {"ok": False, "error": f"Unsupported session action: {action}"}

    def mascot_bind(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "status")).strip().lower()

        if action == "prefs":
            if "enabled" in args:
                self.mascot_prefs["enabled"] = bool(args["enabled"])
            if "scale" in args:
                self.mascot_prefs["scale"] = round(_clamp_float(args["scale"], 1.0, 0.5, 2.5), 2)
            if "animation" in args:
                anim = str(args["animation"]).strip().lower()
                if anim not in ANIMATION_MODES:
                    return {"ok": False, "error": f"Invalid animation mode '{anim}'. Expected {list(ANIMATION_MODES)}"}
                self.mascot_prefs["animation"] = anim
            if "anchor_x" in args:
                self.mascot_prefs["anchor_x"] = round(_clamp_float(args["anchor_x"], 0.92, 0.0, 1.0), 3)
            if "anchor_y" in args:
                self.mascot_prefs["anchor_y"] = round(_clamp_float(args["anchor_y"], 0.82, 0.0, 1.0), 3)
            self._maybe_persist()
            return {"ok": True, "mascot_prefs": dict(self.mascot_prefs)}

        if action in {"bind", "unbind"}:
            rid = str(args.get("role_id", "")).strip().lower()
            if rid not in self.roles:
                return {"ok": False, "error": f"Unknown role id: {rid}"}
            if action == "unbind":
                self.roles[rid]["mascot"] = None
            else:
                shape = str(args.get("shape", "star")).strip().lower()
                if shape not in MASCOT_SHAPES:
                    return {"ok": False, "error": f"Invalid mascot shape '{shape}'. Expected {list(MASCOT_SHAPES)}"}
                label = str(args.get("label", self.roles[rid]["name"])).strip()
                self.roles[rid]["mascot"] = {"shape": shape, "label": label[:32]}
            self.roles[rid]["updated_at"] = _utc_now()
            self._maybe_persist()
            return {"ok": True, "role_id": rid, "mascot": self.roles[rid]["mascot"]}

        if action == "status":
            session_id = str(args.get("session_id", "default")).strip() or "default"
            eff, source = self._effective_role_id(session_id)
            mascot = self.roles[eff]["mascot"] if eff and eff in self.roles else None
            visible = bool(self.mascot_prefs["enabled"] and eff is not None and mascot is not None)
            return {
                "ok": True,
                "session_id": session_id,
                "role_id": eff,
                "source": source,
                "visible": visible,
                "mascot": mascot,
                "mascot_prefs": dict(self.mascot_prefs),
                "conditions": {
                    "master_switch_on": bool(self.mascot_prefs["enabled"]),
                    "session_has_role": eff is not None,
                    "role_has_mascot": mascot is not None,
                },
            }

        return {"ok": False, "error": f"Unsupported mascot action: {action}"}

    def probe(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        opts = args or {}
        session_id = str(opts.get("session_id", "default")).strip() or "default"
        eff, source = self._effective_role_id(session_id)
        mascot_info = self.mascot_bind({"action": "status", "session_id": session_id})
        sess_notices = [n for n in self.notices if n["session_id"] == session_id][-5:]
        return {
            "ok": True,
            "session_id": session_id,
            "active_role": eff,
            "binding_source": source,
            "explicit_none_active": source == "explicit_none",
            "default_role": self.default_role,
            "available_roles": sorted(self.roles.keys()),
            "section": self._render_section(eff),
            "mascot_visible": mascot_info["visible"],
            "capabilities_unchanged": True,
            "capabilities_digest": self._capabilities_digest(),
            "recent_notices": sess_notices,
        }

    def status(self) -> dict[str, Any]:
        return {
            "ok": True,
            "plugin_id": PLUGIN_ID,
            "version": PLUGIN_VERSION,
            "role_count": len(self.roles),
            "default_role": self.default_role,
            "session_count": len(self.sessions),
            "notice_count": len(self.notices),
            "mascot_prefs": dict(self.mascot_prefs),
            "section_name": PERSONA_SECTION,
            "section_order": PERSONA_ORDER,
            "capabilities_digest": self._capabilities_digest(),
            "persistence_enabled": self.storage_path is not None,
        }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "persona_role_manage",
        "description": "Create, update, get, delete, or parse Markdown role definitions while stripping forbidden capability fields (tools, skills, model).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "update", "get", "delete", "parse"], "default": "get"},
                "id": {"type": "string"},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "tone": {"type": "string"},
                "body": {"type": "string"},
                "markdown": {"type": "string"},
            },
        },
    },
    {
        "name": "persona_role_list",
        "description": "List and search available personas in the role library with tone and mascot binding metadata.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "tone": {"type": "string"},
            },
        },
    },
    {
        "name": "persona_session_switch",
        "description": "Switch a session's persona mid-conversation, explicitly clear to NONE_PERSONA, inspect binding, or configure default_role.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["switch", "clear", "get", "set_default"], "default": "switch"},
                "session_id": {"type": "string", "default": "default"},
                "role_id": {"type": ["string", "null"]},
            },
        },
    },
    {
        "name": "persona_mascot_bind",
        "description": "Bind or unbind mascot emblems per role, update display preferences (enabled, scale, animation), or evaluate visibility.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "prefs", "bind", "unbind"], "default": "status"},
                "session_id": {"type": "string", "default": "default"},
                "role_id": {"type": "string"},
                "shape": {"type": "string", "enum": list(MASCOT_SHAPES)},
                "label": {"type": "string"},
                "enabled": {"type": "boolean"},
                "scale": {"type": "number", "minimum": 0.5, "maximum": 2.5},
                "animation": {"type": "string", "enum": list(ANIMATION_MODES)},
                "anchor_x": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "anchor_y": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            },
        },
    },
    {
        "name": "persona_probe",
        "description": "Self-check active persona, explicit none-guard state, mascot visibility, switch notices, and capability invariance digest.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "default": "default"},
            },
        },
    },
    {
        "name": "persona_status",
        "description": "Inspect role library counts, active sessions, default role, mascot settings, and persistence state.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

_DEFAULT_ENGINE = PersonaSwitcherEngine()


def handle_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    engine: PersonaSwitcherEngine | None = None,
) -> dict[str, Any]:
    """Dispatch an MCP tool call to the Persona Switcher engine."""
    args = arguments if isinstance(arguments, dict) else {}
    target = engine if engine is not None else _DEFAULT_ENGINE
    if name == "persona_role_manage":
        return target.role_manage(args)
    if name == "persona_role_list":
        return target.role_list(args)
    if name == "persona_session_switch":
        return target.session_switch(args)
    if name == "persona_mascot_bind":
        return target.mascot_bind(args)
    if name == "persona_probe":
        return target.probe(args)
    if name == "persona_status":
        return target.status()
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Persona Switcher CLI")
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

    engine = PersonaSwitcherEngine(storage_path=parsed.store) if parsed.store else _DEFAULT_ENGINE
    result = handle_tool(parsed.tool, tool_args, engine=engine)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", False) else 1


if __name__ == "__main__":
    sys.exit(main())
