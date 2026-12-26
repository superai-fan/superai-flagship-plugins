"""SuperAI Cognitive Memory — pure stdlib deterministic cognitive graph engine.

Provides layered long-term memory with Markdown node serialization, typed directed
edges, layered write gates with anti-self-certification, verification state tracking
and dependency doubt propagation, knowledge flywheel consolidation, recursive
reflection with second-order information gap dynamics, and budget-packed BM25 + RRF
recall. Zero third-party dependencies and zero network access.
"""

from __future__ import annotations

import argparse
from collections import Counter, deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

PLUGIN_ID = "superai-cognitive-memory"
PLUGIN_VERSION = "1.0.0"

LAYER_TIERS: dict[str, int] = {
    "contextual": 0,
    "goals": 0,
    "unresolved": 0,
    "rejected": 0,
    "knowledge": 1,
    "structural": 2,
    "self": 3,
    "anchor": 3,
}

REQUIRED_REVIEWERS: dict[int, tuple[str, ...]] = {
    0: (),
    1: ("reflect",),
    2: ("reflect", "verify"),
    3: ("reflect", "verify", "human"),
}

PROTECTED_LAYERS: frozenset[str] = frozenset({"self", "anchor"})
VERIFICATION_STATES: tuple[str, ...] = ("unverified", "verified", "doubted", "rechecking", "expired")
RECALL_STATES: tuple[str, ...] = ("ACCEPT", "DEFER", "REJECT", "BLINDSPOT")
EDGE_RELATIONS: frozenset[str] = frozenset(
    {"depends_on", "derives", "supports", "contradicts", "refines", "supersedes", "relates_to"}
)
GATE_MODES: frozenset[str] = frozenset({"off", "warn", "enforce"})

_NODE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")

_GAP_OVERCONFIDENT = 0.15
_GAP_UNDERCONFIDENT = -0.15
_D2_EMOTION_THRESHOLD = 0.05
_MIN_CALIBRATION_SAMPLES = 5


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_node_id(node_id: str) -> str:
    cleaned = str(node_id or "").strip()
    if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned:
        raise ValueError(f"Invalid node_id: {node_id!r}")
    if not _NODE_ID_RE.match(cleaned):
        raise ValueError(f"node_id must match {_NODE_ID_RE.pattern}: {node_id!r}")
    return cleaned


def _tokenize(text: str) -> list[str]:
    """Bilingual tokenizer emitting lowercased ASCII terms and CJK bigrams/unigrams."""
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(str(text or "")):
        if _CJK_RE.search(raw):
            if len(raw) == 1:
                tokens.append(raw)
            else:
                for i in range(len(raw) - 1):
                    tokens.append(raw[i : i + 2])
                if len(raw) <= 4:
                    tokens.extend(list(raw))
        else:
            tokens.append(raw.lower())
    return tokens


def _estimate_tokens(text: str) -> int:
    """Deterministic lightweight token estimate without external tokenizers."""
    s = str(text or "")
    cjk_count = len(_CJK_RE.findall(s))
    other_len = max(0, len(s) - cjk_count)
    return max(1, cjk_count + math.ceil(other_len / 4)) if s.strip() else 0


def _parse_iso_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        raw = f"{raw}T00:00:00+00:00"
    elif raw.endswith("Z"):
        raw = f"{raw[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _norm_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip() for p in value.replace(";", ",").split(",")]
        return [p for p in parts if p]
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            s = str(item).strip()
            if s and s not in out:
                out.append(s)
        return out
    return [str(value).strip()] if str(value).strip() else []


def _grounding_ratio(candidate_phrases: list[str], source_text: str) -> float:
    """Measure fraction of candidate phrases/tokens grounded verbatim in source text."""
    source_norm = " ".join(str(source_text or "").lower().split())
    if not source_norm:
        return 0.0
    source_tokens = set(_tokenize(source_norm))
    if not candidate_phrases:
        return 0.0
    scores: list[float] = []
    for phrase in candidate_phrases:
        p = str(phrase).strip().lower()
        if not p:
            continue
        if p in source_norm:
            scores.append(1.0)
            continue
        ptoks = _tokenize(p)
        if not ptoks:
            continue
        overlap = sum(1 for tok in ptoks if tok in source_tokens) / len(ptoks)
        scores.append(overlap)
    return round(sum(scores) / len(scores), 4) if scores else 0.0


def evaluate_write_gate(
    layer: str,
    author: str = "agent",
    reviewers: list[str] | tuple[str, ...] | None = None,
    mode: str = "enforce",
    available_channels: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Deterministically adjudicate whether a write to `layer` is allowed."""
    layer_norm = str(layer or "contextual").strip().lower()
    if layer_norm not in LAYER_TIERS:
        return {
            "decision": "deny",
            "code": "E_UNKNOWN_LAYER",
            "tier": None,
            "required_reviewers": [],
            "missing_reviewers": [],
            "self_certified": False,
            "reason": f"Unknown memory layer: {layer_norm!r}",
        }
    mode_norm = str(mode or "enforce").strip().lower()
    if mode_norm not in GATE_MODES:
        mode_norm = "enforce"
    tier = LAYER_TIERS[layer_norm]
    required = list(REQUIRED_REVIEWERS[tier])
    rev_list = [r.strip().lower() for r in (reviewers or []) if str(r).strip()]
    author_norm = str(author or "agent").strip().lower()
    channels = [c.strip().lower() for c in (available_channels if available_channels is not None else ["reflect", "verify"]) if str(c).strip()]

    self_certified = bool(author_norm and author_norm in rev_list)
    if self_certified:
        decision = "warn" if mode_norm == "warn" else ("allow" if mode_norm == "off" else "deny")
        return {
            "decision": decision,
            "code": "E_SELF_CERTIFY",
            "tier": tier,
            "required_reviewers": required,
            "missing_reviewers": [],
            "self_certified": True,
            "reason": "Author cannot self-certify a memory write.",
        }

    if mode_norm == "off" or tier == 0:
        return {
            "decision": "allow",
            "code": "OK",
            "tier": tier,
            "required_reviewers": required,
            "missing_reviewers": [],
            "self_certified": False,
            "reason": "Gate off or tier-0 layer permits direct write.",
        }

    if not channels:
        decision = "warn" if mode_norm == "warn" else "deny"
        return {
            "decision": decision,
            "code": "E_NO_REVIEW_CHANNEL",
            "tier": tier,
            "required_reviewers": required,
            "missing_reviewers": required,
            "self_certified": False,
            "reason": "No review channels declared; only tier-0 layers allow direct write.",
        }

    missing = [req for req in required if req not in rev_list]
    if missing:
        decision = "warn" if mode_norm == "warn" else "deny"
        return {
            "decision": decision,
            "code": "E_REVIEW_REQUIRED",
            "tier": tier,
            "required_reviewers": required,
            "missing_reviewers": missing,
            "self_certified": False,
            "reason": f"Layer {layer_norm!r} (tier {tier}) requires reviewers: {', '.join(missing)}.",
        }

    return {
        "decision": "allow",
        "code": "OK",
        "tier": tier,
        "required_reviewers": required,
        "missing_reviewers": [],
        "self_certified": False,
        "reason": "All required reviewer checks satisfied.",
    }


@dataclass
class MemoryNode:
    node_id: str
    title: str
    layer: str = "contextual"
    content: str = ""
    effective_condition: str = ""
    non_applicable_condition: str = ""
    sub_functions: list[str] = field(default_factory=list)
    execution_steps: list[str] = field(default_factory=list)
    verification_method: str = ""
    tags: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    derived_from: list[str] = field(default_factory=list)
    source: str = ""
    verification_state: str = "unverified"
    verification_basis: str = ""
    effective_from: str | None = None
    effective_until: str | None = None
    author: str = "agent"
    reviewers: list[str] = field(default_factory=list)
    protected: bool = False
    version: int = 1
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)
    content_hash: str = ""

    def compute_hash(self) -> str:
        payload = json.dumps(
            {
                "node_id": self.node_id,
                "title": self.title,
                "layer": self.layer,
                "content": self.content,
                "effective_condition": self.effective_condition,
                "non_applicable_condition": self.non_applicable_condition,
                "sub_functions": self.sub_functions,
                "execution_steps": self.execution_steps,
                "verification_method": self.verification_method,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def searchable_text(self) -> str:
        parts = [
            self.title,
            self.title,
            self.effective_condition,
            " ".join(self.tags),
            " ".join(self.sub_functions),
            " ".join(self.execution_steps),
            self.verification_method,
            self.content,
        ]
        return "\n".join(p for p in parts if p)


@dataclass
class MemoryEdge:
    source_id: str
    target_id: str
    relation: str = "relates_to"
    weight: float = 1.0
    note: str = ""
    created_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def render_markdown_node(node: MemoryNode) -> str:
    """Serialize a MemoryNode as a human-readable Markdown cognitive card."""
    fm = {
        "node_id": node.node_id,
        "title": node.title,
        "layer": node.layer,
        "verification_state": node.verification_state,
        "verification_basis": node.verification_basis,
        "protected": node.protected,
        "version": node.version,
        "author": node.author,
        "reviewers": node.reviewers,
        "tags": node.tags,
        "depends_on": node.depends_on,
        "derived_from": node.derived_from,
        "source": node.source,
        "effective_from": node.effective_from,
        "effective_until": node.effective_until,
        "created_at": node.created_at,
        "updated_at": node.updated_at,
        "content_hash": node.content_hash or node.compute_hash(),
    }
    lines = ["---"]
    for key, val in fm.items():
        lines.append(f"{key}: {json.dumps(val, ensure_ascii=False)}")
    lines.extend(
        [
            "---",
            f"# {node.title}",
            "",
            "## Effective Condition",
            node.effective_condition or "(unspecified)",
            "",
            "## Sub-functions",
            "\n".join(f"- {s}" for s in node.sub_functions) if node.sub_functions else "- (none)",
            "",
            "## Execution",
            "\n".join(f"- {s}" for s in node.execution_steps) if node.execution_steps else "- (none)",
            "",
            "## Verification Method",
            node.verification_method or "(unspecified)",
            "",
            "## Non-applicable Condition",
            node.non_applicable_condition or "(none)",
            "",
            "## Body",
            node.content,
            "",
        ]
    )
    return "\n".join(lines)


def parse_markdown_node(markdown_text: str) -> MemoryNode:
    """Parse a Markdown cognitive card produced by render_markdown_node."""
    text = str(markdown_text or "").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        raise ValueError("Markdown node missing frontmatter header.")
    end_idx = text.find("\n---\n", 4)
    if end_idx == -1:
        raise ValueError("Markdown node frontmatter is not terminated.")
    fm_block = text[4:end_idx]
    body_block = text[end_idx + 5 :]
    meta: dict[str, Any] = {}
    for line in fm_block.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip()
        try:
            meta[k] = json.loads(v)
        except json.JSONDecodeError:
            meta[k] = v

    sections: dict[str, list[str]] = {}
    current = "_preamble"
    sections[current] = []
    for line in body_block.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        else:
            sections.setdefault(current, []).append(line)

    def _sec_text(name: str, placeholder: str) -> str:
        raw = "\n".join(sections.get(name, [])).strip()
        return "" if raw == placeholder else raw

    def _sec_list(name: str) -> list[str]:
        items: list[str] = []
        for ln in sections.get(name, []):
            stripped = ln.strip()
            if stripped.startswith("- "):
                val = stripped[2:].strip()
                if val and val != "(none)":
                    items.append(val)
        return items

    node = MemoryNode(
        node_id=_validate_node_id(meta.get("node_id", "")),
        title=str(meta.get("title", "")).strip() or str(meta.get("node_id", "")),
        layer=str(meta.get("layer", "contextual")),
        content=_sec_text("Body", ""),
        effective_condition=_sec_text("Effective Condition", "(unspecified)"),
        non_applicable_condition=_sec_text("Non-applicable Condition", "(none)"),
        sub_functions=_sec_list("Sub-functions"),
        execution_steps=_sec_list("Execution"),
        verification_method=_sec_text("Verification Method", "(unspecified)"),
        tags=_norm_str_list(meta.get("tags")),
        depends_on=_norm_str_list(meta.get("depends_on")),
        derived_from=_norm_str_list(meta.get("derived_from")),
        source=str(meta.get("source", "")),
        verification_state=str(meta.get("verification_state", "unverified")),
        verification_basis=str(meta.get("verification_basis", "")),
        effective_from=meta.get("effective_from"),
        effective_until=meta.get("effective_until"),
        author=str(meta.get("author", "agent")),
        reviewers=_norm_str_list(meta.get("reviewers")),
        protected=bool(meta.get("protected", False)),
        version=int(meta.get("version", 1)),
        created_at=str(meta.get("created_at", _utc_now())),
        updated_at=str(meta.get("updated_at", _utc_now())),
        content_hash=str(meta.get("content_hash", "")),
    )
    if not node.content_hash:
        node.content_hash = node.compute_hash()
    return node


class CognitiveMemoryGraph:
    """In-memory or directory-backed Markdown cognitive memory graph."""

    def __init__(self, store_dir: str | Path | None = None) -> None:
        self.nodes: dict[str, MemoryNode] = {}
        self.edges: list[MemoryEdge] = []
        self.reflection_trace: list[dict[str, Any]] = []
        self.audit_log: list[dict[str, Any]] = []
        self.store_dir: Path | None = Path(store_dir).resolve() if store_dir else None
        if self.store_dir:
            self.store_dir.mkdir(parents=True, exist_ok=True)
            self._load_store()

    def _safe_node_path(self, node_id: str) -> Path:
        if not self.store_dir:
            raise RuntimeError("store_dir is not configured.")
        safe_id = _validate_node_id(node_id)
        candidate = (self.store_dir / f"{safe_id}.md").resolve()
        if candidate.parent != self.store_dir:
            raise ValueError(f"Path traversal blocked for node_id: {node_id!r}")
        return candidate

    def _load_store(self) -> None:
        if not self.store_dir:
            return
        for md_path in sorted(self.store_dir.glob("*.md")):
            try:
                node = parse_markdown_node(md_path.read_text(encoding="utf-8"))
                self.nodes[node.node_id] = node
            except (OSError, ValueError):
                continue
        edges_path = self.store_dir / "_edges.json"
        if edges_path.exists():
            try:
                raw_edges = json.loads(edges_path.read_text(encoding="utf-8"))
                if isinstance(raw_edges, list):
                    self.edges = [
                        MemoryEdge(**{k: e[k] for k in ("source_id", "target_id", "relation", "weight", "note", "created_at") if k in e})
                        for e in raw_edges
                        if isinstance(e, dict) and "source_id" in e and "target_id" in e
                    ]
            except (OSError, json.JSONDecodeError, TypeError):
                self.edges = []
        trace_path = self.store_dir / "_reflection_trace.jsonl"
        if trace_path.exists():
            try:
                for line in trace_path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        self.reflection_trace.append(json.loads(line))
            except (OSError, json.JSONDecodeError):
                pass

    def _persist_node(self, node: MemoryNode) -> None:
        if not self.store_dir:
            return
        self._safe_node_path(node.node_id).write_text(render_markdown_node(node), encoding="utf-8")

    def _persist_edges(self) -> None:
        if not self.store_dir:
            return
        (self.store_dir / "_edges.json").write_text(
            json.dumps([e.to_dict() for e in self.edges], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _record_trace(self, entry: dict[str, Any]) -> None:
        self.reflection_trace.append(entry)
        if self.store_dir:
            trace_path = self.store_dir / "_reflection_trace.jsonl"
            with trace_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _log_audit(self, action: str, node_id: str, detail: dict[str, Any]) -> None:
        self.audit_log.append({"ts": _utc_now(), "action": action, "node_id": node_id, "detail": detail})

    def write_node(
        self,
        *,
        node_id: str,
        title: str,
        content: str,
        layer: str = "contextual",
        effective_condition: str = "",
        non_applicable_condition: str = "",
        sub_functions: list[str] | str | None = None,
        execution_steps: list[str] | str | None = None,
        verification_method: str = "",
        tags: list[str] | str | None = None,
        depends_on: list[str] | str | None = None,
        derived_from: list[str] | str | None = None,
        source: str = "",
        verification_state: str = "unverified",
        verification_basis: str = "",
        effective_from: str | None = None,
        effective_until: str | None = None,
        author: str = "agent",
        reviewers: list[str] | str | None = None,
        gate_mode: str = "enforce",
        available_channels: list[str] | None = None,
        protected: bool = False,
        propagate_on_update: bool = True,
    ) -> dict[str, Any]:
        safe_id = _validate_node_id(node_id)
        layer_norm = str(layer or "contextual").strip().lower()
        ver_state = str(verification_state or "unverified").strip().lower()
        if ver_state not in VERIFICATION_STATES:
            return {"ok": False, "code": "E_INVALID_VERIFICATION_STATE", "error": f"Invalid verification_state: {ver_state!r}"}

        rev_list = _norm_str_list(reviewers)
        verdict = evaluate_write_gate(
            layer=layer_norm,
            author=author,
            reviewers=rev_list,
            mode=gate_mode,
            available_channels=available_channels,
        )
        if verdict["decision"] == "deny":
            self._log_audit("write_denied", safe_id, verdict)
            return {"ok": False, "code": verdict["code"], "gate": verdict, "error": verdict["reason"]}

        existing = self.nodes.get(safe_id)
        now = _utc_now()
        is_protected = bool(protected or layer_norm in PROTECTED_LAYERS or (existing and existing.protected))
        node = MemoryNode(
            node_id=safe_id,
            title=str(title or safe_id).strip(),
            layer=layer_norm,
            content=str(content or "").strip(),
            effective_condition=str(effective_condition or "").strip(),
            non_applicable_condition=str(non_applicable_condition or "").strip(),
            sub_functions=_norm_str_list(sub_functions),
            execution_steps=_norm_str_list(execution_steps),
            verification_method=str(verification_method or "").strip(),
            tags=_norm_str_list(tags),
            depends_on=_norm_str_list(depends_on),
            derived_from=_norm_str_list(derived_from),
            source=str(source or "").strip(),
            verification_state=ver_state,
            verification_basis=str(verification_basis or "").strip(),
            effective_from=effective_from,
            effective_until=effective_until,
            author=str(author or "agent").strip(),
            reviewers=rev_list,
            protected=is_protected,
            version=(existing.version + 1) if existing else 1,
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        node.content_hash = node.compute_hash()
        self.nodes[safe_id] = node
        self._persist_node(node)

        for dep_id in node.depends_on:
            if dep_id != safe_id and not any(e.source_id == safe_id and e.target_id == dep_id and e.relation == "depends_on" for e in self.edges):
                self.edges.append(MemoryEdge(source_id=safe_id, target_id=dep_id, relation="depends_on", note="auto-linked from frontmatter"))
        self._persist_edges()

        doubted_ids: list[str] = []
        if existing and existing.content_hash != node.content_hash and propagate_on_update:
            doubted_ids = self.propagate_doubts(safe_id)

        self._log_audit("write_committed", safe_id, {"version": node.version, "layer": layer_norm, "gate": verdict["decision"], "doubted": doubted_ids})
        return {
            "ok": True,
            "committed": True,
            "node_id": safe_id,
            "version": node.version,
            "content_hash": node.content_hash,
            "gate": verdict,
            "doubted_dependents": doubted_ids,
            "markdown_preview": render_markdown_node(node)[:400],
        }

    def link_nodes(
        self,
        source_id: str,
        target_id: str,
        relation: str = "relates_to",
        weight: float = 1.0,
        note: str = "",
    ) -> dict[str, Any]:
        src = _validate_node_id(source_id)
        dst = _validate_node_id(target_id)
        rel = str(relation or "relates_to").strip().lower()
        if rel not in EDGE_RELATIONS:
            return {"ok": False, "code": "E_INVALID_RELATION", "error": f"Unknown relation: {rel!r}"}
        if src not in self.nodes or dst not in self.nodes:
            return {"ok": False, "code": "E_NODE_NOT_FOUND", "error": f"Both nodes must exist ({src!r}, {dst!r})."}
        if src == dst:
            return {"ok": False, "code": "E_SELF_EDGE", "error": "Self-referencing edges are not allowed."}
        w = max(0.0, min(1.0, float(weight)))
        for existing in self.edges:
            if existing.source_id == src and existing.target_id == dst and existing.relation == rel:
                existing.weight = w
                existing.note = str(note or existing.note)
                self._persist_edges()
                return {"ok": True, "edge": existing.to_dict(), "updated": True}
        edge = MemoryEdge(source_id=src, target_id=dst, relation=rel, weight=w, note=str(note or ""))
        self.edges.append(edge)
        if rel == "depends_on" and dst not in self.nodes[src].depends_on:
            self.nodes[src].depends_on.append(dst)
            self._persist_node(self.nodes[src])
        self._persist_edges()
        self._log_audit("link_created", src, {"target_id": dst, "relation": rel})
        return {"ok": True, "edge": edge.to_dict(), "updated": False}

    def set_verification_state(self, node_id: str, new_state: str, reason: str = "", propagate: bool = True) -> dict[str, Any]:
        safe_id = _validate_node_id(node_id)
        node = self.nodes.get(safe_id)
        if not node:
            return {"ok": False, "code": "E_NODE_NOT_FOUND", "error": f"Node not found: {safe_id!r}"}
        state_norm = str(new_state or "").strip().lower()
        if state_norm not in VERIFICATION_STATES:
            return {"ok": False, "code": "E_INVALID_VERIFICATION_STATE", "error": f"Invalid state: {state_norm!r}"}
        old_state = node.verification_state
        node.verification_state = state_norm
        node.updated_at = _utc_now()
        self._persist_node(node)
        doubted: list[str] = []
        if propagate and state_norm in ("doubted", "expired"):
            doubted = self.propagate_doubts(safe_id)
        self._log_audit("verification_transition", safe_id, {"from": old_state, "to": state_norm, "reason": reason, "doubted": doubted})
        return {"ok": True, "node_id": safe_id, "from": old_state, "to": state_norm, "doubted_dependents": doubted}

    def propagate_doubts(self, root_id: str, max_depth: int = 6) -> list[str]:
        """Cycle-safe BFS marking downstream nodes that depend on root_id as doubted."""
        safe_root = _validate_node_id(root_id)
        reverse_deps: dict[str, list[str]] = {}
        for nid, node in self.nodes.items():
            for dep in node.depends_on:
                reverse_deps.setdefault(dep, []).append(nid)
        for edge in self.edges:
            if edge.relation == "depends_on":
                reverse_deps.setdefault(edge.target_id, []).append(edge.source_id)

        visited: set[str] = {safe_root}
        queue: deque[tuple[str, int]] = deque([(safe_root, 0)])
        marked: list[str] = []
        while queue:
            current, depth = queue.popleft()
            if depth >= max_depth:
                continue
            for dependent in reverse_deps.get(current, []):
                if dependent in visited:
                    continue
                visited.add(dependent)
                dep_node = self.nodes.get(dependent)
                if dep_node and dep_node.verification_state != "expired":
                    if dep_node.verification_state != "doubted":
                        dep_node.verification_state = "doubted"
                        dep_node.updated_at = _utc_now()
                        self._persist_node(dep_node)
                    marked.append(dependent)
                queue.append((dependent, depth + 1))
        return marked

    def forget_node(self, node_id: str, confirm: bool = False, reason: str = "") -> dict[str, Any]:
        safe_id = _validate_node_id(node_id)
        node = self.nodes.get(safe_id)
        if not node:
            return {"ok": False, "code": "E_NODE_NOT_FOUND", "error": f"Node not found: {safe_id!r}"}
        if node.protected or node.layer in PROTECTED_LAYERS:
            return {"ok": False, "code": "E_PROTECTED", "error": f"Node {safe_id!r} in layer {node.layer!r} is protected."}
        if not confirm:
            return {"ok": False, "code": "E_CONFIRM_REQUIRED", "error": "Explicit confirm=True is required to forget a node."}
        del self.nodes[safe_id]
        self.edges = [e for e in self.edges if e.source_id != safe_id and e.target_id != safe_id]
        if self.store_dir:
            p = self._safe_node_path(safe_id)
            if p.exists():
                p.unlink()
            self._persist_edges()
        self._log_audit("forget", safe_id, {"reason": reason})
        return {"ok": True, "forgotten": safe_id, "reason": reason}

    def recall(
        self,
        query: str,
        *,
        budget_tokens: int = 800,
        top_k: int = 8,
        layers: list[str] | None = None,
        as_of: str | None = None,
        include_identity: bool = False,
        record_trace: bool = True,
    ) -> dict[str, Any]:
        """Condition-aware BM25 + RRF recall with temporal checks and budget packing."""
        q_tokens = _tokenize(query)
        q_set = set(q_tokens)
        layer_filter = {str(x).strip().lower() for x in layers} if layers else None
        as_of_dt = _parse_iso_ts(as_of) if as_of else None

        candidates: list[MemoryNode] = []
        for node in self.nodes.values():
            if layer_filter and node.layer not in layer_filter:
                continue
            if not layer_filter and not include_identity and node.layer in PROTECTED_LAYERS:
                continue
            candidates.append(node)

        if not candidates or not q_tokens:
            if record_trace:
                self._record_trace({"ts": _utc_now(), "query": query, "gap": 1.0, "recall_state": "BLINDSPOT", "expected_conf": 0.5, "verified_hit": False})
            return {
                "ok": True,
                "query": query,
                "recall_state": "BLINDSPOT",
                "blindspot_recorded": record_trace,
                "pack": [],
                "tokens_used": 0,
                "budget_tokens": budget_tokens,
                "total_candidates": len(candidates),
            }

        doc_tokens = {n.node_id: _tokenize(n.searchable_text()) for n in candidates}
        avgdl = sum(len(t) for t in doc_tokens.values()) / max(1, len(doc_tokens))
        df: Counter[str] = Counter()
        for toks in doc_tokens.values():
            for tok in set(toks):
                df[tok] += 1

        bm25_scores: dict[str, float] = {}
        tag_scores: dict[str, float] = {}
        n_docs = len(candidates)
        k1, b = 1.5, 0.75
        for node in candidates:
            toks = doc_tokens[node.node_id]
            tf = Counter(toks)
            dl = len(toks)
            score = 0.0
            for term in q_set:
                if tf[term] == 0:
                    continue
                idf = math.log(1.0 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
                denom = tf[term] + k1 * (1.0 - b + b * dl / max(1.0, avgdl))
                score += idf * (tf[term] * (k1 + 1.0)) / denom
            bm25_scores[node.node_id] = score
            tag_toks = set(_tokenize(" ".join(node.tags + [node.effective_condition])))
            tag_scores[node.node_id] = len(q_set & tag_toks) / max(1, len(q_set))

        bm25_ranked = [nid for nid, sc in sorted(bm25_scores.items(), key=lambda x: x[1], reverse=True) if sc > 0]
        tag_ranked = [nid for nid, sc in sorted(tag_scores.items(), key=lambda x: x[1], reverse=True) if sc > 0]
        rrf_scores: dict[str, float] = {}
        for rank, nid in enumerate(bm25_ranked, start=1):
            rrf_scores[nid] = rrf_scores.get(nid, 0.0) + 1.0 / (60.0 + rank)
        for rank, nid in enumerate(tag_ranked, start=1):
            rrf_scores[nid] = rrf_scores.get(nid, 0.0) + 1.0 / (60.0 + rank)

        pack: list[dict[str, Any]] = []
        tokens_used = 0
        accepted_count = 0
        for nid, rrf in sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)[: max(1, top_k)]:
            node = self.nodes[nid]
            state = "ACCEPT"
            reason: str | None = None

            neg_toks = set(_tokenize(node.non_applicable_condition))
            pos_toks = set(_tokenize(node.effective_condition))
            neg_hit = len(q_set & neg_toks) / max(1, len(neg_toks)) if neg_toks else 0.0
            pos_hit = len(q_set & pos_toks) / max(1, len(pos_toks)) if pos_toks else 0.0
            if neg_hit >= 0.5 and neg_hit > pos_hit:
                state = "REJECT"
                reason = "matched_non_applicable_condition"

            if state == "ACCEPT" and as_of_dt:
                dt_from = _parse_iso_ts(node.effective_from)
                dt_until = _parse_iso_ts(node.effective_until)
                if dt_from and as_of_dt < dt_from:
                    state = "DEFER"
                    reason = "not_yet_effective"
                elif dt_until and as_of_dt > dt_until:
                    state = "REJECT"
                    reason = "expired_effective_window"

            item_tokens = _estimate_tokens(node.content) + _estimate_tokens(node.title)
            truncated = False
            content_out = node.content
            if state == "ACCEPT":
                if tokens_used + item_tokens > budget_tokens:
                    remaining = max(0, budget_tokens - tokens_used)
                    if remaining < 20:
                        continue
                    char_budget = remaining * 3
                    content_out = node.content[:char_budget] + "..."
                    item_tokens = _estimate_tokens(content_out) + _estimate_tokens(node.title)
                    truncated = True
                tokens_used += item_tokens
                accepted_count += 1

            pack.append(
                {
                    "node_id": nid,
                    "title": node.title,
                    "layer": node.layer,
                    "score": round(rrf, 6),
                    "bm25": round(bm25_scores.get(nid, 0.0), 4),
                    "state": state,
                    "reason": reason,
                    "tokens": item_tokens,
                    "truncated": truncated,
                    "content": content_out,
                    "metadata": {
                        "verification_state": node.verification_state,
                        "verification_basis": node.verification_basis or None,
                        "derived_from": node.derived_from,
                        "source": node.source or None,
                        "effective_condition": node.effective_condition or None,
                        "non_applicable_condition": node.non_applicable_condition or None,
                    },
                    "provenance": {
                        "bm25_rank": (bm25_ranked.index(nid) + 1) if nid in bm25_ranked else None,
                        "tag_rank": (tag_ranked.index(nid) + 1) if nid in tag_ranked else None,
                    },
                }
            )

        recall_state = "ACCEPT" if accepted_count > 0 else "BLINDSPOT"
        top_score = max(bm25_scores.values(), default=0.0)
        gap = 0.0 if accepted_count > 0 and top_score >= 1.2 else (0.35 if accepted_count > 0 else 1.0)
        verified_hit = any(p["state"] == "ACCEPT" and p["metadata"]["verification_state"] == "verified" for p in pack)
        if record_trace:
            self._record_trace(
                {
                    "ts": _utc_now(),
                    "query": query,
                    "gap": round(gap, 4),
                    "recall_state": recall_state,
                    "expected_conf": round(min(0.95, 0.3 + top_score * 0.25), 4) if accepted_count > 0 else 0.2,
                    "verified_hit": verified_hit,
                }
            )
        return {
            "ok": True,
            "query": query,
            "recall_state": recall_state,
            "blindspot_recorded": recall_state == "BLINDSPOT" and record_trace,
            "pack": pack,
            "tokens_used": tokens_used,
            "budget_tokens": budget_tokens,
            "total_candidates": len(candidates),
        }

    def flywheel_consolidate(
        self,
        candidates: list[dict[str, Any]] | None = None,
        *,
        apply: bool = False,
        min_grounding: float = 0.5,
        reviewers: list[str] | None = None,
        author: str = "flywheel-worker",
        gate_mode: str = "enforce",
    ) -> dict[str, Any]:
        """Deterministically validate candidate knowledge cards and optionally promote them."""
        items = candidates if candidates is not None else [
            {
                "node_id": f"km-{n.node_id}",
                "title": n.title,
                "source_text": n.content,
                "content": n.content,
                "effective_condition": n.effective_condition,
                "non_applicable_condition": n.non_applicable_condition,
                "verification_method": n.verification_method or "grounding-check",
                "tags": n.tags,
                "derived_from": [n.node_id],
            }
            for n in self.nodes.values()
            if n.layer == "contextual"
        ]

        results: list[dict[str, Any]] = []
        promoted_ids: list[str] = []
        counts = Counter()

        for raw in items:
            cid = str(raw.get("node_id") or "").strip()
            source_text = str(raw.get("source_text") or raw.get("content") or "")
            eff = str(raw.get("effective_condition") or "").strip()
            neg = str(raw.get("non_applicable_condition") or "").strip()
            phrases = [p for p in (eff, neg) if p]
            grounding = _grounding_ratio(phrases, source_text)

            eff_toks = set(_tokenize(eff))
            neg_toks = set(_tokenize(neg))
            overlap = len(eff_toks & neg_toks) / max(1, len(eff_toks | neg_toks)) if (eff_toks and neg_toks) else 0.0

            if not eff:
                verdict, reason = "DEFER", "missing_effective_condition"
            elif not neg:
                verdict, reason = "REJECT", "missing_non_applicable_condition"
            elif overlap >= 0.6:
                verdict, reason = "REJECT", "contradictory_conditions"
            elif grounding < min_grounding:
                verdict, reason = "REJECT", f"insufficient_grounding:{grounding:.2f}<{min_grounding:.2f}"
            else:
                verdict, reason = "ACCEPT", "grounded_and_separated"

            counts[verdict] += 1
            entry: dict[str, Any] = {
                "node_id": cid,
                "verdict": verdict,
                "reason": reason,
                "grounding_score": grounding,
                "condition_overlap": round(overlap, 4),
                "applied": False,
            }
            if apply and verdict == "ACCEPT" and cid:
                res = self.write_node(
                    node_id=cid,
                    title=str(raw.get("title") or cid),
                    content=str(raw.get("content") or source_text),
                    layer="knowledge",
                    effective_condition=eff,
                    non_applicable_condition=neg,
                    verification_method=str(raw.get("verification_method") or "deterministic-grounding"),
                    verification_state="verified" if grounding >= 0.8 else "unverified",
                    verification_basis="data",
                    tags=_norm_str_list(raw.get("tags")),
                    derived_from=_norm_str_list(raw.get("derived_from")),
                    author=author,
                    reviewers=reviewers if reviewers is not None else ["reflect"],
                    gate_mode=gate_mode,
                )
                entry["applied"] = bool(res.get("ok"))
                entry["write_code"] = res.get("code", "OK")
                if res.get("ok"):
                    promoted_ids.append(cid)
            results.append(entry)

        return {
            "ok": True,
            "scanned": len(items),
            "accepted": counts["ACCEPT"],
            "deferred": counts["DEFER"],
            "rejected": counts["REJECT"],
            "promoted_ids": promoted_ids,
            "results": results,
        }

    def reflect(self, depth: int = 2) -> dict[str, Any]:
        """Run 1-3 pass metacognitive & recursive reflection over graph state and traces."""
        passes = max(1, min(3, int(depth)))
        gaps = [float(t.get("gap", 0.0)) for t in self.reflection_trace]
        d1 = round(gaps[-1] - gaps[-2], 4) if len(gaps) >= 2 else 0.0
        d2 = round((gaps[-1] - gaps[-2]) - (gaps[-2] - gaps[-3]), 4) if len(gaps) >= 3 else 0.0
        if d2 > _D2_EMOTION_THRESHOLD:
            posture = "avoiding"
        elif d2 < -_D2_EMOTION_THRESHOLD:
            posture = "approaching"
        else:
            posture = "stable"

        if len(self.reflection_trace) >= _MIN_CALIBRATION_SAMPLES:
            avg_expected = sum(float(t.get("expected_conf", 0.5)) for t in self.reflection_trace) / len(self.reflection_trace)
            actual_rate = sum(1.0 for t in self.reflection_trace if t.get("verified_hit")) / len(self.reflection_trace)
            cal_delta = round(avg_expected - actual_rate, 4)
            if cal_delta > _GAP_OVERCONFIDENT:
                cal_status = "overconfident"
            elif cal_delta < _GAP_UNDERCONFIDENT:
                cal_status = "underconfident"
            else:
                cal_status = "calibrated"
        else:
            avg_expected = None
            actual_rate = None
            cal_delta = None
            cal_status = "insufficient_data"

        blindspot_queries = Counter(
            "".join(ch for ch in str(t.get("query", "")).lower() if ch.isalnum())[:16] or "(empty)"
            for t in self.reflection_trace
            if t.get("recall_state") == "BLINDSPOT"
        )
        unresolved_ids = [n.node_id for n in self.nodes.values() if n.layer == "unresolved"]
        doubted_ids = [n.node_id for n in self.nodes.values() if n.verification_state == "doubted"]
        dangling_deps = [
            {"node_id": n.node_id, "missing_dep": dep}
            for n in self.nodes.values()
            for dep in n.depends_on
            if dep not in self.nodes
        ]
        contradictions = [
            {"source_id": e.source_id, "target_id": e.target_id, "note": e.note}
            for e in self.edges
            if e.relation == "contradicts"
        ]
        identity_nodes = [n.node_id for n in self.nodes.values() if n.layer in PROTECTED_LAYERS]
        protected_verified = sum(1 for nid in identity_nodes if self.nodes[nid].verification_state == "verified")

        pass_log: list[dict[str, Any]] = [
            {
                "pass": 1,
                "focus": "state_and_gap_dynamics",
                "findings": f"gaps={len(gaps)}, d1={d1}, d2={d2}, posture={posture}, doubted={len(doubted_ids)}",
            }
        ]
        recommendations: list[str] = []
        if doubted_ids:
            recommendations.append(f"Re-verify doubted downstream nodes: {', '.join(doubted_ids[:5])}.")
        if dangling_deps:
            recommendations.append(f"Resolve {len(dangling_deps)} dangling dependency reference(s).")
        if contradictions:
            recommendations.append(f"Adjudicate {len(contradictions)} explicit contradiction edge(s).")
        if blindspot_queries:
            top_bs = ", ".join(k for k, _ in blindspot_queries.most_common(3))
            recommendations.append(f"Capture grounded cards for recurring blindspots: {top_bs}.")

        if passes >= 2:
            promotable = [n.node_id for n in self.nodes.values() if n.layer == "contextual" and n.effective_condition and n.non_applicable_condition]
            pass_log.append(
                {
                    "pass": 2,
                    "focus": "flywheel_and_blindspot_correlation",
                    "findings": f"unresolved={len(unresolved_ids)}, blindspot_keys={len(blindspot_queries)}, promotable_contextual={len(promotable)}",
                }
            )
            if promotable:
                recommendations.append(f"Run flywheel consolidation for promotable contextual nodes: {', '.join(promotable[:5])}.")
        if passes >= 3:
            pass_log.append(
                {
                    "pass": 3,
                    "focus": "self_model_integrity_audit",
                    "findings": f"identity_nodes={len(identity_nodes)}, verified_anchors={protected_verified}, calibration={cal_status}",
                }
            )
            if identity_nodes and protected_verified < len(identity_nodes):
                recommendations.append("Review unverified self/anchor nodes with dual-unit + human adjudication.")

        return {
            "ok": True,
            "depth": passes,
            "trace": {"samples": len(gaps), "gaps": gaps[-12:], "dD_dt": d1, "d2D_dt2": d2, "posture": posture},
            "calibration": {
                "status": cal_status,
                "samples": len(self.reflection_trace),
                "expected_avg": round(avg_expected, 4) if avg_expected is not None else None,
                "actual_verified_rate": round(actual_rate, 4) if actual_rate is not None else None,
                "delta": cal_delta,
            },
            "blindspots": {
                "queries": dict(blindspot_queries.most_common(10)),
                "unresolved_nodes": unresolved_ids,
            },
            "integrity": {
                "doubted_nodes": doubted_ids,
                "dangling_dependencies": dangling_deps,
                "contradictions": contradictions,
                "identity_nodes": identity_nodes,
                "verified_identity_nodes": protected_verified,
            },
            "pass_log": pass_log,
            "recommendations": recommendations,
        }

    def snapshot(self) -> dict[str, Any]:
        layer_counts = Counter(n.layer for n in self.nodes.values())
        ver_counts = Counter(n.verification_state for n in self.nodes.values())
        timeline = sorted(
            [{"node_id": n.node_id, "title": n.title, "layer": n.layer, "verification_state": n.verification_state, "updated_at": n.updated_at} for n in self.nodes.values()],
            key=lambda item: item["updated_at"],
            reverse=True,
        )
        return {
            "ok": True,
            "plugin_id": PLUGIN_ID,
            "total_nodes": len(self.nodes),
            "total_edges": len(self.edges),
            "layer_counts": dict(layer_counts),
            "verification_counts": dict(ver_counts),
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "edges": [e.to_dict() for e in self.edges],
            "timeline": timeline,
            "audit_events": len(self.audit_log),
        }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "memory_write",
        "description": "Write or update a six-element cognitive memory node with layered write gates and Markdown persistence.",
        "inputSchema": {
            "type": "object",
            "required": ["node_id", "title", "content"],
            "properties": {
                "node_id": {"type": "string"},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "layer": {"type": "string", "enum": list(LAYER_TIERS.keys()), "default": "contextual"},
                "effective_condition": {"type": "string"},
                "non_applicable_condition": {"type": "string"},
                "sub_functions": {"type": "array", "items": {"type": "string"}},
                "execution_steps": {"type": "array", "items": {"type": "string"}},
                "verification_method": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "depends_on": {"type": "array", "items": {"type": "string"}},
                "verification_state": {"type": "string", "enum": list(VERIFICATION_STATES)},
                "author": {"type": "string"},
                "reviewers": {"type": "array", "items": {"type": "string"}},
                "gate_mode": {"type": "string", "enum": ["off", "warn", "enforce"]},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "memory_link",
        "description": "Create or update a typed directed edge between two cognitive graph nodes.",
        "inputSchema": {
            "type": "object",
            "required": ["source_id", "target_id"],
            "properties": {
                "source_id": {"type": "string"},
                "target_id": {"type": "string"},
                "relation": {"type": "string", "enum": sorted(EDGE_RELATIONS)},
                "weight": {"type": "number"},
                "note": {"type": "string"},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "memory_recall",
        "description": "Run condition-aware BM25 + RRF recall with temporal checks, verification metadata, and token budget packing.",
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string"},
                "budget_tokens": {"type": "integer", "default": 800},
                "top_k": {"type": "integer", "default": 8},
                "layers": {"type": "array", "items": {"type": "string"}},
                "as_of": {"type": "string"},
                "include_identity": {"type": "boolean"},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "memory_flywheel",
        "description": "Consolidate candidate knowledge cards via deterministic grounding and negative-condition separation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "candidates": {"type": "array", "items": {"type": "object"}},
                "apply": {"type": "boolean", "default": False},
                "min_grounding": {"type": "number", "default": 0.5},
                "reviewers": {"type": "array", "items": {"type": "string"}},
                "gate_mode": {"type": "string", "enum": ["off", "warn", "enforce"]},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "memory_reflect",
        "description": "Execute 1-3 pass recursive reflection covering gap dynamics, calibration, blindspots, and integrity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "memory_graph",
        "description": "Inspect graph snapshot, export Markdown card, transition verification state, or perform protected explicit forget.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["snapshot", "markdown", "verify_state", "forget"], "default": "snapshot"},
                "node_id": {"type": "string"},
                "new_state": {"type": "string", "enum": list(VERIFICATION_STATES)},
                "confirm": {"type": "boolean"},
                "reason": {"type": "string"},
                "store_dir": {"type": "string"},
            },
        },
    },
]

_DEFAULT_GRAPH = CognitiveMemoryGraph()


def _resolve_graph(args: dict[str, Any]) -> CognitiveMemoryGraph:
    store_dir = args.get("store_dir")
    if store_dir:
        return CognitiveMemoryGraph(store_dir=str(store_dir))
    return _DEFAULT_GRAPH


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the cognitive memory graph engine."""
    args = dict(arguments or {})
    try:
        graph = _resolve_graph(args)
        if name == "memory_write":
            return graph.write_node(
                node_id=args.get("node_id", ""),
                title=args.get("title", ""),
                content=args.get("content", ""),
                layer=args.get("layer", "contextual"),
                effective_condition=args.get("effective_condition", ""),
                non_applicable_condition=args.get("non_applicable_condition", ""),
                sub_functions=args.get("sub_functions"),
                execution_steps=args.get("execution_steps"),
                verification_method=args.get("verification_method", ""),
                tags=args.get("tags"),
                depends_on=args.get("depends_on"),
                derived_from=args.get("derived_from"),
                source=args.get("source", ""),
                verification_state=args.get("verification_state", "unverified"),
                verification_basis=args.get("verification_basis", ""),
                effective_from=args.get("effective_from"),
                effective_until=args.get("effective_until"),
                author=args.get("author", "agent"),
                reviewers=args.get("reviewers"),
                gate_mode=args.get("gate_mode", "enforce"),
                available_channels=args.get("available_channels"),
                protected=bool(args.get("protected", False)),
            )
        if name == "memory_link":
            return graph.link_nodes(
                source_id=args.get("source_id", ""),
                target_id=args.get("target_id", ""),
                relation=args.get("relation", "relates_to"),
                weight=float(args.get("weight", 1.0)),
                note=args.get("note", ""),
            )
        if name == "memory_recall":
            return graph.recall(
                query=str(args.get("query", "")),
                budget_tokens=int(args.get("budget_tokens", 800)),
                top_k=int(args.get("top_k", 8)),
                layers=args.get("layers"),
                as_of=args.get("as_of"),
                include_identity=bool(args.get("include_identity", False)),
            )
        if name == "memory_flywheel":
            return graph.flywheel_consolidate(
                candidates=args.get("candidates"),
                apply=bool(args.get("apply", False)),
                min_grounding=float(args.get("min_grounding", 0.5)),
                reviewers=args.get("reviewers"),
                gate_mode=args.get("gate_mode", "enforce"),
            )
        if name == "memory_reflect":
            return graph.reflect(depth=int(args.get("depth", 2)))
        if name == "memory_graph":
            op = str(args.get("op", "snapshot")).strip().lower()
            if op == "snapshot":
                return graph.snapshot()
            if op == "markdown":
                nid = _validate_node_id(args.get("node_id", ""))
                node = graph.nodes.get(nid)
                if not node:
                    return {"ok": False, "code": "E_NODE_NOT_FOUND", "error": f"Node not found: {nid!r}"}
                return {"ok": True, "node_id": nid, "markdown": render_markdown_node(node)}
            if op == "verify_state":
                return graph.set_verification_state(
                    node_id=args.get("node_id", ""),
                    new_state=args.get("new_state", ""),
                    reason=args.get("reason", ""),
                )
            if op == "forget":
                return graph.forget_node(
                    node_id=args.get("node_id", ""),
                    confirm=bool(args.get("confirm", False)),
                    reason=args.get("reason", ""),
                )
            return {"ok": False, "code": "E_UNKNOWN_OP", "error": f"Unknown memory_graph op: {op!r}"}
        return {"ok": False, "code": "E_UNKNOWN_TOOL", "error": f"Unknown tool: {name!r}"}
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "code": "E_INVALID_INPUT", "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Cognitive Memory CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments.")
    parser.add_argument("--store-dir", type=str, default="", help="Optional Markdown graph storage directory.")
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
