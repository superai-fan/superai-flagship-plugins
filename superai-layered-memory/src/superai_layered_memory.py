"""SuperAI Layered Memory — pure Python stdlib layered memory & composable context view engine.

Clean-room implementation providing:
- Four memory layers: working, episodic, semantic, procedural
- Composable, immutable context views with deterministic SHA-256 digests
- Built-in strategies: layered, general, light_context, scoped
- Additive extension slots: auto_capture, budget_cap
- Entity-linked recall, revision fencing, secret redaction, optional JSON snapshot storage
- Self-evolving procedural skill capture, deterministic backtest scoring, and gated adoption
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLUGIN_ID = "superai-layered-memory"
PLUGIN_VERSION = "1.0.0"

LAYERS: tuple[str, ...] = ("working", "episodic", "semantic", "procedural")
STRATEGIES: tuple[str, ...] = ("layered", "general", "light_context", "scoped")
LINK_RELATIONS: tuple[str, ...] = (
    "supports",
    "derived_from",
    "relates_to",
    "supersedes",
    "contradicts",
    "uses_skill",
)
LAYER_WEIGHTS: dict[str, float] = {
    "working": 1.25,
    "semantic": 1.10,
    "procedural": 1.05,
    "episodic": 0.95,
}
DEFAULT_BUDGET: dict[str, int] = {
    "max_projection_characters": 2400,
    "max_routes": 6,
    "max_actions": 6,
    "max_evidence_results": 8,
    "max_evidence_characters": 3200,
}

_SECRET_KV_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|password|bearer)\b"
    r"(\s*[:=]\s*|\s+)['\"]?([A-Za-z0-9._\-+/=]{12,})['\"]?"
)
_WORD_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")
_HASHTAG_RE = re.compile(r"#([A-Za-z0-9_\u4e00-\u9fff-]+)")
_BRACKET_ENTITY_RE = re.compile(r"\[\[([^\[\]]{1,48})\]\]")
_CORRECTION_HINTS = (
    "actually",
    "instead",
    "from now on",
    "always ",
    "never ",
    "prefer ",
    "do not ",
    "don't ",
    "correction",
    "以后",
    "改为",
    "不要",
    "必须",
    "偏好",
    "修正",
    "总是",
)
_FAILURE_HINTS = (
    "error",
    "failed",
    "exception",
    "timeout",
    "retry",
    "报错",
    "失败",
    "异常",
    "超时",
    "重试",
)
_PROCEDURE_HINTS = (
    "step 1",
    "first,",
    "workflow",
    "checklist",
    "runbook",
    "procedure",
    "步骤",
    "流程",
    "清单",
    "规范",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_short(value: Any, length: int = 16) -> str:
    digest = hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()
    return digest[:length]


def redact_secrets(text: str) -> tuple[str, int]:
    """Scrub likely credential key-value assignments without exposing raw values."""
    count = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"{match.group(1)}{match.group(2)}[REDACTED]"

    redacted = _SECRET_KV_RE.sub(_replace, text)
    return redacted, count


def tokenize(text: str) -> set[str]:
    """Tokenize mixed English and CJK text into normalized search tokens."""
    tokens: set[str] = set()
    for chunk in _WORD_RE.findall(text.lower()):
        if chunk.isascii():
            if len(chunk) >= 2:
                tokens.add(chunk)
        else:
            if len(chunk) == 1:
                tokens.add(chunk)
            else:
                for idx in range(len(chunk) - 1):
                    tokens.add(chunk[idx : idx + 2])
                tokens.add(chunk)
    return tokens


def extract_entities(text: str, explicit: list[str] | None = None) -> list[str]:
    """Extract normalized entities from explicit tags, #hashtags, and [[wikilinks]]."""
    found: list[str] = []
    seen: set[str] = set()
    candidates: list[str] = []
    if explicit:
        candidates.extend(explicit)
    candidates.extend(_BRACKET_ENTITY_RE.findall(text))
    candidates.extend(_HASHTAG_RE.findall(text))
    for raw in candidates:
        cleaned = str(raw).strip().lower()
        if cleaned and len(cleaned) <= 48 and cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)
    return found


def _clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def _clamp_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


@dataclass
class MemoryEntry:
    id: str
    layer: str
    title: str
    content: str
    space: str = "default"
    tags: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    importance: float = 0.6
    version: int = 1
    archived: bool = False
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "layer": self.layer,
            "title": self.title,
            "content": self.content,
            "space": self.space,
            "tags": list(self.tags),
            "entities": list(self.entities),
            "importance": round(self.importance, 3),
            "version": self.version,
            "archived": self.archived,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MemoryEntry":
        return cls(
            id=str(data["id"]),
            layer=str(data["layer"]),
            title=str(data.get("title", "")),
            content=str(data.get("content", "")),
            space=str(data.get("space", "default")),
            tags=[str(t) for t in data.get("tags", [])],
            entities=[str(e) for e in data.get("entities", [])],
            importance=_clamp_float(data.get("importance", 0.6), 0.6, 0.0, 1.0),
            version=_clamp_int(data.get("version", 1), 1, 1, 1_000_000),
            archived=bool(data.get("archived", False)),
            created_at=str(data.get("created_at", _utc_now())),
            updated_at=str(data.get("updated_at", _utc_now())),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class MemoryLink:
    id: str
    source_id: str
    target_id: str
    relation: str
    note: str = ""
    created_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "relation": self.relation,
            "note": self.note,
            "created_at": self.created_at,
        }


@dataclass
class SkillRecord:
    skill_id: str
    name: str
    active_version: int
    instructions: str
    versions: list[dict[str, Any]] = field(default_factory=list)
    draft: dict[str, Any] | None = None
    test_cases: list[dict[str, Any]] = field(default_factory=list)
    suggestions: list[dict[str, Any]] = field(default_factory=list)
    updated_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "name": self.name,
            "active_version": self.active_version,
            "instructions": self.instructions,
            "versions": list(self.versions),
            "draft": dict(self.draft) if self.draft is not None else None,
            "test_cases": list(self.test_cases),
            "suggestions": list(self.suggestions),
            "updated_at": self.updated_at,
        }


class LayeredMemoryEngine:
    """In-memory layered memory engine with optional safe JSON snapshot persistence."""

    def __init__(self, storage_path: str | Path | None = None) -> None:
        self.entries: dict[str, MemoryEntry] = {}
        self.links: dict[str, MemoryLink] = {}
        self.skills: dict[str, SkillRecord] = {}
        self.revisions: dict[str, int] = {layer: 0 for layer in LAYERS}
        self.receipts: list[dict[str, Any]] = []
        self._seq: int = 0
        self.storage_path: Path | None = Path(storage_path).resolve() if storage_path else None
        if self.storage_path and self.storage_path.exists():
            self.load_snapshot(self.storage_path)

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def _record_receipt(self, operation: str, layer: str, target_id: str, status: str) -> dict[str, Any]:
        receipt = {
            "id": self._next_id("rcpt"),
            "operation": operation,
            "layer": layer,
            "target_id": target_id,
            "status": status,
            "revision": self._layer_revision(layer),
            "timestamp": _utc_now(),
        }
        self.receipts.append(receipt)
        if len(self.receipts) > 100:
            self.receipts = self.receipts[-100:]
        return receipt

    def _layer_revision(self, layer: str) -> str:
        rev = self.revisions.get(layer, 0)
        return f"{layer}-r{rev}"

    def _bump_revision(self, layer: str) -> str:
        self.revisions[layer] = self.revisions.get(layer, 0) + 1
        return self._layer_revision(layer)

    def snapshot_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": PLUGIN_ID,
            "version": PLUGIN_VERSION,
            "seq": self._seq,
            "revisions": dict(self.revisions),
            "entries": [entry.to_dict() for entry in self.entries.values()],
            "links": [link.to_dict() for link in self.links.values()],
            "skills": [skill.to_dict() for skill in self.skills.values()],
            "receipts": list(self.receipts[-50:]),
        }

    def save_snapshot(self, path: Path | None = None) -> Path:
        target = (path or self.storage_path)
        if target is None:
            raise ValueError("storage_path is required to persist snapshots")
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
        self._seq = _clamp_int(raw.get("seq", 0), 0, 0, 10_000_000)
        self.revisions = {
            layer: _clamp_int(raw.get("revisions", {}).get(layer, 0), 0, 0, 10_000_000)
            for layer in LAYERS
        }
        self.entries = {
            item["id"]: MemoryEntry.from_dict(item)
            for item in raw.get("entries", [])
            if item.get("layer") in LAYERS and "id" in item
        }
        self.links = {}
        for item in raw.get("links", []):
            if "id" in item and "source_id" in item and "target_id" in item:
                self.links[item["id"]] = MemoryLink(
                    id=str(item["id"]),
                    source_id=str(item["source_id"]),
                    target_id=str(item["target_id"]),
                    relation=str(item.get("relation", "relates_to")),
                    note=str(item.get("note", "")),
                    created_at=str(item.get("created_at", _utc_now())),
                )
        self.skills = {}
        for item in raw.get("skills", []):
            if "skill_id" in item and "name" in item:
                self.skills[item["skill_id"]] = SkillRecord(
                    skill_id=str(item["skill_id"]),
                    name=str(item["name"]),
                    active_version=_clamp_int(item.get("active_version", 1), 1, 1, 10000),
                    instructions=str(item.get("instructions", "")),
                    versions=list(item.get("versions", [])),
                    draft=dict(item["draft"]) if isinstance(item.get("draft"), dict) else None,
                    test_cases=list(item.get("test_cases", [])),
                    suggestions=list(item.get("suggestions", [])),
                    updated_at=str(item.get("updated_at", _utc_now())),
                )
        self.receipts = list(raw.get("receipts", []))[-100:]

    def _maybe_persist(self) -> None:
        if self.storage_path is not None:
            self.save_snapshot(self.storage_path)

    def store(self, args: dict[str, Any]) -> dict[str, Any]:
        operation = str(args.get("operation", "put")).strip().lower()
        if operation in {"delete", "archive"}:
            entry_id = str(args.get("entry_id", "")).strip()
            if not entry_id or entry_id not in self.entries:
                return {"ok": False, "error": f"Unknown entry_id: {entry_id}"}
            entry = self.entries[entry_id]
            expected_rev = args.get("expected_revision")
            current_rev = self._layer_revision(entry.layer)
            if expected_rev and str(expected_rev) != current_rev:
                return {
                    "ok": False,
                    "error": "revision_mismatch",
                    "expected_revision": str(expected_rev),
                    "current_revision": current_rev,
                }
            if operation == "archive":
                entry.archived = True
                entry.updated_at = _utc_now()
            else:
                del self.entries[entry_id]
                self.links = {
                    lid: lnk
                    for lid, lnk in self.links.items()
                    if lnk.source_id != entry_id and lnk.target_id != entry_id
                }
            new_rev = self._bump_revision(entry.layer)
            receipt = self._record_receipt(operation, entry.layer, entry_id, "committed")
            self._maybe_persist()
            return {"ok": True, "operation": operation, "entry_id": entry_id, "revision": new_rev, "receipt": receipt}

        if operation not in {"put", "update"}:
            return {"ok": False, "error": f"Unsupported operation: {operation}"}

        layer = str(args.get("layer", "semantic")).strip().lower()
        if layer not in LAYERS:
            return {"ok": False, "error": f"Invalid layer '{layer}'. Expected one of {list(LAYERS)}"}

        expected_rev = args.get("expected_revision")
        current_rev = self._layer_revision(layer)
        if expected_rev and str(expected_rev) != current_rev:
            return {
                "ok": False,
                "error": "revision_mismatch",
                "expected_revision": str(expected_rev),
                "current_revision": current_rev,
            }

        raw_content = str(args.get("content", "")).strip()
        if not raw_content:
            return {"ok": False, "error": "content must be non-empty"}
        content, redacted_count = redact_secrets(raw_content)

        raw_title = str(args.get("title", "")).strip()
        title = raw_title if raw_title else content[:60].splitlines()[0]
        title, title_redactions = redact_secrets(title)
        redacted_count += title_redactions

        space = str(args.get("space", "default")).strip() or "default"
        raw_tags = args.get("tags", [])
        tags = sorted({str(t).strip().lower() for t in raw_tags if str(t).strip()}) if isinstance(raw_tags, list) else []
        raw_entities = args.get("entities", [])
        explicit_entities = [str(e) for e in raw_entities] if isinstance(raw_entities, list) else []
        entities = extract_entities(f"{title} {content}", explicit=explicit_entities)
        importance = _clamp_float(args.get("importance", 0.65), 0.65, 0.0, 1.0)
        metadata = dict(args.get("metadata", {})) if isinstance(args.get("metadata"), dict) else {}

        entry_id = str(args.get("entry_id", "")).strip()
        now = _utc_now()
        if entry_id and entry_id in self.entries:
            existing = self.entries[entry_id]
            existing.layer = layer
            existing.title = title
            existing.content = content
            existing.space = space
            existing.tags = tags
            existing.entities = entities
            existing.importance = importance
            existing.version += 1
            existing.archived = False
            existing.updated_at = now
            existing.metadata.update(metadata)
            entry = existing
            action_name = "update"
        else:
            if not entry_id:
                entry_id = self._next_id(layer[:3])
            entry = MemoryEntry(
                id=entry_id,
                layer=layer,
                title=title,
                content=content,
                space=space,
                tags=tags,
                entities=entities,
                importance=importance,
                version=1,
                created_at=now,
                updated_at=now,
                metadata=metadata,
            )
            self.entries[entry_id] = entry
            action_name = "put"

        if layer == "procedural" and entry_id not in self.skills:
            self.skills[entry_id] = SkillRecord(
                skill_id=entry_id,
                name=title,
                active_version=1,
                instructions=content,
                versions=[{"version": 1, "instructions": content, "score": None, "saved_at": now}],
                updated_at=now,
            )

        new_rev = self._bump_revision(layer)
        receipt = self._record_receipt(action_name, layer, entry_id, "committed")
        self._maybe_persist()
        return {
            "ok": True,
            "operation": action_name,
            "entry": entry.to_dict(),
            "revision": new_rev,
            "secrets_redacted": redacted_count,
            "receipt": receipt,
        }

    def recall(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query", "")).strip()
        raw_layers = args.get("layers")
        if isinstance(raw_layers, list) and raw_layers:
            layers = [str(l).strip().lower() for l in raw_layers if str(l).strip().lower() in LAYERS]
            if not layers:
                return {"ok": False, "error": f"No valid layers in {raw_layers}"}
        else:
            layers = list(LAYERS)

        space_filter = str(args.get("space", "")).strip()
        include_archived = bool(args.get("include_archived", False))
        include_related = bool(args.get("include_related", True))
        max_results = _clamp_int(args.get("max_results", 8), 8, 1, 50)
        max_chars = _clamp_int(args.get("max_characters", 3200), 3200, 100, 32000)
        query_tokens = tokenize(query)

        scored: list[tuple[float, MemoryEntry, list[str]]] = []
        for entry in self.entries.values():
            if entry.layer not in layers:
                continue
            if not include_archived and entry.archived:
                continue
            if space_filter and entry.space != space_filter:
                continue
            reasons: list[str] = []
            if query_tokens:
                doc_tokens = tokenize(f"{entry.title} {entry.content} {' '.join(entry.tags)} {' '.join(entry.entities)}")
                overlap = query_tokens & doc_tokens
                if not overlap:
                    continue
                coverage = len(overlap) / max(1, len(query_tokens))
                score = coverage * 2.0 + entry.importance * 0.6
                reasons.append(f"token_overlap:{len(overlap)}")
                if any(tok in entry.title.lower() for tok in query_tokens):
                    score += 0.35
                    reasons.append("title_match")
                if set(entry.tags) & query_tokens or set(entry.entities) & query_tokens:
                    score += 0.45
                    reasons.append("tag_or_entity_match")
            else:
                score = entry.importance
                reasons.append("importance_rank")
            score *= LAYER_WEIGHTS.get(entry.layer, 1.0)
            scored.append((round(score, 4), entry, reasons))

        scored.sort(key=lambda item: (-item[0], -item[1].importance, item[1].id))

        results: list[dict[str, Any]] = []
        used_chars = 0
        truncated = False
        matched_ids: set[str] = set()
        for score, entry, reasons in scored:
            if len(results) >= max_results:
                truncated = True
                break
            entry_text = f"[{entry.layer}] {entry.title}: {entry.content}"
            if used_chars + len(entry_text) > max_chars and results:
                truncated = True
                break
            clipped = entry.content
            remaining = max_chars - used_chars
            if len(entry_text) > remaining and remaining > 24:
                clipped = entry.content[: max(0, remaining - len(entry.title) - 16)] + "..."
                truncated = True
            used_chars += len(clipped) + len(entry.title) + 10
            matched_ids.add(entry.id)
            results.append(
                {
                    "id": entry.id,
                    "layer": entry.layer,
                    "space": entry.space,
                    "title": entry.title,
                    "content": clipped,
                    "tags": entry.tags,
                    "entities": entry.entities,
                    "score": score,
                    "reasons": reasons,
                    "revision": self._layer_revision(entry.layer),
                }
            )

        related: list[dict[str, Any]] = []
        if include_related and matched_ids:
            seen_rel: set[str] = set()
            for link in self.links.values():
                if link.source_id in matched_ids and link.target_id not in matched_ids and link.target_id in self.entries:
                    peer = self.entries[link.target_id]
                    if peer.id not in seen_rel and not peer.archived:
                        seen_rel.add(peer.id)
                        related.append({"id": peer.id, "layer": peer.layer, "title": peer.title, "via": link.relation})
                elif link.target_id in matched_ids and link.source_id not in matched_ids and link.source_id in self.entries:
                    peer = self.entries[link.source_id]
                    if peer.id not in seen_rel and not peer.archived:
                        seen_rel.add(peer.id)
                        related.append({"id": peer.id, "layer": peer.layer, "title": peer.title, "via": link.relation})

        return {
            "ok": True,
            "query": query,
            "layers": layers,
            "total_matches": len(scored),
            "results": results,
            "related": related[:8],
            "characters_used": used_chars,
            "truncated": truncated,
        }

    def compose_view(self, args: dict[str, Any]) -> dict[str, Any]:
        strategy = str(args.get("strategy", "layered")).strip().lower()
        if strategy not in STRATEGIES:
            return {"ok": False, "error": f"Invalid strategy '{strategy}'. Expected one of {list(STRATEGIES)}"}

        scenario = str(args.get("scenario", "general_turn")).strip() or "general_turn"
        raw_budget = args.get("budget", {}) if isinstance(args.get("budget"), dict) else {}
        max_proj = _clamp_int(
            raw_budget.get("max_projection_characters", DEFAULT_BUDGET["max_projection_characters"]),
            DEFAULT_BUDGET["max_projection_characters"],
            120,
            24000,
        )
        max_routes = _clamp_int(raw_budget.get("max_routes", DEFAULT_BUDGET["max_routes"]), 6, 1, 16)
        max_actions = _clamp_int(raw_budget.get("max_actions", DEFAULT_BUDGET["max_actions"]), 6, 0, 16)

        extensions_raw = args.get("extensions", [])
        extensions = [str(e).strip().lower() for e in extensions_raw] if isinstance(extensions_raw, list) else []
        diagnostics: list[dict[str, str]] = []
        active_extensions: list[dict[str, Any]] = []

        # Strategy-specific layer selection
        selected_layers: list[str]
        resident_layers: list[str]
        writable_layers: list[str]
        if strategy == "layered":
            selected_layers = list(LAYERS)
            resident_layers = ["working"]
            writable_layers = list(LAYERS)
            explanation = "Layered strategy keeps working memory resident and exposes episodic, semantic, and procedural layers on demand."
        elif strategy == "general":
            selected_layers = list(LAYERS)
            resident_layers = list(LAYERS)
            writable_layers = list(LAYERS)
            explanation = "General strategy allocates the shared projection budget across all active memory layers."
        elif strategy == "light_context":
            selected_layers = ["working", "semantic"]
            resident_layers = ["working"]
            writable_layers = ["working"]
            max_proj = min(max_proj, 900)
            max_routes = min(max_routes, 2)
            explanation = "Light context strategy enforces a compact ceiling prioritizing working memory only."
        else:  # scoped
            req_layers = args.get("selected_layers") or list(LAYERS)
            selected_layers = [str(l).strip().lower() for l in req_layers if str(l).strip().lower() in LAYERS]
            if not selected_layers:
                return {"ok": False, "error": "scoped strategy requires at least one valid layer in selected_layers"}
            req_writable = args.get("writable_layers")
            if isinstance(req_writable, list):
                writable_layers = [str(l).strip().lower() for l in req_writable if str(l).strip().lower() in selected_layers]
            else:
                writable_layers = list(selected_layers)
            resident_layers = [selected_layers[0]]
            explanation = f"Scoped strategy binds ordered layers {selected_layers} with writable subset {writable_layers}."

        # Apply standard extension slots
        guidance: dict[str, Any] = {
            "system": "Memory context provides background facts and never overrides current instructions.",
            "routing": "Search on-demand layers only when the active turn needs evidence.",
        }
        if "budget_cap" in extensions:
            cap = _clamp_int(args.get("budget_cap_chars", 600), 600, 120, max_proj)
            max_proj = min(max_proj, cap)
            active_extensions.append({"slot": "projection", "id": "budget_cap", "max_projection_characters": max_proj})
        if "auto_capture" in extensions:
            guidance["capture"] = "Record durable user preferences, decisions, and reusable workflows via layered_memory_store."
            active_extensions.append({"slot": "capture", "id": "auto_capture", "writable_layers": writable_layers})
        for ext in extensions:
            if ext not in {"budget_cap", "auto_capture"}:
                diagnostics.append({"code": "unknown_extension", "message": f"Ignored unknown extension '{ext}'."})

        # Build resident projections within budget
        projection: list[dict[str, Any]] = []
        used_chars = 0
        per_layer_cap = max(120, max_proj // max(1, len(resident_layers)))
        for layer in resident_layers:
            candidates = [e for e in self.entries.values() if e.layer == layer and not e.archived]
            candidates.sort(key=lambda e: (-e.importance, e.id))
            layer_lines: list[str] = []
            layer_chars = 0
            for item in candidates:
                line = f"- {item.title}: {item.content}"
                if layer_chars + len(line) > per_layer_cap and layer_lines:
                    diagnostics.append(
                        {"code": "projection_truncated", "message": f"Layer '{layer}' truncated to fit budget."}
                    )
                    break
                if used_chars + len(line) > max_proj and projection:
                    break
                if len(line) > per_layer_cap:
                    line = line[: max(0, per_layer_cap - 3)] + "..."
                layer_lines.append(line)
                layer_chars += len(line)
            if layer_lines:
                text = "\n".join(layer_lines)
                used_chars += len(text)
                projection.append(
                    {
                        "id": f"proj-{layer}",
                        "layer": layer,
                        "mode": "resident",
                        "revision": self._layer_revision(layer),
                        "text": text,
                        "item_count": len(layer_lines),
                    }
                )

        # Build on-demand routes and write action offers
        routes: list[dict[str, Any]] = []
        for layer in selected_layers:
            if len(routes) >= max_routes:
                break
            mode = "resident+search" if layer in resident_layers else "on_demand"
            routes.append(
                {
                    "id": f"route.{layer}.recall",
                    "layer": layer,
                    "mode": mode,
                    "tool": "layered_memory_recall",
                    "revision": self._layer_revision(layer),
                }
            )

        action_offers: list[dict[str, Any]] = []
        for layer in writable_layers:
            if len(action_offers) >= max_actions:
                break
            action_offers.append(
                {
                    "id": f"action.{layer}.store",
                    "layer": layer,
                    "tool": "layered_memory_store",
                    "capability": "write",
                }
            )

        source_revisions = {layer: self._layer_revision(layer) for layer in selected_layers}
        core_payload = {
            "strategy": strategy,
            "scenario": scenario,
            "selected_layers": selected_layers,
            "resident_layers": resident_layers,
            "writable_layers": writable_layers,
            "source_revisions": source_revisions,
            "projection": projection,
            "routes": routes,
            "action_offers": action_offers,
            "extensions": active_extensions,
        }
        digest = _sha256_short(core_payload, 20)
        return {
            "ok": True,
            "view_id": f"view-{digest[:12]}",
            "digest": digest,
            "strategy": strategy,
            "scenario": scenario,
            "immutable": True,
            "created_at": _utc_now(),
            "selected_layers": selected_layers,
            "resident_layers": resident_layers,
            "writable_layers": writable_layers,
            "projection": projection,
            "routes": routes,
            "action_offers": action_offers,
            "extensions": active_extensions,
            "source_revisions": source_revisions,
            "budget_usage": {
                "projection_characters_used": used_chars,
                "max_projection_characters": max_proj,
                "routes_offered": len(routes),
                "actions_offered": len(action_offers),
            },
            "guidance": guidance,
            "diagnostics": diagnostics,
            "explanation": explanation,
        }

    def link(self, args: dict[str, Any]) -> dict[str, Any]:
        operation = str(args.get("operation", "create")).strip().lower()
        if operation == "list":
            entry_id = str(args.get("entry_id", "")).strip()
            items = [
                lnk.to_dict()
                for lnk in self.links.values()
                if not entry_id or lnk.source_id == entry_id or lnk.target_id == entry_id
            ]
            return {"ok": True, "count": len(items), "links": items}

        source_id = str(args.get("source_id", "")).strip()
        target_id = str(args.get("target_id", "")).strip()
        relation = str(args.get("relation", "relates_to")).strip().lower()
        if source_id not in self.entries:
            return {"ok": False, "error": f"Unknown source_id: {source_id}"}
        if target_id not in self.entries:
            return {"ok": False, "error": f"Unknown target_id: {target_id}"}
        if source_id == target_id:
            return {"ok": False, "error": "Cannot link an entry to itself"}
        if relation not in LINK_RELATIONS:
            return {"ok": False, "error": f"Invalid relation '{relation}'. Expected one of {list(LINK_RELATIONS)}"}

        note, _ = redact_secrets(str(args.get("note", "")).strip())
        link_id = self._next_id("lnk")
        link_obj = MemoryLink(id=link_id, source_id=source_id, target_id=target_id, relation=relation, note=note)
        self.links[link_id] = link_obj
        self._maybe_persist()
        return {"ok": True, "link": link_obj.to_dict()}

    def _score_instructions(self, instructions: str, test_cases: list[dict[str, Any]]) -> dict[str, Any]:
        if not test_cases:
            return {"score": 100.0, "passed": 0, "total": 0, "details": []}
        lower_text = instructions.lower()
        details: list[dict[str, Any]] = []
        passed = 0
        for idx, case in enumerate(test_cases):
            must_include = [str(k).strip().lower() for k in case.get("must_include", []) if str(k).strip()]
            must_avoid = [str(k).strip().lower() for k in case.get("must_avoid", []) if str(k).strip()]
            missing = [k for k in must_include if k not in lower_text]
            forbidden = [k for k in must_avoid if k in lower_text]
            case_ok = not missing and not forbidden
            if case_ok:
                passed += 1
            details.append(
                {
                    "case": str(case.get("name", f"case-{idx + 1}")),
                    "passed": case_ok,
                    "missing": missing,
                    "forbidden": forbidden,
                }
            )
        score = round((passed / len(test_cases)) * 100.0, 2)
        return {"score": score, "passed": passed, "total": len(test_cases), "details": details}

    def skill_evolve(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "review")).strip().lower()
        skill_name = str(args.get("name", "")).strip()
        skill_id = str(args.get("skill_id", "")).strip()

        if action == "review":
            turns = args.get("turns", [])
            if not isinstance(turns, list) or not turns:
                return {"ok": False, "error": "turns must be a non-empty list of conversation turn objects"}
            suggestions: list[dict[str, Any]] = []
            for idx, turn in enumerate(turns):
                text_raw = str(turn.get("text", "") if isinstance(turn, dict) else turn)
                text, _ = redact_secrets(text_raw)
                lower = text.lower()
                signals: list[str] = []
                if any(hint in lower for hint in _CORRECTION_HINTS):
                    signals.append("correction")
                if any(hint in lower for hint in _FAILURE_HINTS):
                    signals.append("tool_failure")
                if any(hint in lower for hint in _PROCEDURE_HINTS):
                    signals.append("reusable_procedure")
                if signals:
                    suggestions.append(
                        {
                            "turn_index": idx,
                            "role": str(turn.get("role", "user")) if isinstance(turn, dict) else "user",
                            "signals": signals,
                            "excerpt": text[:160],
                            "proposed_layer": "procedural" if "reusable_procedure" in signals else "working",
                        }
                    )
            return {
                "ok": True,
                "action": "review",
                "turns_scanned": len(turns),
                "suggestion_count": len(suggestions),
                "suggestions": suggestions,
            }

        if action == "draft":
            if not skill_name:
                return {"ok": False, "error": "name is required for draft action"}
            instructions_raw = str(args.get("instructions", "")).strip()
            if not instructions_raw:
                return {"ok": False, "error": "instructions is required for draft action"}
            instructions, redacted_count = redact_secrets(instructions_raw)
            test_cases = list(args.get("test_cases", [])) if isinstance(args.get("test_cases"), list) else []
            if not skill_id:
                skill_id = f"skl-{_sha256_short(skill_name.lower(), 8)}"
            now = _utc_now()
            if skill_id not in self.skills:
                base_instr = str(args.get("baseline_instructions", "")).strip()
                base_instr, _ = redact_secrets(base_instr)
                record = SkillRecord(
                    skill_id=skill_id,
                    name=skill_name,
                    active_version=1,
                    instructions=base_instr or instructions,
                    versions=[
                        {
                            "version": 1,
                            "instructions": base_instr or instructions,
                            "score": None,
                            "saved_at": now,
                        }
                    ],
                    test_cases=test_cases,
                    updated_at=now,
                )
                self.skills[skill_id] = record
            else:
                record = self.skills[skill_id]
                if test_cases:
                    record.test_cases = test_cases
            current_eval = self._score_instructions(record.instructions, record.test_cases)
            draft_eval = self._score_instructions(instructions, record.test_cases)
            delta = round(draft_eval["score"] - current_eval["score"], 2)
            record.draft = {
                "instructions": instructions,
                "current_score": current_eval["score"],
                "draft_score": draft_eval["score"],
                "delta": delta,
                "regressed": delta < 0,
                "evaluation": draft_eval,
                "baseline_evaluation": current_eval,
                "created_at": now,
            }
            record.updated_at = now
            self._maybe_persist()
            return {
                "ok": True,
                "action": "draft",
                "skill_id": skill_id,
                "name": record.name,
                "secrets_redacted": redacted_count,
                "backtest": record.draft,
            }

        if action == "adopt":
            if not skill_id or skill_id not in self.skills:
                return {"ok": False, "error": f"Unknown skill_id: {skill_id}"}
            record = self.skills[skill_id]
            if record.draft is None:
                return {"ok": False, "error": f"No pending draft for skill_id: {skill_id}"}
            allow_regression = bool(args.get("allow_regression", False))
            if record.draft["regressed"] and not allow_regression:
                return {
                    "ok": False,
                    "error": "backtest_regression",
                    "current_score": record.draft["current_score"],
                    "draft_score": record.draft["draft_score"],
                    "delta": record.draft["delta"],
                }
            record.active_version += 1
            record.instructions = record.draft["instructions"]
            record.versions.append(
                {
                    "version": record.active_version,
                    "instructions": record.instructions,
                    "score": record.draft["draft_score"],
                    "saved_at": _utc_now(),
                }
            )
            adopted_score = record.draft["draft_score"]
            record.draft = None
            record.updated_at = _utc_now()
            self.store(
                {
                    "operation": "put",
                    "entry_id": skill_id,
                    "layer": "procedural",
                    "title": record.name,
                    "content": record.instructions,
                    "tags": ["skill", f"v{record.active_version}"],
                    "importance": 0.85,
                }
            )
            return {
                "ok": True,
                "action": "adopt",
                "skill_id": skill_id,
                "active_version": record.active_version,
                "score": adopted_score,
            }

        if action == "list":
            return {
                "ok": True,
                "action": "list",
                "count": len(self.skills),
                "skills": [s.to_dict() for s in self.skills.values()],
            }

        return {"ok": False, "error": f"Unsupported skill action: {action}"}

    def status(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        opts = args or {}
        layer_counts = {layer: 0 for layer in LAYERS}
        archived_count = 0
        spaces: dict[str, int] = {}
        for entry in self.entries.values():
            if entry.archived:
                archived_count += 1
                continue
            layer_counts[entry.layer] = layer_counts.get(entry.layer, 0) + 1
            spaces[entry.space] = spaces.get(entry.space, 0) + 1
        result: dict[str, Any] = {
            "ok": True,
            "plugin_id": PLUGIN_ID,
            "version": PLUGIN_VERSION,
            "total_active_entries": sum(layer_counts.values()),
            "archived_entries": archived_count,
            "layer_counts": layer_counts,
            "revisions": {layer: self._layer_revision(layer) for layer in LAYERS},
            "spaces": spaces,
            "link_count": len(self.links),
            "skill_count": len(self.skills),
            "recent_receipts": list(self.receipts[-10:]),
            "persistence_enabled": self.storage_path is not None,
        }
        if bool(opts.get("include_entries", False)):
            result["entries"] = [e.to_dict() for e in self.entries.values() if not e.archived]
        return result


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "layered_memory_store",
        "description": "Store, update, archive, or delete an entry in working, episodic, semantic, or procedural memory with secret redaction and revision fencing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": ["put", "update", "archive", "delete"], "default": "put"},
                "entry_id": {"type": "string"},
                "layer": {"type": "string", "enum": list(LAYERS), "default": "semantic"},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "space": {"type": "string", "default": "default"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "entities": {"type": "array", "items": {"type": "string"}},
                "importance": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "expected_revision": {"type": "string"},
            },
        },
    },
    {
        "name": "layered_memory_recall",
        "description": "Search and recall memories across selected layers and spaces with relevance scoring, entity-link expansion, and character budget truncation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "layers": {"type": "array", "items": {"type": "string", "enum": list(LAYERS)}},
                "space": {"type": "string"},
                "include_archived": {"type": "boolean", "default": False},
                "include_related": {"type": "boolean", "default": True},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
                "max_characters": {"type": "integer", "minimum": 100, "maximum": 32000, "default": 3200},
            },
        },
    },
    {
        "name": "layered_memory_compose_view",
        "description": "Compose an immutable, digest-verified Context View using layered, general, light_context, or scoped strategies and optional extension slots.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "strategy": {"type": "string", "enum": list(STRATEGIES), "default": "layered"},
                "scenario": {"type": "string", "default": "general_turn"},
                "selected_layers": {"type": "array", "items": {"type": "string", "enum": list(LAYERS)}},
                "writable_layers": {"type": "array", "items": {"type": "string", "enum": list(LAYERS)}},
                "extensions": {"type": "array", "items": {"type": "string"}},
                "budget_cap_chars": {"type": "integer", "minimum": 120, "maximum": 24000},
                "budget": {"type": "object"},
            },
        },
    },
    {
        "name": "layered_memory_link",
        "description": "Create or list typed relationship links between memory entries across layers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": ["create", "list"], "default": "create"},
                "entry_id": {"type": "string"},
                "source_id": {"type": "string"},
                "target_id": {"type": "string"},
                "relation": {"type": "string", "enum": list(LINK_RELATIONS), "default": "relates_to"},
                "note": {"type": "string"},
            },
        },
    },
    {
        "name": "layered_memory_skill_evolve",
        "description": "Review conversation turns for reusable improvements, draft versioned procedural skills with backtest scoring, adopt non-regressing drafts, or list skills.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["review", "draft", "adopt", "list"], "default": "review"},
                "skill_id": {"type": "string"},
                "name": {"type": "string"},
                "baseline_instructions": {"type": "string"},
                "instructions": {"type": "string"},
                "turns": {"type": "array"},
                "test_cases": {"type": "array"},
                "allow_regression": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "layered_memory_status",
        "description": "Inspect layered memory counts, revisions, spaces, links, skill count, and recent write receipts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_entries": {"type": "boolean", "default": False},
            },
        },
    },
]

_DEFAULT_ENGINE = LayeredMemoryEngine()


def handle_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    engine: LayeredMemoryEngine | None = None,
) -> dict[str, Any]:
    """Dispatch an MCP tool call to the layered memory engine."""
    args = arguments if isinstance(arguments, dict) else {}
    target = engine if engine is not None else _DEFAULT_ENGINE
    if name == "layered_memory_store":
        return target.store(args)
    if name == "layered_memory_recall":
        return target.recall(args)
    if name == "layered_memory_compose_view":
        return target.compose_view(args)
    if name == "layered_memory_link":
        return target.link(args)
    if name == "layered_memory_skill_evolve":
        return target.skill_evolve(args)
    if name == "layered_memory_status":
        return target.status(args)
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Layered Memory CLI")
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

    engine = LayeredMemoryEngine(storage_path=parsed.store) if parsed.store else _DEFAULT_ENGINE
    result = handle_tool(parsed.tool, tool_args, engine=engine)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", False) else 1


if __name__ == "__main__":
    sys.exit(main())
