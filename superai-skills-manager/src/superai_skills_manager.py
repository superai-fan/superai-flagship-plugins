"""Zero-trust local Agent Skills registry, validator, and policy scanner.

Pure Python 3.12 standard library implementation with no network clients,
no dynamic code execution, and non-destructive state toggles.
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

PLUGIN_ID = "superai-skills-manager"
PLUGIN_VERSION = "1.0.0"

DEFAULT_MAX_DEPTH = 6
DEFAULT_MAX_ENTRIES = 500
DEFAULT_MAX_DOC_BYTES = 262_144
DEFAULT_BODY_PREVIEW_CHARS = 600
STATE_FILENAME = "skills-registry-state.json"

_KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_DEVICE_NAME_RE = re.compile(r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$", re.IGNORECASE)
_INSECURE_HTTP_RE = re.compile(r"http://[A-Za-z0-9.-]+")
_TRAVERSAL_RE = re.compile(r"(?:\.\./|\.\.\\)")
_LONG_BLOB_RE = re.compile(r"[A-Za-z0-9+/=]{160,}")
_FENCE_RE = re.compile(r"^```([A-Za-z0-9_-]+)?", re.MULTILINE)
_HIGH_RISK_PERMS = frozenset(
    {"admin", "root", "system", "filesystem_write", "network", "secret", "process", "unrestricted"}
)
_APPROVED_HOSTS = frozenset({"superai.fan", "github.com"})
_IGNORED_DIRS = frozenset({"__pycache__", "venv", ".venv", "dist", "build"})


@dataclass
class SkillManifest:
    """Normalized metadata record for a discovered Agent Skill."""

    skill_key: str
    skill_id: str
    name: str
    description: str
    category: str
    version: str
    license: str
    author: str
    tags: list[str]
    permissions: list[str]
    source: str
    rank: int
    entry_path: str
    doc_path: str
    rel_path: str
    kind: str
    sha256: str
    enabled: bool
    valid_name: bool
    has_frontmatter: bool
    trust_score: int = 100
    trust_tier: str = "trusted"
    shadowed_by: str | None = None
    note: str = ""
    body_length: int = 0
    body_preview: str = ""
    diagnostics: list[str] = field(default_factory=list)
    policy_findings: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def is_valid_skill_name(name: str) -> bool:
    """Return True if *name* follows strict lowercase kebab-case rules."""
    if not isinstance(name, str) or not (1 <= len(name) <= 64):
        return False
    return bool(_KEBAB_RE.fullmatch(name))


def is_safe_rel_path(rel_path: str) -> bool:
    """Validate that a relative skill path stays clean and free of traversal."""
    if not isinstance(rel_path, str) or not rel_path or len(rel_path) > 512:
        return False
    if rel_path.startswith(("/", "\\")) or "\x00" in rel_path:
        return False
    if any(ord(ch) < 32 for ch in rel_path):
        return False
    parts = rel_path.replace("\\", "/").split("/")
    for part in parts:
        if not part or part in {".", ".."} or part.startswith("."):
            return False
        if len(part) > 128 or _DEVICE_NAME_RE.fullmatch(part):
            return False
    return True


def _strip_quotes(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
        return val[1:-1].strip()
    return val


def _parse_inline_list(raw: str) -> list[str]:
    inner = raw.strip()[1:-1].strip()
    if not inner:
        return []
    return [_strip_quotes(item) for item in inner.split(",") if _strip_quotes(item)]


def parse_frontmatter(
    text: str,
    include_body: bool = False,
    preview_chars: int = DEFAULT_BODY_PREVIEW_CHARS,
) -> dict[str, Any]:
    """Progressively parse a YAML-subset frontmatter header from Markdown text.

    When *include_body* is False, stops scanning immediately after the closing
    ``---`` fence so discovery stays lightweight on large skill libraries.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    has_frontmatter = False
    meta: dict[str, Any] = {}
    body_text = normalized

    lines = normalized.split("\n")
    if lines and lines[0].strip() == "---":
        close_idx: int | None = None
        for idx in range(1, min(len(lines), 240)):
            if lines[idx].strip() == "---":
                close_idx = idx
                break
        if close_idx is not None:
            has_frontmatter = True
            header_lines = lines[1:close_idx]
            meta = _parse_header_lines(header_lines)
            body_text = "\n".join(lines[close_idx + 1 :])

    body_stripped = body_text.lstrip("\n")
    body_length = len(body_stripped)
    result: dict[str, Any] = {
        "has_frontmatter": has_frontmatter,
        "meta": meta,
        "body_length": body_length,
        "body_preview": body_stripped[:preview_chars] if include_body else "",
    }
    if include_body:
        result["body"] = body_stripped
    return result


def _parse_header_lines(header_lines: list[str]) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    active_list_key: str | None = None
    active_block_key: str | None = None
    block_buffer: list[str] = []

    def flush_block() -> None:
        nonlocal active_block_key, block_buffer
        if active_block_key is not None:
            meta[active_block_key] = " ".join(chunk.strip() for chunk in block_buffer if chunk.strip())
            active_block_key = None
            block_buffer = []

    for raw_line in header_lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if active_block_key is not None and (raw_line.startswith(" ") or raw_line.startswith("\t")):
            block_buffer.append(stripped)
            continue
        flush_block()

        if active_list_key is not None and stripped.startswith("- "):
            item = _strip_quotes(stripped[2:])
            if item:
                meta.setdefault(active_list_key, []).append(item)
            continue

        if ":" not in raw_line:
            continue
        active_list_key = None
        key_raw, val_raw = raw_line.split(":", 1)
        key = key_raw.strip().lower()
        val = val_raw.strip()
        if not key:
            continue
        if val in {">", "|", ">-", "|-"}:
            active_block_key = key
            block_buffer = []
        elif val == "":
            meta[key] = []
            active_list_key = key
        elif val.startswith("[") and val.endswith("]"):
            meta[key] = _parse_inline_list(val)
        elif val.lower() in {"true", "false"}:
            meta[key] = val.lower() == "true"
        else:
            meta[key] = _strip_quotes(val)

    flush_block()
    return meta


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [part.strip() for part in value.split(",") if part.strip()]
    return []


def compute_sha256(file_path: Path) -> str:
    """Compute streaming SHA-256 hex digest for a local file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while chunk := handle.read(16_384):
            digest.update(chunk)
    return digest.hexdigest()


def _default_state() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "disabled": [],
        "categories": {},
        "notes": {},
        "trust_overrides": {},
        "updated_at": _utc_now_iso(),
    }


def load_state(state_path: Path | None) -> dict[str, Any]:
    """Load non-destructive toggle and metadata state from disk."""
    state = _default_state()
    if state_path is None or not state_path.exists():
        return state
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return state
    if not isinstance(raw, dict):
        return state
    disabled = raw.get("disabled")
    if isinstance(disabled, list):
        state["disabled"] = sorted({str(item) for item in disabled if isinstance(item, str) and item})
    for mapping_key in ("categories", "notes", "trust_overrides"):
        mapping = raw.get(mapping_key)
        if isinstance(mapping, dict):
            state[mapping_key] = {
                str(k): str(v) for k, v in mapping.items() if isinstance(k, str) and isinstance(v, str)
            }
    if isinstance(raw.get("updated_at"), str):
        state["updated_at"] = raw["updated_at"]
    return state


def save_state(state_path: Path, state: dict[str, Any]) -> None:
    """Persist registry state atomically without modifying skill files."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "1.0",
        "disabled": sorted({str(item) for item in state.get("disabled", []) if item}),
        "categories": dict(sorted(state.get("categories", {}).items())),
        "notes": dict(sorted(state.get("notes", {}).items())),
        "trust_overrides": dict(sorted(state.get("trust_overrides", {}).items())),
        "updated_at": _utc_now_iso(),
    }
    tmp_path = state_path.with_suffix(state_path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, state_path)


def scan_policy_findings(
    parsed: dict[str, Any],
    skill_name: str,
    full_text: str,
) -> list[dict[str, Any]]:
    """Run static trust, completeness, and permission policy checks."""
    findings: list[dict[str, Any]] = []
    meta = parsed.get("meta", {}) if isinstance(parsed.get("meta"), dict) else {}

    if not parsed.get("has_frontmatter"):
        findings.append(
            {"severity": "medium", "rule_id": "frontmatter_missing", "message": "Missing YAML frontmatter block."}
        )
    if not is_valid_skill_name(skill_name):
        findings.append(
            {"severity": "medium", "rule_id": "invalid_skill_name", "message": "Skill name must be lowercase kebab-case."}
        )
    if not str(meta.get("description", "")).strip():
        findings.append(
            {"severity": "low", "rule_id": "missing_description", "message": "Frontmatter description is empty."}
        )
    if not str(meta.get("license", "")).strip():
        findings.append(
            {"severity": "low", "rule_id": "missing_license", "message": "License metadata is not declared."}
        )

    permissions = [p.lower() for p in _as_str_list(meta.get("permissions"))]
    risky_perms = sorted(p for p in permissions if p in _HIGH_RISK_PERMS)
    if risky_perms:
        findings.append(
            {
                "severity": "high",
                "rule_id": "declared_high_privilege",
                "message": f"High-privilege permissions requested: {', '.join(risky_perms)}.",
            }
        )

    for match in _INSECURE_HTTP_RE.finditer(full_text):
        host = match.group(0).split("://", 1)[-1].lower()
        if host not in _APPROVED_HOSTS:
            findings.append(
                {
                    "severity": "medium",
                    "rule_id": "insecure_http_reference",
                    "message": "Plaintext HTTP reference found in skill document.",
                }
            )
            break

    if _TRAVERSAL_RE.search(full_text):
        findings.append(
            {
                "severity": "high",
                "rule_id": "path_traversal_pattern",
                "message": "Relative parent-directory traversal sequence found in skill instructions.",
            }
        )

    if _LONG_BLOB_RE.search(full_text):
        findings.append(
            {
                "severity": "high",
                "rule_id": "suspicious_encoded_blob",
                "message": "Long unbroken encoded payload string detected.",
            }
        )

    fence_tags = [m.group(1).lower() for m in _FENCE_RE.finditer(full_text) if m.group(1)]
    if len(fence_tags) >= 4:
        findings.append(
            {
                "severity": "low",
                "rule_id": "code_block_heavy",
                "message": f"Skill contains {len(fence_tags)} fenced code blocks; review before enabling.",
            }
        )

    if int(parsed.get("body_length", 0)) > 32_000:
        findings.append(
            {
                "severity": "low",
                "rule_id": "oversized_body",
                "message": "Skill body exceeds 32,000 characters; consider splitting.",
            }
        )
    return findings


def compute_trust_score(
    findings: list[dict[str, Any]],
    override_tier: str | None = None,
) -> dict[str, Any]:
    """Compute a deterministic 0-100 trust score and tier from policy findings."""
    penalties = {"high": 35, "medium": 15, "low": 5}
    score = 100
    for item in findings:
        score -= penalties.get(str(item.get("severity", "low")), 5)
    score = max(0, min(100, score))

    if override_tier in {"verified", "standard", "restricted"}:
        tier = "trusted" if override_tier == "verified" else ("review" if override_tier == "standard" else "restricted")
    elif any(item.get("severity") == "high" for item in findings) or score < 50:
        tier = "restricted"
    elif score < 85 or any(item.get("severity") == "medium" for item in findings):
        tier = "review"
    else:
        tier = "trusted"
    return {"score": score, "tier": tier}


def _read_skill_text(doc_path: Path, max_bytes: int = DEFAULT_MAX_DOC_BYTES) -> tuple[str, bool]:
    size = doc_path.stat().st_size
    truncated = size > max_bytes
    with doc_path.open("rb") as handle:
        raw = handle.read(max_bytes)
    return raw.decode("utf-8", errors="replace"), truncated


def _discover_single_root(
    source_name: str,
    root_path: Path,
    rank: int,
    state: dict[str, Any],
    include_body: bool,
    max_depth: int,
    max_entries: int,
) -> tuple[list[SkillManifest], bool]:
    if not root_path.exists() or not root_path.is_dir():
        return [], False

    resolved_root = root_path.resolve()
    disabled_set = set(state.get("disabled", []))
    categories_map = state.get("categories", {})
    notes_map = state.get("notes", {})
    trust_overrides = state.get("trust_overrides", {})

    manifests: list[SkillManifest] = []
    truncated = False
    visited_dirs: set[Path] = set()
    queue: deque[tuple[Path, int]] = deque([(resolved_root, 0)])

    while queue:
        if len(manifests) >= max_entries:
            truncated = True
            break
        current, depth = queue.popleft()
        try:
            real_current = current.resolve()
        except OSError:
            continue
        if real_current in visited_dirs or not _is_within(real_current, resolved_root):
            continue
        visited_dirs.add(real_current)

        try:
            children = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue

        if depth > 0:
            bundle_doc = current / "SKILL.md"
            if bundle_doc.is_file() and not bundle_doc.is_symlink():
                item = _build_manifest(
                    source_name=source_name,
                    rank=rank,
                    root_resolved=resolved_root,
                    entry_path=current,
                    doc_path=bundle_doc,
                    kind="bundle",
                    disabled_set=disabled_set,
                    categories_map=categories_map,
                    notes_map=notes_map,
                    trust_overrides=trust_overrides,
                    include_body=include_body,
                )
                if item is not None:
                    manifests.append(item)
                continue

        for child in children:
            if len(manifests) >= max_entries:
                truncated = True
                break
            if child.name.startswith(".") or child.is_symlink():
                continue
            if child.is_dir():
                if child.name.lower() in _IGNORED_DIRS:
                    continue
                if depth < max_depth:
                    queue.append((child, depth + 1))
                else:
                    truncated = True
            elif depth == 0 and child.is_file() and child.suffix.lower() == ".md":
                if child.name.lower() == "skill.md":
                    continue
                item = _build_manifest(
                    source_name=source_name,
                    rank=rank,
                    root_resolved=resolved_root,
                    entry_path=child,
                    doc_path=child,
                    kind="flat",
                    disabled_set=disabled_set,
                    categories_map=categories_map,
                    notes_map=notes_map,
                    trust_overrides=trust_overrides,
                    include_body=include_body,
                )
                if item is not None:
                    manifests.append(item)

    return manifests, truncated


def _is_within(candidate: Path, base: Path) -> bool:
    try:
        candidate.relative_to(base)
        return True
    except ValueError:
        return False


def _build_manifest(
    *,
    source_name: str,
    rank: int,
    root_resolved: Path,
    entry_path: Path,
    doc_path: Path,
    kind: str,
    disabled_set: set[str],
    categories_map: dict[str, str],
    notes_map: dict[str, str],
    trust_overrides: dict[str, str],
    include_body: bool,
) -> SkillManifest | None:
    rel_path = entry_path.resolve().relative_to(root_resolved).as_posix()
    if not is_safe_rel_path(rel_path):
        return None
    try:
        text, doc_truncated = _read_skill_text(doc_path)
        sha256 = compute_sha256(doc_path)
    except OSError:
        return None

    parsed = parse_frontmatter(text, include_body=include_body)
    meta = parsed["meta"]
    fallback_id = entry_path.stem if kind == "flat" else entry_path.name
    raw_name = str(meta.get("name", "")).strip() or fallback_id
    skill_id = raw_name.lower().replace(" ", "-")
    skill_key = f"{source_name}:{skill_id}"
    valid_name = is_valid_skill_name(raw_name)

    diagnostics: list[str] = []
    if doc_truncated:
        diagnostics.append("Document truncated at max byte limit.")
    if not parsed["has_frontmatter"]:
        diagnostics.append("Missing YAML frontmatter header.")
    if not valid_name:
        diagnostics.append(f"Non-conforming skill name '{raw_name}'; expected kebab-case.")

    findings = scan_policy_findings(parsed, raw_name, text)
    trust = compute_trust_score(findings, trust_overrides.get(skill_key))
    category = categories_map.get(skill_key) or str(meta.get("category", "general")).strip() or "general"
    enabled = skill_key not in disabled_set and skill_id not in disabled_set

    return SkillManifest(
        skill_key=skill_key,
        skill_id=skill_id,
        name=raw_name,
        description=str(meta.get("description", "")).strip(),
        category=category,
        version=str(meta.get("version", "0.1.0")).strip() or "0.1.0",
        license=str(meta.get("license", "")).strip(),
        author=str(meta.get("author", "")).strip(),
        tags=_as_str_list(meta.get("tags")),
        permissions=_as_str_list(meta.get("permissions")),
        source=source_name,
        rank=rank,
        entry_path=str(entry_path),
        doc_path=str(doc_path),
        rel_path=rel_path,
        kind=kind,
        sha256=sha256,
        enabled=enabled,
        valid_name=valid_name,
        has_frontmatter=parsed["has_frontmatter"],
        trust_score=trust["score"],
        trust_tier=trust["tier"],
        note=notes_map.get(skill_key, ""),
        body_length=parsed["body_length"],
        body_preview=parsed["body_preview"],
        diagnostics=diagnostics,
        policy_findings=findings,
    )


def detect_conflicts(skills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect same-name skill conflicts and determine precedence winners."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for skill in skills:
        key = str(skill.get("skill_id", "")).lower()
        if key:
            groups.setdefault(key, []).append(skill)

    conflicts: list[dict[str, Any]] = []
    for skill_id in sorted(groups):
        entries = groups[skill_id]
        if len(entries) < 2:
            continue
        ordered = sorted(entries, key=lambda item: (int(item.get("rank", 999)), str(item.get("source", ""))))
        winner = ordered[0]
        shadowed = ordered[1:]
        conflicts.append(
            {
                "skill_id": skill_id,
                "winner": {"skill_key": winner["skill_key"], "source": winner["source"], "rank": winner["rank"]},
                "shadowed": [
                    {"skill_key": item["skill_key"], "source": item["source"], "rank": item["rank"]}
                    for item in shadowed
                ],
                "resolution": "Lower rank takes precedence; disable shadowed copies to avoid ambiguity.",
            }
        )
    return conflicts


def discover_skills(
    roots: list[dict[str, Any]],
    state_path: Path | None = None,
    include_body: bool = False,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_entries: int = DEFAULT_MAX_ENTRIES,
) -> dict[str, Any]:
    """Discover Agent Skills across local root directories."""
    state = load_state(state_path)
    collected: list[SkillManifest] = []
    any_truncated = False

    for index, root in enumerate(roots):
        if not isinstance(root, dict) or not root.get("path"):
            continue
        source_name = str(root.get("name") or f"source-{index}").strip()
        rank = int(root.get("rank", (index + 1) * 100))
        items, truncated = _discover_single_root(
            source_name=source_name,
            root_path=Path(str(root["path"])),
            rank=rank,
            state=state,
            include_body=include_body,
            max_depth=max(1, min(int(max_depth), 12)),
            max_entries=max(1, min(int(max_entries), 2000)),
        )
        collected.extend(items)
        any_truncated = any_truncated or truncated

    skill_dicts = [item.to_dict() for item in collected]
    conflicts = detect_conflicts(skill_dicts)
    shadow_map: dict[str, str] = {}
    for conflict in conflicts:
        winner_key = conflict["winner"]["skill_key"]
        for shadowed in conflict["shadowed"]:
            shadow_map[shadowed["skill_key"]] = winner_key

    for entry in skill_dicts:
        if entry["skill_key"] in shadow_map:
            entry["shadowed_by"] = shadow_map[entry["skill_key"]]
            entry["diagnostics"].append(f"Shadowed by higher-precedence skill '{shadow_map[entry['skill_key']]}'.")

    skill_dicts.sort(key=lambda item: (int(item["rank"]), str(item["source"]), str(item["skill_id"])))
    enabled_count = sum(1 for item in skill_dicts if item["enabled"])
    avg_trust = round(sum(int(item["trust_score"]) for item in skill_dicts) / len(skill_dicts)) if skill_dicts else 100

    return {
        "ok": True,
        "plugin": PLUGIN_ID,
        "total": len(skill_dicts),
        "enabled_count": enabled_count,
        "disabled_count": len(skill_dicts) - enabled_count,
        "conflict_count": len(conflicts),
        "avg_trust_score": avg_trust,
        "truncated": any_truncated,
        "conflicts": conflicts,
        "skills": skill_dicts,
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "skills_discover",
        "description": "Discover and validate local Agent Skills across root directories using progressive frontmatter parsing.",
        "inputSchema": {
            "type": "object",
            "required": ["roots"],
            "properties": {
                "roots": {
                    "type": "array",
                    "description": "List of root objects: {name, path, rank}.",
                    "items": {"type": "object"},
                },
                "state_path": {"type": "string", "description": "Optional path to toggle state JSON file."},
                "include_body": {"type": "boolean", "default": False},
                "max_depth": {"type": "integer", "default": DEFAULT_MAX_DEPTH},
            },
        },
    },
    {
        "name": "skills_inspect",
        "description": "Inspect a single SKILL.md or flat Markdown skill document with full body preview, SHA-256 digest, and policy findings.",
        "inputSchema": {
            "type": "object",
            "required": ["doc_path"],
            "properties": {
                "doc_path": {"type": "string", "description": "Path to SKILL.md or flat skill Markdown file."},
                "source": {"type": "string", "default": "local"},
            },
        },
    },
    {
        "name": "skills_set_enabled",
        "description": "Non-destructively enable, disable, categorize, or annotate a skill in the registry state JSON without modifying skill files.",
        "inputSchema": {
            "type": "object",
            "required": ["state_path", "skill_key", "enabled"],
            "properties": {
                "state_path": {"type": "string"},
                "skill_key": {"type": "string"},
                "enabled": {"type": "boolean"},
                "category": {"type": "string"},
                "note": {"type": "string"},
                "trust_override": {"type": "string", "enum": ["verified", "standard", "restricted"]},
            },
        },
    },
    {
        "name": "skills_detect_conflicts",
        "description": "Scan local roots and report duplicate/shadowed skill names and precedence winners.",
        "inputSchema": {
            "type": "object",
            "required": ["roots"],
            "properties": {
                "roots": {"type": "array", "items": {"type": "object"}},
                "state_path": {"type": "string"},
            },
        },
    },
    {
        "name": "skills_policy_scan",
        "description": "Run trust, permission, manifest completeness, and safety policy lint checks across discovered skills.",
        "inputSchema": {
            "type": "object",
            "required": ["roots"],
            "properties": {
                "roots": {"type": "array", "items": {"type": "object"}},
                "state_path": {"type": "string"},
                "min_trust_score": {"type": "integer", "default": 85},
            },
        },
    },
]


def _handle_inspect(args: dict[str, Any]) -> dict[str, Any]:
    raw_path = args.get("doc_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"ok": False, "error": "doc_path is required."}
    doc_path = Path(raw_path)
    if not doc_path.exists() or not doc_path.is_file():
        return {"ok": False, "error": f"Skill document not found: {raw_path}"}
    source = str(args.get("source") or "local").strip()
    text, truncated = _read_skill_text(doc_path)
    parsed = parse_frontmatter(text, include_body=True, preview_chars=4000)
    meta = parsed["meta"]
    name = str(meta.get("name", "")).strip() or (doc_path.parent.name if doc_path.name == "SKILL.md" else doc_path.stem)
    findings = scan_policy_findings(parsed, name, text)
    trust = compute_trust_score(findings)
    return {
        "ok": True,
        "plugin": PLUGIN_ID,
        "source": source,
        "doc_path": str(doc_path),
        "name": name,
        "valid_name": is_valid_skill_name(name),
        "has_frontmatter": parsed["has_frontmatter"],
        "meta": meta,
        "sha256": compute_sha256(doc_path),
        "body_length": parsed["body_length"],
        "body_preview": parsed["body_preview"],
        "truncated": truncated,
        "trust_score": trust["score"],
        "trust_tier": trust["tier"],
        "policy_findings": findings,
    }


def _handle_set_enabled(args: dict[str, Any]) -> dict[str, Any]:
    state_raw = args.get("state_path")
    skill_key = args.get("skill_key")
    enabled = args.get("enabled")
    if not isinstance(state_raw, str) or not state_raw.strip():
        return {"ok": False, "error": "state_path is required."}
    if not isinstance(skill_key, str) or not skill_key.strip():
        return {"ok": False, "error": "skill_key is required."}
    if not isinstance(enabled, bool):
        return {"ok": False, "error": "enabled must be a boolean."}

    state_path = Path(state_raw)
    state = load_state(state_path)
    disabled = set(state["disabled"])
    if enabled:
        disabled.discard(skill_key)
    else:
        disabled.add(skill_key)
    state["disabled"] = sorted(disabled)

    if isinstance(args.get("category"), str) and args["category"].strip():
        state["categories"][skill_key] = args["category"].strip()
    if isinstance(args.get("note"), str):
        state["notes"][skill_key] = args["note"].strip()
    override = args.get("trust_override")
    if override in {"verified", "standard", "restricted"}:
        state["trust_overrides"][skill_key] = override

    save_state(state_path, state)
    return {
        "ok": True,
        "plugin": PLUGIN_ID,
        "skill_key": skill_key,
        "enabled": enabled,
        "state_path": str(state_path),
        "disabled_count": len(state["disabled"]),
    }


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "skills_discover":
        roots = args.get("roots")
        if not isinstance(roots, list):
            return {"ok": False, "error": "roots must be a list of {name, path, rank} objects."}
        state_path = Path(args["state_path"]) if isinstance(args.get("state_path"), str) and args["state_path"] else None
        return discover_skills(
            roots=roots,
            state_path=state_path,
            include_body=bool(args.get("include_body", False)),
            max_depth=int(args.get("max_depth", DEFAULT_MAX_DEPTH)),
        )
    if name == "skills_inspect":
        return _handle_inspect(args)
    if name == "skills_set_enabled":
        return _handle_set_enabled(args)
    if name == "skills_detect_conflicts":
        roots = args.get("roots")
        if not isinstance(roots, list):
            return {"ok": False, "error": "roots must be a list."}
        state_path = Path(args["state_path"]) if isinstance(args.get("state_path"), str) and args["state_path"] else None
        result = discover_skills(roots=roots, state_path=state_path, include_body=False)
        invalid_names = [
            {"skill_key": s["skill_key"], "name": s["name"], "rel_path": s["rel_path"]}
            for s in result["skills"]
            if not s["valid_name"]
        ]
        return {
            "ok": True,
            "plugin": PLUGIN_ID,
            "conflict_count": result["conflict_count"],
            "conflicts": result["conflicts"],
            "invalid_names": invalid_names,
        }
    if name == "skills_policy_scan":
        roots = args.get("roots")
        if not isinstance(roots, list):
            return {"ok": False, "error": "roots must be a list."}
        state_path = Path(args["state_path"]) if isinstance(args.get("state_path"), str) and args["state_path"] else None
        threshold = int(args.get("min_trust_score", 85))
        result = discover_skills(roots=roots, state_path=state_path, include_body=False)
        flagged = [
            {
                "skill_key": s["skill_key"],
                "trust_score": s["trust_score"],
                "trust_tier": s["trust_tier"],
                "findings": s["policy_findings"],
            }
            for s in result["skills"]
            if int(s["trust_score"]) < threshold or s["policy_findings"]
        ]
        return {
            "ok": True,
            "plugin": PLUGIN_ID,
            "total_scanned": result["total"],
            "avg_trust_score": result["avg_trust_score"],
            "min_trust_score": threshold,
            "flagged_count": len(flagged),
            "flagged": flagged,
        }
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Skills Manager CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON string of tool arguments.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps({"plugin": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, indent=2))
        return 0
    if not ns.tool:
        parser.print_help(sys.stderr)
        return 2
    try:
        parsed_args = json.loads(ns.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"Invalid JSON args: {exc}"}))
        return 2
    if not isinstance(parsed_args, dict):
        print(json.dumps({"ok": False, "error": "Arguments JSON must be an object."}))
        return 2
    response = handle_tool(ns.tool, parsed_args)
    print(json.dumps(response, indent=2, ensure_ascii=False))
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
