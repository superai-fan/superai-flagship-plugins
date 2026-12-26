"""SuperAI Hierarchical Incremental Context Compression Engine.

Pure Python 3.12 stdlib implementation providing:
- Stable message reference assignment (m00001, m00002, ...)
- Multi-tier rolling summary blocks (tier 1 -> tier 2 -> tier 3) with lineage
- Protection zones (pinned turns, system prompts, initial user anchor, recent window)
- Token budget enforcement with growth-gated incremental folding and emergency excerpting
- Reversible block expansion (inline, preview, recursive) and full-history search
- Compression ratio metrics and deterministic event-log replay
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

PLUGIN_ID = "superai-billion-context"
ALLOWED_ROLES = frozenset({"system", "user", "assistant", "tool"})
DEFAULT_SESSION_ID = "default"
MAX_TIER = 3

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
_WORD_RE = re.compile(r"[A-Za-z0-9_./:-]+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;。！？；])\s+|\n+")
_HIGH_SIGNAL_RE = re.compile(
    r"(?:error|exception|failed|fix(?:ed)?|decision|decided|constraint|must|required|"
    r"warning|resolved|root\s*cause|todo|breaking|deprecated|version|pass(?:ed)?|"
    r"错误|异常|失败|修复|决策|决定|约束|必须|警告|解决|根因|注意|结论|版本|\d+\.\d+)",
    re.IGNORECASE,
)
_STOP_WORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "have", "were", "will",
        "into", "your", "about", "after", "before", "when", "what", "which", "there",
        "been", "also", "then", "than", "them", "they", "only", "just", "some", "more",
        "none", "true", "false", "null", "self", "return", "def", "class",
    }
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def estimate_tokens(text: str) -> int:
    """Estimate token count with CJK-aware heuristics (deterministic, stdlib-only)."""
    if not text or not text.strip():
        return 0
    cjk_chars = len(_CJK_RE.findall(text))
    non_cjk_text = _CJK_RE.sub(" ", text)
    ascii_chars = len(re.sub(r"\s+", "", non_cjk_text))
    words = len(_WORD_RE.findall(non_cjk_text))
    cjk_tokens = cjk_chars * 0.9
    ascii_tokens = max(ascii_chars / 3.8, words * 1.15)
    return max(1, int(math.ceil(cjk_tokens + ascii_tokens)))


def _short_digest(role: str, content: str) -> str:
    raw = f"{role}:{content}".encode("utf-8", errors="replace")
    return hashlib.sha256(raw).hexdigest()[:12]


def _extract_topic(texts: list[str], fallback: str = "context-segment") -> str:
    """Derive a compact descriptive topic label from segment text."""
    freq: Counter[str] = Counter()
    for text in texts:
        for tok in _WORD_RE.findall(text.lower()):
            cleaned = tok.strip("._-:/")
            if len(cleaned) >= 3 and cleaned not in _STOP_WORDS and not cleaned.isdigit():
                freq[cleaned] += 1
        cjk_chunks = re.findall(r"[\u4e00-\u9fff]{2,6}", text)
        for chunk in cjk_chunks:
            freq[chunk] += 1
    if not freq:
        return fallback
    top = [word for word, _ in freq.most_common(3)]
    return " / ".join(top)[:72]


def _truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Truncate text cleanly to fit within an approximate token ceiling."""
    if max_tokens <= 0:
        return ""
    if estimate_tokens(text) <= max_tokens:
        return text
    lo, hi = 0, len(text)
    best = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = text[:mid].rstrip()
        if candidate and estimate_tokens(candidate + " ...") <= max_tokens:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    if not best:
        return text[: max(1, max_tokens)].rstrip() + " ..."
    return best + " ..."


def _distill_text(segments: list[tuple[str, str]], target_tokens: int, tier: int, topic: str) -> str:
    """Deterministic extractive-structural summarizer keeping high-signal lines.

    Prioritizes decisions, errors, constraints, identifiers, and numeric anchors,
    deduplicates repeated lines, and enforces a strict target token budget.
    """
    candidates: list[tuple[float, int, str]] = []
    seen_norm: set[str] = set()
    order = 0

    for label, text in segments:
        parts = _SENTENCE_SPLIT_RE.split(text.strip())
        for raw_part in parts:
            line = re.sub(r"\s+", " ", raw_part).strip()
            if not line:
                continue
            norm = line.lower()[:120]
            if norm in seen_norm:
                continue
            seen_norm.add(norm)
            score = 1.0
            if _HIGH_SIGNAL_RE.search(line):
                score += 4.0
            if re.search(r"[/\\][\w.-]+\.\w+|:\d+\b", line):
                score += 2.0
            if re.search(r"\b\d+(?:\.\d+)?%?\b", line):
                score += 1.0
            if label in {"user", "system"}:
                score += 1.5
            elif label == "tool":
                score -= 0.4
            if tier >= 2 and line.startswith("[T"):
                score += 1.2
            # Penalize very long boilerplate lines gently
            if len(line) > 220:
                score -= 0.5
            compact = line if len(line) <= 180 else line[:177].rstrip() + "..."
            candidates.append((score, order, f"[{label}] {compact}"))
            order += 1

    header = f"[T{tier} Summary: {topic}]"
    budget = max(24, target_tokens)
    header_tokens = estimate_tokens(header)
    remaining = max(12, budget - header_tokens)

    # Select highest-scoring lines, then restore chronological order
    ranked = sorted(candidates, key=lambda item: (-item[0], item[1]))
    chosen: list[tuple[int, str]] = []
    used = 0
    for _score, idx, entry in ranked:
        cost = estimate_tokens(entry)
        if used + cost <= remaining:
            chosen.append((idx, entry))
            used += cost
        elif not chosen:
            chosen.append((idx, _truncate_to_tokens(entry, remaining)))
            used = remaining
            break
        if used >= remaining:
            break

    chosen.sort(key=lambda item: item[0])
    body = " | ".join(entry for _, entry in chosen)
    result = f"{header} {body}".strip() if body else header
    if estimate_tokens(result) > budget:
        result = _truncate_to_tokens(result, budget)
    return result


@dataclass
class ContextMessage:
    """Single conversation turn with stable reference metadata."""

    ref: str
    seq: int
    role: str
    content: str
    tokens: int
    digest: str
    timestamp: str
    pinned: bool = False
    visible: bool = True
    folded_in_block: str | None = None
    excerpt_applied: bool = False
    original_tokens: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ContextMessage:
        return cls(**data)


@dataclass
class CompressionBlock:
    """Multi-generational summary block tracking transitive source lineage."""

    block_id: str
    tier: int
    topic: str
    summary: str
    direct_refs: list[str]
    effective_refs: list[str]
    source_tokens: int
    summary_tokens: int
    created_at: str
    active: bool = True
    parent_block_id: str | None = None
    compression_count: int = 1

    @property
    def compression_ratio(self) -> float:
        return round(self.source_tokens / max(1, self.summary_tokens), 2)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["compression_ratio"] = self.compression_ratio
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CompressionBlock:
        clean = {k: v for k, v in data.items() if k != "compression_ratio"}
        return cls(**clean)


@dataclass
class ContextEvent:
    """Append-only event ledger entry enabling deterministic replay."""

    event_id: int
    kind: str
    timestamp: str
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ContextEvent:
        return cls(**data)


class ContextEngine:
    """Stateful hierarchical incremental context compression engine."""

    def __init__(
        self,
        session_id: str = DEFAULT_SESSION_ID,
        token_budget: int = 4000,
        recent_turns_keep: int = 4,
        recent_token_floor: int = 200,
        growth_gate_tokens: int = 0,
        tier1_max_blocks: int = 4,
        tier2_max_blocks: int = 3,
        chunk_target_tokens: int = 0,
        summary_target_ratio: float = 0.28,
        protect_system: bool = True,
        protect_first_user: bool = True,
    ) -> None:
        if token_budget <= 0:
            raise ValueError("token_budget must be a positive integer")
        if recent_turns_keep < 0:
            raise ValueError("recent_turns_keep must be non-negative")
        if recent_token_floor < 0:
            raise ValueError("recent_token_floor must be non-negative")
        if not (0.05 <= summary_target_ratio <= 0.85):
            raise ValueError("summary_target_ratio must be between 0.05 and 0.85")
        if tier1_max_blocks < 2 or tier2_max_blocks < 2:
            raise ValueError("tier max block thresholds must be at least 2")

        self.session_id = session_id
        self.token_budget = token_budget
        self.recent_turns_keep = recent_turns_keep
        self.recent_token_floor = recent_token_floor
        self.growth_gate_tokens = growth_gate_tokens
        self.tier1_max_blocks = tier1_max_blocks
        self.tier2_max_blocks = tier2_max_blocks
        self.chunk_target_tokens = chunk_target_tokens
        self.summary_target_ratio = summary_target_ratio
        self.protect_system = protect_system
        self.protect_first_user = protect_first_user

        self._messages: list[ContextMessage] = []
        self._msg_index: dict[str, ContextMessage] = {}
        self._blocks: list[CompressionBlock] = []
        self._block_index: dict[str, CompressionBlock] = {}
        self._events: list[ContextEvent] = []
        self._next_msg_seq = 1
        self._next_block_seq = 1
        self._next_event_id = 1
        self._tokens_since_last_fold = 0
        self._last_fold_active_tokens = 0
        self._emergency_trims = 0

    def _record_event(self, kind: str, payload: dict[str, Any]) -> None:
        evt = ContextEvent(
            event_id=self._next_event_id,
            kind=kind,
            timestamp=_utc_now_iso(),
            payload=payload,
        )
        self._next_event_id += 1
        self._events.append(evt)

    def _normalize_role(self, role: str) -> str:
        norm = str(role or "user").strip().lower()
        if norm not in ALLOWED_ROLES:
            raise ValueError(f"Unsupported role '{role}'; expected one of {sorted(ALLOWED_ROLES)}")
        return norm

    def _first_user_ref(self) -> str | None:
        for msg in self._messages:
            if msg.role == "user":
                return msg.ref
        return None

    def _recent_protected_refs(self, keep_turns: int | None = None) -> set[str]:
        visible = [m for m in self._messages if m.visible]
        if not visible:
            return set()
        turns = self.recent_turns_keep if keep_turns is None else max(0, keep_turns)
        protected: set[str] = set()
        acc_tokens = 0
        for msg in reversed(visible):
            if len(protected) < turns or acc_tokens < self.recent_token_floor:
                protected.add(msg.ref)
                acc_tokens += msg.tokens
            else:
                break
        return protected

    def _protected_refs(self, keep_turns: int | None = None) -> dict[str, str]:
        reasons: dict[str, str] = {}
        first_user = self._first_user_ref() if self.protect_first_user else None
        recent = self._recent_protected_refs(keep_turns=keep_turns)
        for msg in self._messages:
            if not msg.visible:
                continue
            if msg.pinned:
                reasons[msg.ref] = "pinned"
            elif self.protect_system and msg.role == "system":
                reasons[msg.ref] = "system"
            elif first_user and msg.ref == first_user:
                reasons[msg.ref] = "first_user_anchor"
            elif msg.ref in recent:
                reasons[msg.ref] = "recent_window"
        return reasons

    def ingest_turn(
        self,
        role: str,
        content: str,
        pinned: bool = False,
        metadata: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> ContextMessage:
        """Append a single message turn and assign a stable reference ID."""
        if not isinstance(content, str):
            raise ValueError("content must be a string")
        norm_role = self._normalize_role(role)
        seq = self._next_msg_seq
        self._next_msg_seq += 1
        ref = f"m{seq:05d}"
        toks = estimate_tokens(content)
        ts = timestamp or _utc_now_iso()
        meta = dict(metadata) if metadata else {}
        msg = ContextMessage(
            ref=ref,
            seq=seq,
            role=norm_role,
            content=content,
            tokens=toks,
            digest=_short_digest(norm_role, content),
            timestamp=ts,
            pinned=bool(pinned),
            visible=True,
            original_tokens=toks,
            metadata=meta,
        )
        self._messages.append(msg)
        self._msg_index[ref] = msg
        self._tokens_since_last_fold += toks
        self._record_event(
            "ingest",
            {
                "ref": ref,
                "role": norm_role,
                "content": content,
                "pinned": bool(pinned),
                "metadata": meta,
                "timestamp": ts,
            },
        )
        return msg

    def set_pinned(self, refs: list[str], pinned: bool) -> dict[str, Any]:
        """Pin or unpin one or more message references."""
        if not refs:
            raise ValueError("refs must be a non-empty list of message reference IDs")
        updated: list[str] = []
        missing: list[str] = []
        for ref in refs:
            msg = self._msg_index.get(ref)
            if msg is None:
                missing.append(ref)
                continue
            msg.pinned = bool(pinned)
            updated.append(ref)
        if updated:
            self._record_event("pin" if pinned else "unpin", {"refs": updated, "pinned": bool(pinned)})
        return {"updated": updated, "missing": missing, "pinned": bool(pinned)}

    def _effective_tokens(self) -> tuple[int, int, int, int]:
        """Return (active_total, raw_visible, summary_active, pinned_visible)."""
        raw_visible = 0
        pinned_visible = 0
        for msg in self._messages:
            if msg.visible:
                raw_visible += msg.tokens
                if msg.pinned:
                    pinned_visible += msg.tokens
        summary_active = sum(b.summary_tokens for b in self._blocks if b.active)
        return raw_visible + summary_active, raw_visible, summary_active, pinned_visible

    def compressible_candidates(self, keep_turns: int | None = None) -> list[ContextMessage]:
        """Return ordered visible messages eligible for tier-1 folding."""
        protected = self._protected_refs(keep_turns=keep_turns)
        return [m for m in self._messages if m.visible and m.ref not in protected]

    def _create_tier1_block(self, msgs: list[ContextMessage]) -> CompressionBlock | None:
        if not msgs:
            return None
        source_tokens = sum(m.tokens for m in msgs)
        if source_tokens < 12:
            return None
        target_tokens = max(16, min(source_tokens - 1, int(math.ceil(source_tokens * self.summary_target_ratio))))
        texts = [m.content for m in msgs]
        topic = _extract_topic(texts, fallback=f"turns-{msgs[0].ref}-{msgs[-1].ref}")
        summary = _distill_text([(m.role, m.content) for m in msgs], target_tokens=target_tokens, tier=1, topic=topic)
        summary_tokens = estimate_tokens(summary)
        if summary_tokens >= source_tokens:
            # Enforce strict compaction gain on very short segments
            tight = _truncate_to_tokens(summary, max(8, source_tokens - 2))
            if estimate_tokens(tight) >= source_tokens:
                return None
            summary = tight
            summary_tokens = estimate_tokens(summary)

        block_id = f"blk-t1-{self._next_block_seq:04d}"
        self._next_block_seq += 1
        direct_refs = [m.ref for m in msgs]
        block = CompressionBlock(
            block_id=block_id,
            tier=1,
            topic=topic,
            summary=summary,
            direct_refs=direct_refs,
            effective_refs=list(direct_refs),
            source_tokens=source_tokens,
            summary_tokens=summary_tokens,
            created_at=_utc_now_iso(),
            active=True,
            compression_count=1,
        )
        self._blocks.append(block)
        self._block_index[block_id] = block
        for m in msgs:
            m.visible = False
            m.folded_in_block = block_id
        self._tokens_since_last_fold = 0
        self._last_fold_active_tokens = self._effective_tokens()[0]
        return block

    def _promote_blocks(self, source_tier: int, max_blocks: int, dry_run: bool = False) -> list[dict[str, Any]]:
        """Promote oldest active blocks of source_tier into source_tier + 1."""
        if source_tier >= MAX_TIER:
            return []
        promoted: list[dict[str, Any]] = []
        target_tier = source_tier + 1
        while True:
            active_src = [b for b in self._blocks if b.active and b.tier == source_tier]
            if len(active_src) < max(2, max_blocks):
                break
            # Fold the oldest half (at least 2) so recent blocks stay higher resolution
            fold_count = max(2, len(active_src) // 2)
            batch = active_src[:fold_count]
            source_tokens = sum(b.summary_tokens for b in batch)
            target_tokens = max(
                20,
                min(source_tokens - 1, int(math.ceil(source_tokens * max(0.35, self.summary_target_ratio + 0.15)))),
            )
            topic = _extract_topic([b.topic + " " + b.summary for b in batch], fallback=f"tier{target_tier}-rollup")
            summary = _distill_text(
                [(f"T{b.tier}", b.summary) for b in batch],
                target_tokens=target_tokens,
                tier=target_tier,
                topic=topic,
            )
            summary_tokens = estimate_tokens(summary)
            if summary_tokens >= source_tokens:
                summary = _truncate_to_tokens(summary, max(12, source_tokens - 2))
                summary_tokens = estimate_tokens(summary)

            if dry_run:
                promoted.append(
                    {
                        "tier": target_tier,
                        "would_fold_blocks": [b.block_id for b in batch],
                        "source_tokens": source_tokens,
                        "estimated_summary_tokens": summary_tokens,
                    }
                )
                break

            effective_refs: list[str] = []
            seen: set[str] = set()
            for blk in batch:
                for ref in blk.effective_refs:
                    if ref not in seen:
                        seen.add(ref)
                        effective_refs.append(ref)

            block_id = f"blk-t{target_tier}-{self._next_block_seq:04d}"
            self._next_block_seq += 1
            new_block = CompressionBlock(
                block_id=block_id,
                tier=target_tier,
                topic=topic,
                summary=summary,
                direct_refs=[b.block_id for b in batch],
                effective_refs=effective_refs,
                source_tokens=source_tokens,
                summary_tokens=summary_tokens,
                created_at=_utc_now_iso(),
                active=True,
                compression_count=sum(b.compression_count for b in batch) + 1,
            )
            self._blocks.append(new_block)
            self._block_index[block_id] = new_block
            for blk in batch:
                blk.active = False
                blk.parent_block_id = block_id
            promoted.append(new_block.to_dict())
            self._last_fold_active_tokens = self._effective_tokens()[0]
        return promoted

    def _chunk_messages(self, candidates: list[ContextMessage]) -> list[list[ContextMessage]]:
        if not candidates:
            return []
        chunk_cap = self.chunk_target_tokens or max(220, int(self.token_budget * 0.25))
        chunks: list[list[ContextMessage]] = []
        current: list[ContextMessage] = []
        current_tokens = 0
        for msg in candidates:
            if current and current_tokens + msg.tokens > chunk_cap:
                chunks.append(current)
                current = []
                current_tokens = 0
            current.append(msg)
            current_tokens += msg.tokens
        if current:
            chunks.append(current)
        return chunks

    def compress(
        self,
        token_budget: int | None = None,
        force: bool = False,
        dry_run: bool = False,
        max_tier: int = MAX_TIER,
        recent_turns_keep: int | None = None,
        growth_gate_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Run growth-gated hierarchical incremental compression and budget enforcement."""
        budget = self.token_budget if token_budget is None else int(token_budget)
        if budget <= 0:
            raise ValueError("token_budget must be a positive integer")
        if max_tier < 1 or max_tier > MAX_TIER:
            raise ValueError(f"max_tier must be between 1 and {MAX_TIER}")

        gate = self.growth_gate_tokens if growth_gate_tokens is None else max(0, int(growth_gate_tokens))
        active_before, _, _, _ = self._effective_tokens()
        over_budget = active_before > budget
        gate_triggered = self._tokens_since_last_fold >= gate

        if not force and not over_budget and not gate_triggered:
            return {
                "compressed": False,
                "reason": "growth_gate_not_reached",
                "active_tokens_before": active_before,
                "active_tokens_after": active_before,
                "token_budget": budget,
                "tokens_since_last_fold": self._tokens_since_last_fold,
                "growth_gate_tokens": gate,
                "created_blocks": [],
                "promoted_blocks": [],
                "emergency_trimmed": [],
                "budget_satisfied": active_before <= budget,
            }

        candidates = self.compressible_candidates(keep_turns=recent_turns_keep)
        chunks = self._chunk_messages(candidates)
        created_blocks: list[dict[str, Any]] = []
        promoted_blocks: list[dict[str, Any]] = []
        emergency_trimmed: list[str] = []

        if dry_run:
            est_created = [
                {
                    "tier": 1,
                    "would_fold_refs": [m.ref for m in ch],
                    "source_tokens": sum(m.tokens for m in ch),
                    "estimated_summary_tokens": max(16, int(sum(m.tokens for m in ch) * self.summary_target_ratio)),
                }
                for ch in chunks
                if sum(m.tokens for m in ch) >= 12
            ]
            saved_est = sum(c["source_tokens"] - c["estimated_summary_tokens"] for c in est_created)
            return {
                "compressed": False,
                "dry_run": True,
                "active_tokens_before": active_before,
                "estimated_tokens_after": max(0, active_before - max(0, saved_est)),
                "token_budget": budget,
                "created_blocks": est_created,
                "promoted_blocks": [],
                "emergency_trimmed": [],
                "budget_satisfied": max(0, active_before - max(0, saved_est)) <= budget,
            }

        # Step 1: Incrementally fold eligible unprotected turns into tier-1 blocks
        for chunk in chunks:
            active_now = self._effective_tokens()[0]
            if not force and active_now <= budget:
                break
            blk = self._create_tier1_block(chunk)
            if blk is not None:
                created_blocks.append(blk.to_dict())

        # Step 2: Promote tier-1 -> tier-2 (and tier-2 -> tier-3) when tier caps hit or still over budget
        if max_tier >= 2:
            t1_cap = 2 if self._effective_tokens()[0] > budget else self.tier1_max_blocks
            promoted_blocks.extend(self._promote_blocks(1, max_blocks=t1_cap))
        if max_tier >= 3:
            t2_cap = 2 if self._effective_tokens()[0] > budget else self.tier2_max_blocks
            promoted_blocks.extend(self._promote_blocks(2, max_blocks=t2_cap))

        # Step 3: Controlled emergency excerpting for non-pinned oversized visible turns if still over budget
        warnings: list[str] = []
        if self._effective_tokens()[0] > budget:
            first_user = self._first_user_ref() if self.protect_first_user else None
            hard_protected = {
                m.ref
                for m in self._messages
                if m.visible
                and (
                    m.pinned
                    or (self.protect_system and m.role == "system")
                    or (first_user is not None and m.ref == first_user)
                )
            }
            unpinned_visible = [m for m in self._messages if m.visible and m.ref not in hard_protected]
            for msg in unpinned_visible:
                active_now = self._effective_tokens()[0]
                if active_now <= budget:
                    break
                excess = active_now - budget
                target = max(12, msg.tokens - excess)
                if target < msg.tokens:
                    new_content = _truncate_to_tokens(msg.content, target)
                    new_tokens = estimate_tokens(new_content)
                    if new_tokens < msg.tokens:
                        msg.content = new_content
                        msg.tokens = new_tokens
                        msg.excerpt_applied = True
                        self._emergency_trims += 1
                        emergency_trimmed.append(msg.ref)

        active_after, _, _, pinned_tokens = self._effective_tokens()
        budget_satisfied = active_after <= budget
        if not budget_satisfied:
            warnings.append(
                f"Active tokens ({active_after}) still exceed budget ({budget}); "
                f"protected/pinned turns consume {pinned_tokens} tokens."
            )

        if created_blocks or promoted_blocks or emergency_trimmed:
            self._record_event(
                "compress",
                {
                    "token_budget": budget,
                    "force": bool(force),
                    "max_tier": max_tier,
                    "recent_turns_keep": recent_turns_keep,
                    "growth_gate_tokens": gate,
                    "created_block_ids": [b["block_id"] for b in created_blocks],
                    "promoted_block_ids": [b["block_id"] for b in promoted_blocks],
                    "emergency_trimmed": emergency_trimmed,
                    "active_before": active_before,
                    "active_after": active_after,
                },
            )

        return {
            "compressed": bool(created_blocks or promoted_blocks or emergency_trimmed),
            "active_tokens_before": active_before,
            "active_tokens_after": active_after,
            "tokens_reclaimed": max(0, active_before - active_after),
            "token_budget": budget,
            "budget_satisfied": budget_satisfied,
            "created_blocks": created_blocks,
            "promoted_blocks": promoted_blocks,
            "emergency_trimmed": emergency_trimmed,
            "warnings": warnings,
        }

    def expand_block(self, block_id: str, mode: str = "inline") -> dict[str, Any]:
        """Recall a compressed block either non-destructively (preview) or restoring active view."""
        if mode not in {"inline", "preview", "recursive"}:
            raise ValueError("mode must be one of: 'inline', 'preview', 'recursive'")
        block = self._block_index.get(block_id)
        if block is None:
            raise KeyError(f"Unknown block_id: {block_id}")

        if mode == "preview":
            msgs = [self._msg_index[r].to_dict() for r in block.effective_refs if r in self._msg_index]
            return {
                "block_id": block_id,
                "mode": "preview",
                "tier": block.tier,
                "active": block.active,
                "restored_messages": msgs,
                "restored_blocks": [],
                "effective_refs": list(block.effective_refs),
            }

        restored_messages: list[dict[str, Any]] = []
        restored_blocks: list[dict[str, Any]] = []

        if mode == "recursive":
            # Deactivate this block and all nested descendant blocks, restoring verbatim messages
            stack = [block]
            while stack:
                current = stack.pop()
                current.active = False
                if current.tier == 1:
                    for ref in current.direct_refs:
                        msg = self._msg_index.get(ref)
                        if msg is not None:
                            msg.visible = True
                            msg.folded_in_block = None
                            restored_messages.append(msg.to_dict())
                else:
                    for child_id in current.direct_refs:
                        child = self._block_index.get(child_id)
                        if child is not None:
                            child.parent_block_id = None
                            stack.append(child)
            restored_messages.sort(key=lambda item: item["seq"])
        else:
            # Inline: restore only immediate children (messages for tier-1, child blocks for tier-2/3)
            block.active = False
            if block.tier == 1:
                for ref in block.direct_refs:
                    msg = self._msg_index.get(ref)
                    if msg is not None:
                        msg.visible = True
                        msg.folded_in_block = None
                        restored_messages.append(msg.to_dict())
            else:
                for child_id in block.direct_refs:
                    child = self._block_index.get(child_id)
                    if child is not None:
                        child.active = True
                        child.parent_block_id = None
                        restored_blocks.append(child.to_dict())

        self._record_event(
            "expand",
            {"block_id": block_id, "mode": mode, "restored_count": len(restored_messages) + len(restored_blocks)},
        )
        active_tokens, _, _, _ = self._effective_tokens()
        return {
            "block_id": block_id,
            "mode": mode,
            "tier": block.tier,
            "active": block.active,
            "restored_messages": restored_messages,
            "restored_blocks": restored_blocks,
            "active_tokens": active_tokens,
        }

    def search_context(self, query: str, scope: str = "all", limit: int = 10) -> dict[str, Any]:
        """Search summaries and messages (including folded archive) with overlap scoring."""
        if not query or not query.strip():
            raise ValueError("query must be a non-empty string")
        if scope not in {"all", "summaries", "messages"}:
            raise ValueError("scope must be one of: 'all', 'summaries', 'messages'")
        lim = max(1, min(100, int(limit)))
        q_lower = query.strip().lower()
        q_tokens = set(_WORD_RE.findall(q_lower)) | set(re.findall(r"[\u4e00-\u9fff]{1,2}", q_lower))

        hits: list[dict[str, Any]] = []

        if scope in {"all", "summaries"}:
            for blk in self._blocks:
                hay = f"{blk.topic} {blk.summary}".lower()
                score = 0.0
                if q_lower in hay:
                    score += 5.0
                for tok in q_tokens:
                    if tok and tok in hay:
                        score += 1.0
                if score > 0:
                    hits.append(
                        {
                            "kind": "block",
                            "id": blk.block_id,
                            "tier": blk.tier,
                            "active": blk.active,
                            "topic": blk.topic,
                            "excerpt": blk.summary,
                            "effective_refs": list(blk.effective_refs),
                            "score": round(score, 2),
                        }
                    )

        if scope in {"all", "messages"}:
            for msg in self._messages:
                hay = msg.content.lower()
                score = 0.0
                if q_lower in hay:
                    score += 5.0
                for tok in q_tokens:
                    if tok and tok in hay:
                        score += 1.0
                if score > 0:
                    hits.append(
                        {
                            "kind": "message",
                            "id": msg.ref,
                            "role": msg.role,
                            "visible": msg.visible,
                            "pinned": msg.pinned,
                            "folded_in_block": msg.folded_in_block,
                            "excerpt": msg.content[:240],
                            "score": round(score, 2),
                        }
                    )

        hits.sort(key=lambda h: (-h["score"], h["id"]))
        return {"query": query, "scope": scope, "total_hits": len(hits), "results": hits[:lim]}

    def render_view(self) -> list[dict[str, Any]]:
        """Render the current active model-facing view (summary prefix + visible turns)."""
        rendered: list[dict[str, Any]] = []
        active_blocks = sorted(
            (b for b in self._blocks if b.active),
            key=lambda b: (-b.tier, b.block_id),
        )
        for blk in active_blocks:
            rendered.append(
                {
                    "type": "summary_block",
                    "id": blk.block_id,
                    "tier": blk.tier,
                    "role": "system",
                    "content": blk.summary,
                    "tokens": blk.summary_tokens,
                    "effective_refs": list(blk.effective_refs),
                }
            )
        for msg in self._messages:
            if msg.visible:
                rendered.append(
                    {
                        "type": "message",
                        "id": msg.ref,
                        "role": msg.role,
                        "content": msg.content,
                        "tokens": msg.tokens,
                        "pinned": msg.pinned,
                    }
                )
        return rendered

    def metrics(self, include_rendered: bool = False) -> dict[str, Any]:
        """Compute current compression ratio, composition, tier distribution, and candidates."""
        active_tokens, raw_visible_tokens, summary_tokens, pinned_tokens = self._effective_tokens()
        total_original = sum(m.original_tokens for m in self._messages)
        tokens_saved = max(0, total_original - active_tokens)
        ratio = round(total_original / max(1, active_tokens), 2) if total_original > 0 else 1.0
        savings_pct = round((tokens_saved / total_original) * 100.0, 2) if total_original > 0 else 0.0

        composition: dict[str, int] = {"system": 0, "user": 0, "assistant": 0, "tool": 0, "summaries": summary_tokens}
        for msg in self._messages:
            if msg.visible:
                composition[msg.role] = composition.get(msg.role, 0) + msg.tokens

        tier_stats: dict[str, dict[str, int]] = {}
        for tier in range(1, MAX_TIER + 1):
            active_t = [b for b in self._blocks if b.active and b.tier == tier]
            archived_t = [b for b in self._blocks if not b.active and b.tier == tier]
            tier_stats[f"tier_{tier}"] = {
                "active_blocks": len(active_t),
                "active_tokens": sum(b.summary_tokens for b in active_t),
                "archived_blocks": len(archived_t),
                "covered_source_tokens": sum(b.source_tokens for b in active_t),
            }

        candidates = self.compressible_candidates()
        # Non-compounding retention floor estimate based on active tier-1 ratio
        t1_active = [b for b in self._blocks if b.active and b.tier == 1]
        if t1_active:
            avg_t1_retention = sum(b.summary_tokens for b in t1_active) / max(
                1, sum(b.source_tokens for b in t1_active)
            )
        else:
            avg_t1_retention = 1.0

        payload: dict[str, Any] = {
            "session_id": self.session_id,
            "total_messages": len(self._messages),
            "visible_messages": sum(1 for m in self._messages if m.visible),
            "folded_messages": sum(1 for m in self._messages if not m.visible),
            "pinned_messages": sum(1 for m in self._messages if m.pinned),
            "total_original_tokens": total_original,
            "active_tokens": active_tokens,
            "raw_visible_tokens": raw_visible_tokens,
            "summary_tokens": summary_tokens,
            "pinned_tokens": pinned_tokens,
            "token_budget": self.token_budget,
            "budget_utilization_pct": round((active_tokens / self.token_budget) * 100.0, 2),
            "budget_satisfied": active_tokens <= self.token_budget,
            "tokens_saved": tokens_saved,
            "savings_percent": savings_pct,
            "overall_compression_ratio": ratio,
            "tokens_since_last_fold": self._tokens_since_last_fold,
            "estimated_retention_floor": round(avg_t1_retention, 4),
            "emergency_trims": self._emergency_trims,
            "composition": composition,
            "tier_distribution": tier_stats,
            "compressible_candidate_refs": [m.ref for m in candidates],
            "compressible_candidate_tokens": sum(m.tokens for m in candidates),
            "event_count": len(self._events),
        }
        if include_rendered:
            payload["rendered_view"] = self.render_view()
        return payload

    def replay(self, up_to_event: int | None = None) -> dict[str, Any]:
        """Deterministically replay the event log and return step-by-step metric snapshots."""
        sandbox = ContextEngine(
            session_id=f"{self.session_id}:replay",
            token_budget=self.token_budget,
            recent_turns_keep=self.recent_turns_keep,
            recent_token_floor=self.recent_token_floor,
            growth_gate_tokens=self.growth_gate_tokens,
            tier1_max_blocks=self.tier1_max_blocks,
            tier2_max_blocks=self.tier2_max_blocks,
            chunk_target_tokens=self.chunk_target_tokens,
            summary_target_ratio=self.summary_target_ratio,
            protect_system=self.protect_system,
            protect_first_user=self.protect_first_user,
        )
        timeline: list[dict[str, Any]] = []
        limit = len(self._events) if up_to_event is None else max(0, int(up_to_event))
        for evt in self._events:
            if evt.event_id > limit:
                break
            p = evt.payload
            if evt.kind == "ingest":
                sandbox.ingest_turn(
                    role=p["role"],
                    content=p["content"],
                    pinned=p.get("pinned", False),
                    metadata=p.get("metadata"),
                    timestamp=p.get("timestamp"),
                )
            elif evt.kind in {"pin", "unpin"}:
                sandbox.set_pinned(p["refs"], bool(p["pinned"]))
            elif evt.kind == "compress":
                sandbox.compress(
                    token_budget=p.get("token_budget", self.token_budget),
                    force=p.get("force", False),
                    max_tier=p.get("max_tier", MAX_TIER),
                    recent_turns_keep=p.get("recent_turns_keep"),
                    growth_gate_tokens=p.get("growth_gate_tokens", 0),
                )
            elif evt.kind == "expand":
                try:
                    sandbox.expand_block(p["block_id"], mode=p.get("mode", "inline"))
                except KeyError:
                    continue
            snap = sandbox.metrics()
            timeline.append(
                {
                    "event_id": evt.event_id,
                    "kind": evt.kind,
                    "active_tokens": snap["active_tokens"],
                    "total_original_tokens": snap["total_original_tokens"],
                    "overall_compression_ratio": snap["overall_compression_ratio"],
                }
            )
        final_metrics = sandbox.metrics()
        matches_live = up_to_event is None and final_metrics["active_tokens"] == self._effective_tokens()[0]
        return {
            "session_id": self.session_id,
            "replayed_events": len(timeline),
            "matches_live_active_tokens": matches_live,
            "final_metrics": final_metrics,
            "timeline": timeline,
        }

    def to_dict(self) -> dict[str, Any]:
        """Serialize complete engine state for JSON persistence."""
        return {
            "plugin_id": PLUGIN_ID,
            "session_id": self.session_id,
            "config": {
                "token_budget": self.token_budget,
                "recent_turns_keep": self.recent_turns_keep,
                "recent_token_floor": self.recent_token_floor,
                "growth_gate_tokens": self.growth_gate_tokens,
                "tier1_max_blocks": self.tier1_max_blocks,
                "tier2_max_blocks": self.tier2_max_blocks,
                "chunk_target_tokens": self.chunk_target_tokens,
                "summary_target_ratio": self.summary_target_ratio,
                "protect_system": self.protect_system,
                "protect_first_user": self.protect_first_user,
            },
            "counters": {
                "next_msg_seq": self._next_msg_seq,
                "next_block_seq": self._next_block_seq,
                "next_event_id": self._next_event_id,
                "tokens_since_last_fold": self._tokens_since_last_fold,
                "last_fold_active_tokens": self._last_fold_active_tokens,
                "emergency_trims": self._emergency_trims,
            },
            "messages": [m.to_dict() for m in self._messages],
            "blocks": [b.to_dict() for b in self._blocks],
            "events": [e.to_dict() for e in self._events],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ContextEngine:
        cfg = data.get("config", {})
        engine = cls(session_id=data.get("session_id", DEFAULT_SESSION_ID), **cfg)
        counters = data.get("counters", {})
        engine._next_msg_seq = counters.get("next_msg_seq", 1)
        engine._next_block_seq = counters.get("next_block_seq", 1)
        engine._next_event_id = counters.get("next_event_id", 1)
        engine._tokens_since_last_fold = counters.get("tokens_since_last_fold", 0)
        engine._last_fold_active_tokens = counters.get("last_fold_active_tokens", 0)
        engine._emergency_trims = counters.get("emergency_trims", 0)
        engine._messages = [ContextMessage.from_dict(item) for item in data.get("messages", [])]
        engine._msg_index = {m.ref: m for m in engine._messages}
        engine._blocks = [CompressionBlock.from_dict(item) for item in data.get("blocks", [])]
        engine._block_index = {b.block_id: b for b in engine._blocks}
        engine._events = [ContextEvent.from_dict(item) for item in data.get("events", [])]
        return engine


# ---------------------------------------------------------------------------
# MCP TOOL_SPEC and in-process session registry
# ---------------------------------------------------------------------------

TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "context_ingest",
        "description": "Ingest one or more conversation turns, assign stable refs, and optionally enforce token budget.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "default": DEFAULT_SESSION_ID},
                "token_budget": {"type": "integer", "minimum": 1},
                "turns": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "role": {"type": "string", "enum": ["system", "user", "assistant", "tool"]},
                            "content": {"type": "string"},
                            "pinned": {"type": "boolean", "default": False},
                            "metadata": {"type": "object"},
                        },
                        "required": ["role", "content"],
                    },
                },
                "auto_enforce_budget": {"type": "boolean", "default": False},
            },
            "required": ["turns"],
        },
    },
    {
        "name": "context_compress",
        "description": "Perform growth-gated hierarchical incremental compression and enforce the token budget.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "default": DEFAULT_SESSION_ID},
                "token_budget": {"type": "integer", "minimum": 1},
                "force": {"type": "boolean", "default": False},
                "dry_run": {"type": "boolean", "default": False},
                "max_tier": {"type": "integer", "minimum": 1, "maximum": 3, "default": 3},
                "recent_turns_keep": {"type": "integer", "minimum": 0},
                "growth_gate_tokens": {"type": "integer", "minimum": 0},
            },
        },
    },
    {
        "name": "context_pin",
        "description": "Pin or unpin message reference IDs to shield them from folding and emergency excerpting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "default": DEFAULT_SESSION_ID},
                "refs": {"type": "array", "items": {"type": "string"}},
                "pinned": {"type": "boolean", "default": True},
            },
            "required": ["refs"],
        },
    },
    {
        "name": "context_expand",
        "description": "Expand or non-destructively preview a compressed summary block to recall verbatim turns.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "default": DEFAULT_SESSION_ID},
                "block_id": {"type": "string"},
                "mode": {"type": "string", "enum": ["inline", "preview", "recursive"], "default": "inline"},
            },
            "required": ["block_id"],
        },
    },
    {
        "name": "context_search",
        "description": "Keyword search across multi-tier summary blocks, visible turns, and folded archive turns.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "default": DEFAULT_SESSION_ID},
                "query": {"type": "string"},
                "scope": {"type": "string", "enum": ["all", "summaries", "messages"], "default": "all"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "context_metrics",
        "description": "Return compression ratio, token composition, tier stats, rendered view, or deterministic replay.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "default": DEFAULT_SESSION_ID},
                "include_rendered": {"type": "boolean", "default": False},
                "include_replay": {"type": "boolean", "default": False},
                "up_to_event": {"type": "integer", "minimum": 0},
            },
        },
    },
]

_SESSIONS: dict[str, ContextEngine] = {}


def _get_session(session_id: str, token_budget: int | None = None) -> ContextEngine:
    sid = str(session_id or DEFAULT_SESSION_ID).strip() or DEFAULT_SESSION_ID
    engine = _SESSIONS.get(sid)
    if engine is None:
        budget = int(token_budget) if token_budget is not None else 4000
        engine = ContextEngine(session_id=sid, token_budget=budget)
        _SESSIONS[sid] = engine
    elif token_budget is not None:
        if int(token_budget) <= 0:
            raise ValueError("token_budget must be a positive integer")
        engine.token_budget = int(token_budget)
    return engine


def reset_sessions() -> None:
    """Clear all in-memory sessions (useful for isolated tests)."""
    _SESSIONS.clear()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the hierarchical context engine."""
    args = dict(arguments) if arguments else {}
    session_id = str(args.get("session_id", DEFAULT_SESSION_ID))

    try:
        if name == "context_ingest":
            turns = args.get("turns")
            if not isinstance(turns, list) or not turns:
                raise ValueError("'turns' must be a non-empty list of turn objects")
            engine = _get_session(session_id, args.get("token_budget"))
            assigned: list[dict[str, Any]] = []
            for item in turns:
                if not isinstance(item, dict) or "role" not in item or "content" not in item:
                    raise ValueError("Each turn must be an object with 'role' and 'content'")
                msg = engine.ingest_turn(
                    role=item["role"],
                    content=item["content"],
                    pinned=bool(item.get("pinned", False)),
                    metadata=item.get("metadata"),
                )
                assigned.append({"ref": msg.ref, "role": msg.role, "tokens": msg.tokens, "pinned": msg.pinned})
            compression_result = None
            if args.get("auto_enforce_budget"):
                compression_result = engine.compress(token_budget=args.get("token_budget"))
            result: dict[str, Any] = {
                "ok": True,
                "plugin_id": PLUGIN_ID,
                "session_id": engine.session_id,
                "ingested": assigned,
                "metrics": engine.metrics(),
            }
            if compression_result is not None:
                result["compression"] = compression_result
            return result

        if name == "context_compress":
            engine = _get_session(session_id, args.get("token_budget"))
            report = engine.compress(
                token_budget=args.get("token_budget"),
                force=bool(args.get("force", False)),
                dry_run=bool(args.get("dry_run", False)),
                max_tier=int(args.get("max_tier", MAX_TIER)),
                recent_turns_keep=args.get("recent_turns_keep"),
                growth_gate_tokens=args.get("growth_gate_tokens"),
            )
            return {
                "ok": True,
                "plugin_id": PLUGIN_ID,
                "session_id": engine.session_id,
                "compression": report,
                "metrics": engine.metrics(),
            }

        if name == "context_pin":
            engine = _get_session(session_id)
            refs = args.get("refs")
            if not isinstance(refs, list):
                raise ValueError("'refs' must be a list of message reference strings")
            pin_result = engine.set_pinned(refs, bool(args.get("pinned", True)))
            return {"ok": True, "plugin_id": PLUGIN_ID, "session_id": engine.session_id, **pin_result}

        if name == "context_expand":
            engine = _get_session(session_id)
            block_id = args.get("block_id")
            if not isinstance(block_id, str) or not block_id.strip():
                raise ValueError("'block_id' must be a non-empty string")
            expanded = engine.expand_block(block_id.strip(), mode=str(args.get("mode", "inline")))
            return {"ok": True, "plugin_id": PLUGIN_ID, "session_id": engine.session_id, **expanded}

        if name == "context_search":
            engine = _get_session(session_id)
            query = args.get("query")
            if not isinstance(query, str) or not query.strip():
                raise ValueError("'query' must be a non-empty string")
            found = engine.search_context(
                query=query,
                scope=str(args.get("scope", "all")),
                limit=int(args.get("limit", 10)),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, "session_id": engine.session_id, **found}

        if name == "context_metrics":
            engine = _get_session(session_id)
            data = engine.metrics(include_rendered=bool(args.get("include_rendered", False)))
            response: dict[str, Any] = {"ok": True, "plugin_id": PLUGIN_ID, "metrics": data}
            if args.get("include_replay"):
                response["replay"] = engine.replay(up_to_event=args.get("up_to_event"))
            return response

        raise ValueError(f"Unknown tool: {name}")
    except (ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "plugin_id": PLUGIN_ID, "error": str(exc), "tool": name}


def _load_state_file(path: Path) -> None:
    if not path.exists():
        return
    raw = json.loads(path.read_text(encoding="utf-8"))
    sessions = raw.get("sessions", {})
    if isinstance(sessions, dict):
        for sid, state in sessions.items():
            if isinstance(state, dict):
                _SESSIONS[sid] = ContextEngine.from_dict(state)


def _save_state_file(path: Path) -> None:
    payload = {
        "plugin_id": PLUGIN_ID,
        "sessions": {sid: eng.to_dict() for sid, eng in _SESSIONS.items()},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, --args, and optional --state-file."""
    parser = argparse.ArgumentParser(
        prog=PLUGIN_ID,
        description="SuperAI Hierarchical Incremental Context Compression Engine",
    )
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="Name of the MCP tool to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string passed as tool arguments.")
    parser.add_argument("--state-file", type=str, default="", help="Optional JSON file to persist session state.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps(TOOL_SPEC, ensure_ascii=False, indent=2))
        return 0

    if not ns.tool:
        parser.error("Provide either --list-tools or --tool <name>")

    try:
        parsed_args = json.loads(ns.args) if ns.args else {}
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"Invalid JSON for --args: {exc}"}), file=sys.stderr)
        return 2

    if not isinstance(parsed_args, dict):
        print(json.dumps({"ok": False, "error": "--args must decode to a JSON object"}), file=sys.stderr)
        return 2

    state_path = Path(ns.state_file) if ns.state_file else None
    if state_path is not None:
        try:
            _load_state_file(state_path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(json.dumps({"ok": False, "error": f"Failed to load state file: {exc}"}), file=sys.stderr)
            return 2

    result = handle_tool(ns.tool, parsed_args)

    if state_path is not None and result.get("ok"):
        try:
            _save_state_file(state_path)
        except OSError as exc:
            print(json.dumps({"ok": False, "error": f"Failed to save state file: {exc}"}), file=sys.stderr)
            return 2

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
