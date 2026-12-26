"""SuperAI Context Meter — pure stdlib token composition, evolution, cost, and bloat engine.

Provides zero-dependency context window metering for agent sessions:
- Multi-bucket token composition (system, tool_schemas, user, assistant, tool, attachment, cache)
- Turn-by-turn / step-by-step evolution curves with signed deltas and compaction detection
- Cost estimation with uncached input, cache read, cache write, output, and peak-hour tiers
- Bloat pattern detection and actionable pruning advice with projected token savings
- Integrated context health report, MCP TOOL_SPEC dispatch, and CLI entrypoint
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
import re
import sys
from typing import Any

PLUGIN_ID = "superai-context-meter"
PLUGIN_VERSION = "1.0.0"

CATEGORIES: tuple[str, ...] = (
    "system",
    "tool_schemas",
    "user",
    "assistant",
    "tool",
    "attachment",
    "cache",
)

ACTIVE_CATEGORIES: tuple[str, ...] = (
    "system",
    "tool_schemas",
    "user",
    "assistant",
    "tool",
    "attachment",
)

ROLE_TO_CATEGORY: dict[str, str] = {
    "system": "system",
    "developer": "system",
    "inject": "system",
    "instruction": "system",
    "tool_schema": "tool_schemas",
    "tool_schemas": "tool_schemas",
    "schema": "tool_schemas",
    "tools": "tool_schemas",
    "user": "user",
    "human": "user",
    "assistant": "assistant",
    "model": "assistant",
    "reasoning": "assistant",
    "tool": "tool",
    "tool_result": "tool",
    "function": "tool",
    "attachment": "attachment",
    "image": "attachment",
    "file": "attachment",
    "cache": "cache",
    "cached": "cache",
}

_CJK_RE = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef]")
_PUNCT_RE = re.compile(r"[{}[\](),:;\"'`=<>+\-*/\\|&^%$#@!?~]")


@dataclass(frozen=True)
class PricingProfile:
    """Neutral per-1M-token USD pricing profile."""

    profile_id: str
    display_name: str
    context_window: int
    max_output_tokens: int
    input_per_1m: float
    cache_read_per_1m: float
    cache_write_per_1m: float
    output_per_1m: float
    peak_multiplier: float = 1.0
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "context_window": self.context_window,
            "max_output_tokens": self.max_output_tokens,
            "rates_per_1m_usd": {
                "input": self.input_per_1m,
                "cache_read": self.cache_read_per_1m,
                "cache_write": self.cache_write_per_1m,
                "output": self.output_per_1m,
            },
            "peak_multiplier": self.peak_multiplier,
            "notes": self.notes,
        }


PRICING_PROFILES: dict[str, PricingProfile] = {
    "superai-mini": PricingProfile(
        profile_id="superai-mini",
        display_name="SuperAI Mini (128K)",
        context_window=128_000,
        max_output_tokens=8_192,
        input_per_1m=0.15,
        cache_read_per_1m=0.04,
        cache_write_per_1m=0.19,
        output_per_1m=0.60,
        peak_multiplier=1.0,
        notes="Lightweight high-throughput tier",
    ),
    "superai-standard": PricingProfile(
        profile_id="superai-standard",
        display_name="SuperAI Standard (200K)",
        context_window=200_000,
        max_output_tokens=16_384,
        input_per_1m=1.20,
        cache_read_per_1m=0.12,
        cache_write_per_1m=1.50,
        output_per_1m=4.80,
        peak_multiplier=1.5,
        notes="Balanced general-purpose tier with optional peak multiplier",
    ),
    "superai-pro": PricingProfile(
        profile_id="superai-pro",
        display_name="SuperAI Pro (200K)",
        context_window=200_000,
        max_output_tokens=32_768,
        input_per_1m=3.00,
        cache_read_per_1m=0.30,
        cache_write_per_1m=3.75,
        output_per_1m=15.00,
        peak_multiplier=1.0,
        notes="High-capability coding and analysis tier",
    ),
    "superai-reasoning": PricingProfile(
        profile_id="superai-reasoning",
        display_name="SuperAI Reasoning (128K)",
        context_window=128_000,
        max_output_tokens=64_000,
        input_per_1m=0.55,
        cache_read_per_1m=0.14,
        cache_write_per_1m=0.55,
        output_per_1m=2.19,
        peak_multiplier=2.0,
        notes="Extended reasoning tier with 2x peak window billing",
    ),
}


def _safe_non_neg_int(value: Any, field_name: str, default: int = 0) -> int:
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


def _safe_non_neg_float(value: Any, field_name: str, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"Field '{field_name}' must be numeric, not bool")
    if isinstance(value, (int, float)):
        fv = float(value)
        if fv < 0.0 or not math.isfinite(fv):
            raise ValueError(f"Field '{field_name}' must be a finite non-negative number")
        return fv
    raise ValueError(f"Field '{field_name}' must be numeric")


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _content_to_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, (int, float, bool)):
        return str(content)
    return _compact_json(content)


def estimate_tokens(text: Any) -> int:
    """Estimate token count for text or JSON content using a CJK-aware heuristic."""
    raw = _content_to_text(text)
    if not raw:
        return 0
    cjk_count = len(_CJK_RE.findall(raw))
    punct_count = len(_PUNCT_RE.findall(raw))
    remaining = max(0, len(raw) - cjk_count - punct_count)
    estimate = cjk_count * 0.78 + punct_count * 0.35 + remaining / 4.0
    return max(1, int(math.ceil(estimate)))


def estimate_attachment_tokens(attachment: dict[str, Any]) -> int:
    """Estimate token footprint for an image or file attachment descriptor."""
    if not isinstance(attachment, dict):
        return estimate_tokens(attachment)
    if attachment.get("tokens") is not None:
        return _safe_non_neg_int(attachment["tokens"], "attachment.tokens")
    if attachment.get("token_estimate") is not None:
        return _safe_non_neg_int(attachment["token_estimate"], "attachment.token_estimate")
    kind = str(attachment.get("kind") or attachment.get("type") or "file").lower()
    if kind in ("image", "img", "vision"):
        width = _safe_non_neg_int(attachment.get("width"), "attachment.width", 1024)
        height = _safe_non_neg_int(attachment.get("height"), "attachment.height", 1024)
        tiles_x = max(1, math.ceil(max(1, width) / 512))
        tiles_y = max(1, math.ceil(max(1, height) / 512))
        return 85 + tiles_x * tiles_y * 170
    if attachment.get("content") is not None:
        return estimate_tokens(attachment["content"])
    if attachment.get("size_bytes") is not None:
        size_bytes = _safe_non_neg_int(attachment["size_bytes"], "attachment.size_bytes")
        return max(16, math.ceil(size_bytes / 4.0)) if size_bytes > 0 else 0
    return estimate_tokens(attachment.get("name", ""))


def _normalize_category(role: str | None) -> str:
    if not role:
        return "user"
    key = str(role).strip().lower()
    return ROLE_TO_CATEGORY.get(key, "user")


def _extract_item_tokens(item: dict[str, Any]) -> tuple[int, int]:
    """Return (primary_tokens, attachment_tokens) for a message or context node."""
    primary = 0
    attach_tokens = 0
    if item.get("tokens") is not None:
        primary = _safe_non_neg_int(item["tokens"], "item.tokens")
    else:
        parts: list[str] = []
        if item.get("content") is not None:
            parts.append(_content_to_text(item["content"]))
        if item.get("text") is not None:
            parts.append(_content_to_text(item["text"]))
        if item.get("reasoning") is not None:
            parts.append(_content_to_text(item["reasoning"]))
        if item.get("tool_calls") is not None:
            parts.append(_compact_json(item["tool_calls"]))
        if item.get("arguments") is not None:
            parts.append(_compact_json(item["arguments"]))
        if parts:
            primary = sum(estimate_tokens(part) for part in parts)
        if item.get("name") and item.get("role") in ("tool", "tool_result"):
            primary += estimate_tokens(item["name"])

    attachments = item.get("attachments")
    if isinstance(attachments, list):
        for att in attachments:
            attach_tokens += estimate_attachment_tokens(att)
    return primary, attach_tokens


def _normalize_messages(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    messages = arguments.get("messages")
    if messages is None:
        return []
    if not isinstance(messages, list):
        raise ValueError("Field 'messages' must be a list of objects")
    normalized: list[dict[str, Any]] = []
    for idx, entry in enumerate(messages):
        if not isinstance(entry, dict):
            raise ValueError(f"Message at index {idx} must be an object")
        normalized.append(entry)
    return normalized


def _resolve_window_settings(arguments: dict[str, Any]) -> tuple[int, int, int]:
    profile_id = str(arguments.get("model") or "superai-standard").strip()
    profile = PRICING_PROFILES.get(profile_id)
    default_window = profile.context_window if profile else 128_000
    default_output = profile.max_output_tokens if profile else 16_384
    window = _safe_non_neg_int(arguments.get("context_window"), "context_window", default_window)
    if window <= 0:
        raise ValueError("Field 'context_window' must be greater than 0")
    reserved_output = _safe_non_neg_int(
        arguments.get("reserved_output_tokens"), "reserved_output_tokens", default_output
    )
    reserved_headroom = _safe_non_neg_int(
        arguments.get("reserved_headroom_tokens"),
        "reserved_headroom_tokens",
        int(window * 0.08),
    )
    return window, reserved_output, reserved_headroom


def analyze_breakdown(arguments: dict[str, Any]) -> dict[str, Any]:
    """Compute context token breakdown across all 7 categories."""
    messages = _normalize_messages(arguments)
    context_window, reserved_output, reserved_headroom = _resolve_window_settings(arguments)

    buckets: dict[str, int] = {cat: 0 for cat in CATEGORIES}
    counts: dict[str, int] = {cat: 0 for cat in CATEGORIES}
    heaviest_items: list[dict[str, Any]] = []

    system_prompt = arguments.get("system_prompt")
    if system_prompt:
        sys_tok = estimate_tokens(system_prompt)
        buckets["system"] += sys_tok
        counts["system"] += 1
        heaviest_items.append({
            "index": -1,
            "category": "system",
            "label": "system_prompt",
            "tokens": sys_tok,
        })

    tool_schemas = arguments.get("tool_schemas")
    if isinstance(tool_schemas, list):
        for s_idx, schema in enumerate(tool_schemas):
            s_tok = (
                _safe_non_neg_int(schema.get("tokens"), "tool_schemas.tokens")
                if isinstance(schema, dict) and schema.get("tokens") is not None
                else estimate_tokens(schema)
            )
            buckets["tool_schemas"] += s_tok
            counts["tool_schemas"] += 1
            label = schema.get("name", f"schema_{s_idx}") if isinstance(schema, dict) else f"schema_{s_idx}"
            heaviest_items.append({
                "index": s_idx,
                "category": "tool_schemas",
                "label": str(label),
                "tokens": s_tok,
            })

    explicit_cache = _safe_non_neg_int(arguments.get("cache_read_tokens"), "cache_read_tokens", 0)
    buckets["cache"] += explicit_cache
    if explicit_cache > 0:
        counts["cache"] += 1

    for idx, msg in enumerate(messages):
        cat = _normalize_category(msg.get("role") or msg.get("category"))
        primary_tok, attach_tok = _extract_item_tokens(msg)
        msg_cache = _safe_non_neg_int(msg.get("cache_read_tokens"), "cache_read_tokens", 0)
        if msg_cache > 0:
            buckets["cache"] += msg_cache
            counts["cache"] += 1

        if cat == "attachment":
            total_att = primary_tok + attach_tok
            buckets["attachment"] += total_att
            counts["attachment"] += 1
            if total_att > 0:
                heaviest_items.append({
                    "index": idx,
                    "category": "attachment",
                    "label": str(msg.get("name") or f"attachment_{idx}"),
                    "tokens": total_att,
                })
        elif cat == "cache":
            buckets["cache"] += primary_tok
            counts["cache"] += 1
        else:
            buckets[cat] += primary_tok
            counts[cat] += 1
            if primary_tok > 0:
                label = str(msg.get("tool") or msg.get("name") or f"{cat}_{idx}")
                heaviest_items.append({
                    "index": idx,
                    "category": cat,
                    "label": label,
                    "tokens": primary_tok,
                })
            if attach_tok > 0:
                buckets["attachment"] += attach_tok
                counts["attachment"] += 1
                heaviest_items.append({
                    "index": idx,
                    "category": "attachment",
                    "label": f"{msg.get('name') or 'msg'}_{idx}_attachments",
                    "tokens": attach_tok,
                })

    active_total = sum(buckets[cat] for cat in ACTIVE_CATEGORIES)
    cache_tokens = buckets["cache"]
    uncached_input = max(0, active_total - cache_tokens)
    usable_window = max(1, context_window - reserved_output - reserved_headroom)
    occupancy_pct = round((active_total / context_window) * 100.0, 2)
    usable_occupancy_pct = round((active_total / usable_window) * 100.0, 2)
    cache_hit_rate = (
        round((min(cache_tokens, active_total) / active_total) * 100.0, 2)
        if active_total > 0
        else 0.0
    )

    shares_pct: dict[str, float] = {}
    for cat in ACTIVE_CATEGORIES:
        shares_pct[cat] = round((buckets[cat] / active_total) * 100.0, 2) if active_total > 0 else 0.0
    shares_pct["cache"] = cache_hit_rate

    heaviest_items.sort(key=lambda item: (-item["tokens"], item["category"], item["index"]))

    return {
        "plugin_id": PLUGIN_ID,
        "context_window": context_window,
        "reserved_output_tokens": reserved_output,
        "reserved_headroom_tokens": reserved_headroom,
        "usable_window_tokens": usable_window,
        "active_tokens": active_total,
        "uncached_input_tokens": uncached_input,
        "cache_tokens": cache_tokens,
        "headroom_tokens": max(0, context_window - active_total),
        "usable_headroom_tokens": max(0, usable_window - active_total),
        "occupancy_pct": occupancy_pct,
        "usable_occupancy_pct": usable_occupancy_pct,
        "cache_hit_rate_pct": cache_hit_rate,
        "over_budget": active_total > usable_window,
        "buckets": buckets,
        "shares_pct": shares_pct,
        "counts": counts,
        "top_items": heaviest_items[:8],
    }


def _extract_step_buckets(step: dict[str, Any], index: int) -> dict[str, Any]:
    if isinstance(step.get("buckets"), dict):
        raw_b = step["buckets"]
        buckets = {cat: _safe_non_neg_int(raw_b.get(cat), f"steps[{index}].buckets.{cat}", 0) for cat in CATEGORIES}
        if step.get("cache_read_tokens") is not None:
            buckets["cache"] = _safe_non_neg_int(step["cache_read_tokens"], "cache_read_tokens", buckets["cache"])
        output_tokens = _safe_non_neg_int(step.get("output_tokens"), "output_tokens", 0)
    elif isinstance(step.get("messages"), list):
        bd = analyze_breakdown(step)
        buckets = dict(bd["buckets"])
        output_tokens = _safe_non_neg_int(step.get("output_tokens"), "output_tokens", 0)
    else:
        buckets = {cat: _safe_non_neg_int(step.get(cat), f"steps[{index}].{cat}", 0) for cat in CATEGORIES}
        if step.get("cache_read_tokens") is not None:
            buckets["cache"] = _safe_non_neg_int(step["cache_read_tokens"], "cache_read_tokens", buckets["cache"])
        output_tokens = _safe_non_neg_int(step.get("output_tokens"), "output_tokens", 0)

    total = sum(buckets[cat] for cat in ACTIVE_CATEGORIES)
    return {
        "turn": _safe_non_neg_int(step.get("turn"), "turn", index + 1),
        "step": _safe_non_neg_int(step.get("step"), "step", index + 1),
        "label": str(step.get("label") or f"T{step.get('turn', index + 1)}"),
        "event": str(step.get("event") or "").strip().lower(),
        "buckets": buckets,
        "total": total,
        "output_tokens": output_tokens,
        "cache_tokens": buckets["cache"],
    }


def analyze_evolution(arguments: dict[str, Any]) -> dict[str, Any]:
    """Build turn-by-turn / step-by-step token evolution curve with deltas and drop events."""
    raw_steps = arguments.get("steps")
    if raw_steps is None:
        raw_steps = arguments.get("turns")
    if raw_steps is None:
        # Derive simple cumulative steps directly from messages if supplied
        messages = _normalize_messages(arguments)
        running: dict[str, int] = {cat: 0 for cat in CATEGORIES}
        derived: list[dict[str, Any]] = []
        turn_no = 0
        for idx, msg in enumerate(messages):
            cat = _normalize_category(msg.get("role") or msg.get("category"))
            if cat == "user" or turn_no == 0:
                turn_no += 1
            primary_tok, attach_tok = _extract_item_tokens(msg)
            msg_cache = _safe_non_neg_int(msg.get("cache_read_tokens"), "cache_read_tokens", 0)
            running["cache"] += msg_cache
            if cat == "attachment":
                running["attachment"] += primary_tok + attach_tok
            elif cat == "cache":
                running["cache"] += primary_tok
            else:
                running[cat] += primary_tok
                running["attachment"] += attach_tok
            derived.append({
                "turn": turn_no,
                "step": idx + 1,
                "label": str(msg.get("label") or f"S{idx + 1}"),
                "buckets": dict(running),
                "output_tokens": primary_tok if cat == "assistant" else 0,
            })
        raw_steps = derived

    if not isinstance(raw_steps, list):
        raise ValueError("Field 'steps' must be a list")

    context_window, _, _ = _resolve_window_settings(arguments)
    drop_threshold = _safe_non_neg_int(arguments.get("drop_threshold_tokens"), "drop_threshold_tokens", 200)

    points: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    prev_buckets = {cat: 0 for cat in CATEGORIES}
    prev_total = 0
    peak_total = 0
    peak_label = ""
    total_growth = 0
    total_reclaimed = 0

    for idx, raw_step in enumerate(raw_steps):
        if not isinstance(raw_step, dict):
            raise ValueError(f"Step at index {idx} must be an object")
        norm = _extract_step_buckets(raw_step, idx)
        buckets = norm["buckets"]
        total = norm["total"]
        net_delta = total - prev_total
        category_deltas = {cat: buckets[cat] - prev_buckets[cat] for cat in CATEGORIES}

        if net_delta >= 0:
            total_growth += net_delta
        else:
            total_reclaimed += abs(net_delta)

        if total >= peak_total:
            peak_total = total
            peak_label = norm["label"]

        event_kind = norm["event"]
        if not event_kind and net_delta <= -drop_threshold:
            event_kind = "compaction" if abs(net_delta) >= max(drop_threshold * 2, int(prev_total * 0.15)) else "prune"
        if event_kind in ("compaction", "prune", "reset", "model_switch"):
            events.append({
                "index": idx,
                "turn": norm["turn"],
                "step": norm["step"],
                "label": norm["label"],
                "kind": event_kind,
                "net_delta": net_delta,
                "reclaimed_tokens": max(0, -net_delta),
                "before_tokens": prev_total,
                "after_tokens": total,
            })

        cache_rate = (
            round((min(buckets["cache"], total) / total) * 100.0, 2) if total > 0 else 0.0
        )
        points.append({
            "index": idx,
            "turn": norm["turn"],
            "step": norm["step"],
            "label": norm["label"],
            "total": total,
            "net_delta": net_delta,
            "occupancy_pct": round((total / context_window) * 100.0, 2),
            "cache_hit_rate_pct": cache_rate,
            "output_tokens": norm["output_tokens"],
            "event": event_kind or None,
            "buckets": buckets,
            "deltas": category_deltas,
        })
        prev_buckets = buckets
        prev_total = total

    avg_delta = round(total_growth / len(points), 2) if points else 0.0
    return {
        "plugin_id": PLUGIN_ID,
        "context_window": context_window,
        "point_count": len(points),
        "start_tokens": points[0]["total"] if points else 0,
        "end_tokens": points[-1]["total"] if points else 0,
        "peak_tokens": peak_total,
        "peak_label": peak_label,
        "total_growth_tokens": total_growth,
        "total_reclaimed_tokens": total_reclaimed,
        "avg_growth_per_point": avg_delta,
        "events": events,
        "series": points,
    }


def list_pricing_profiles() -> dict[str, Any]:
    """Return built-in neutral pricing profiles."""
    return {
        "plugin_id": PLUGIN_ID,
        "profiles": [profile.to_dict() for profile in PRICING_PROFILES.values()],
    }


def estimate_cost(arguments: dict[str, Any]) -> dict[str, Any]:
    """Estimate USD cost for uncached input, cache read, cache write, and output tokens."""
    model_id = str(arguments.get("model") or "superai-standard").strip()
    custom_rates = arguments.get("rate_card")
    if custom_rates is not None:
        if not isinstance(custom_rates, dict):
            raise ValueError("Field 'rate_card' must be an object")
        in_rate = _safe_non_neg_float(custom_rates.get("input"), "rate_card.input", 0.0)
        cr_rate = _safe_non_neg_float(custom_rates.get("cache_read"), "rate_card.cache_read", 0.0)
        cw_rate = _safe_non_neg_float(custom_rates.get("cache_write"), "rate_card.cache_write", in_rate)
        out_rate = _safe_non_neg_float(custom_rates.get("output"), "rate_card.output", 0.0)
        peak_mult = _safe_non_neg_float(custom_rates.get("peak_multiplier"), "rate_card.peak_multiplier", 1.0)
        profile_name = f"custom:{model_id}"
    else:
        profile = PRICING_PROFILES.get(model_id)
        if profile is None:
            available = ", ".join(sorted(PRICING_PROFILES))
            raise ValueError(f"Unknown model profile '{model_id}'. Available: {available}")
        in_rate = profile.input_per_1m
        cr_rate = profile.cache_read_per_1m
        cw_rate = profile.cache_write_per_1m
        out_rate = profile.output_per_1m
        peak_mult = profile.peak_multiplier
        profile_name = profile.display_name

    is_peak = bool(arguments.get("is_peak", False))
    multiplier = peak_mult if is_peak and peak_mult > 0 else 1.0

    # Derive input/cache/output tokens either explicitly or from messages
    if (
        arguments.get("input_tokens") is None
        and arguments.get("output_tokens") is None
        and isinstance(arguments.get("messages"), list)
    ):
        bd = analyze_breakdown(arguments)
        input_tokens = bd["uncached_input_tokens"]
        cache_read_tokens = bd["cache_tokens"]
        cache_write_tokens = _safe_non_neg_int(arguments.get("cache_write_tokens"), "cache_write_tokens", 0)
        output_tokens = bd["buckets"]["assistant"]
    else:
        input_tokens = _safe_non_neg_int(arguments.get("input_tokens"), "input_tokens", 0)
        cache_read_tokens = _safe_non_neg_int(arguments.get("cache_read_tokens"), "cache_read_tokens", 0)
        cache_write_tokens = _safe_non_neg_int(arguments.get("cache_write_tokens"), "cache_write_tokens", 0)
        output_tokens = _safe_non_neg_int(arguments.get("output_tokens"), "output_tokens", 0)

    input_usd = (input_tokens / 1_000_000.0) * in_rate * multiplier
    cache_read_usd = (cache_read_tokens / 1_000_000.0) * cr_rate * multiplier
    cache_write_usd = (cache_write_tokens / 1_000_000.0) * cw_rate * multiplier
    output_usd = (output_tokens / 1_000_000.0) * out_rate * multiplier
    total_usd = input_usd + cache_read_usd + cache_write_usd + output_usd

    no_cache_input_usd = ((input_tokens + cache_read_tokens) / 1_000_000.0) * in_rate * multiplier
    cache_savings_usd = max(0.0, no_cache_input_usd - (input_usd + cache_read_usd))

    total_prompt_tokens = input_tokens + cache_read_tokens + cache_write_tokens
    cache_hit_pct = (
        round((cache_read_tokens / (input_tokens + cache_read_tokens)) * 100.0, 2)
        if (input_tokens + cache_read_tokens) > 0
        else 0.0
    )

    return {
        "plugin_id": PLUGIN_ID,
        "model": model_id,
        "profile_name": profile_name,
        "is_peak": is_peak,
        "applied_multiplier": multiplier,
        "tokens": {
            "uncached_input": input_tokens,
            "cache_read": cache_read_tokens,
            "cache_write": cache_write_tokens,
            "output": output_tokens,
            "total_prompt": total_prompt_tokens,
            "total_billed": total_prompt_tokens + output_tokens,
        },
        "cache_hit_rate_pct": cache_hit_pct,
        "cost_usd": {
            "input": round(input_usd, 6),
            "cache_read": round(cache_read_usd, 6),
            "cache_write": round(cache_write_usd, 6),
            "output": round(output_usd, 6),
            "total": round(total_usd, 6),
            "cache_savings": round(cache_savings_usd, 6),
        },
        "rates_per_1m_usd": {
            "input": round(in_rate * multiplier, 4),
            "cache_read": round(cr_rate * multiplier, 4),
            "cache_write": round(cw_rate * multiplier, 4),
            "output": round(out_rate * multiplier, 4),
        },
    }


def detect_bloat(arguments: dict[str, Any]) -> dict[str, Any]:
    """Detect context bloat patterns and produce actionable pruning advice."""
    messages = _normalize_messages(arguments)
    bd = analyze_breakdown(arguments)
    thresholds = arguments.get("thresholds") if isinstance(arguments.get("thresholds"), dict) else {}

    large_tool_tokens = _safe_non_neg_int(thresholds.get("large_tool_tokens"), "large_tool_tokens", 1200)
    high_occupancy_pct = _safe_non_neg_float(thresholds.get("high_occupancy_pct"), "high_occupancy_pct", 75.0)
    schema_share_pct = _safe_non_neg_float(thresholds.get("schema_share_pct"), "schema_share_pct", 25.0)
    stale_after = _safe_non_neg_int(thresholds.get("stale_after_messages"), "stale_after_messages", 10)
    min_cache_hit_pct = _safe_non_neg_float(thresholds.get("min_cache_hit_pct"), "min_cache_hit_pct", 30.0)
    attach_share_pct = _safe_non_neg_float(thresholds.get("attachment_share_pct"), "attachment_share_pct", 30.0)

    findings: list[dict[str, Any]] = []
    seen_hashes: dict[str, tuple[int, int, str]] = {}
    duplicate_savings = 0
    duplicate_indices: list[int] = []

    for idx, msg in enumerate(messages):
        cat = _normalize_category(msg.get("role") or msg.get("category"))
        primary_tok, attach_tok = _extract_item_tokens(msg)
        if cat == "tool" and primary_tok >= large_tool_tokens:
            est_save = int(primary_tok * 0.65)
            findings.append({
                "rule": "oversized_tool_output",
                "severity": "high" if primary_tok >= large_tool_tokens * 2 else "medium",
                "target_index": idx,
                "label": str(msg.get("tool") or msg.get("name") or f"tool_{idx}"),
                "tokens": primary_tok,
                "estimated_savings_tokens": est_save,
                "advice": "Summarize or truncate raw tool output to relevant lines before replaying it in subsequent turns.",
            })

        text_repr = _content_to_text(msg.get("content") or msg.get("text") or "")
        if len(text_repr) >= 120:
            digest = hashlib.sha256(text_repr.strip().encode("utf-8")).hexdigest()[:16]
            if digest in seen_hashes:
                prev_idx, _, _ = seen_hashes[digest]
                duplicate_indices.append(idx)
                duplicate_savings += primary_tok
                findings.append({
                    "rule": "duplicate_block",
                    "severity": "medium",
                    "target_index": idx,
                    "duplicate_of_index": prev_idx,
                    "label": str(msg.get("name") or f"{cat}_{idx}"),
                    "tokens": primary_tok,
                    "estimated_savings_tokens": primary_tok,
                    "advice": f"Content duplicates message #{prev_idx}; replace with a compact reference stub.",
                })
            else:
                seen_hashes[digest] = (idx, primary_tok, cat)

        # Check stale tool output far from conversation head
        if (
            cat == "tool"
            and len(messages) > stale_after
            and idx < len(messages) - stale_after
            and primary_tok >= 250
            and not msg.get("pinned", False)
        ):
            findings.append({
                "rule": "stale_tool_output",
                "severity": "low",
                "target_index": idx,
                "label": str(msg.get("tool") or msg.get("name") or f"tool_{idx}"),
                "tokens": primary_tok,
                "estimated_savings_tokens": int(primary_tok * 0.8),
                "advice": "Older unpinned tool output is outside the recent turn window; archive or replace with a one-line summary.",
            })

    if bd["occupancy_pct"] >= high_occupancy_pct:
        findings.append({
            "rule": "high_window_occupancy",
            "severity": "critical" if bd["occupancy_pct"] >= 90.0 else "high",
            "target_index": None,
            "label": "context_window",
            "tokens": bd["active_tokens"],
            "estimated_savings_tokens": max(0, bd["active_tokens"] - int(bd["usable_window_tokens"] * 0.65)),
            "advice": f"Window occupancy is {bd['occupancy_pct']}% — run compaction or prune old tool traces before next request.",
        })

    if bd["active_tokens"] >= 1000 and bd["shares_pct"]["tool_schemas"] >= schema_share_pct:
        findings.append({
            "rule": "heavy_tool_schemas",
            "severity": "medium",
            "target_index": None,
            "label": "tool_schemas",
            "tokens": bd["buckets"]["tool_schemas"],
            "estimated_savings_tokens": int(bd["buckets"]["tool_schemas"] * 0.45),
            "advice": f"Tool schemas consume {bd['shares_pct']['tool_schemas']}% of active context; lazily register or disable unused tools.",
        })

    if bd["active_tokens"] >= 1000 and bd["shares_pct"]["attachment"] >= attach_share_pct:
        findings.append({
            "rule": "heavy_attachments",
            "severity": "medium",
            "target_index": None,
            "label": "attachment",
            "tokens": bd["buckets"]["attachment"],
            "estimated_savings_tokens": int(bd["buckets"]["attachment"] * 0.5),
            "advice": f"Attachments take {bd['shares_pct']['attachment']}% of context; downscale images or extract concise text summaries.",
        })

    if bd["active_tokens"] >= 4000 and bd["cache_hit_rate_pct"] < min_cache_hit_pct:
        findings.append({
            "rule": "low_cache_hit_rate",
            "severity": "low",
            "target_index": None,
            "label": "cache",
            "tokens": bd["uncached_input_tokens"],
            "estimated_savings_tokens": 0,
            "advice": f"Cache hit rate is {bd['cache_hit_rate_pct']}%; keep system prompt and tool schemas stable at the prefix to maximize cache hits.",
        })

    severity_rank = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    findings.sort(key=lambda item: (-severity_rank.get(item["severity"], 0), -item["estimated_savings_tokens"]))

    penalty = sum({"critical": 30, "high": 18, "medium": 10, "low": 4}.get(f["severity"], 0) for f in findings)
    health_score = max(0, min(100, 100 - penalty))
    est_total_savings = min(
        bd["active_tokens"],
        sum(f["estimated_savings_tokens"] for f in findings if f["rule"] != "high_window_occupancy"),
    )

    pruning_plan = [
        {
            "step": i + 1,
            "rule": f["rule"],
            "severity": f["severity"],
            "target": f["label"],
            "save_tokens": f["estimated_savings_tokens"],
            "action": f["advice"],
        }
        for i, f in enumerate(findings[:6])
    ]

    return {
        "plugin_id": PLUGIN_ID,
        "health_score": health_score,
        "alert_count": len(findings),
        "duplicate_count": len(duplicate_indices),
        "duplicate_savings_tokens": duplicate_savings,
        "estimated_reclaimable_tokens": est_total_savings,
        "projected_tokens_after_pruning": max(0, bd["active_tokens"] - est_total_savings),
        "findings": findings,
        "pruning_plan": pruning_plan,
    }


def build_report(arguments: dict[str, Any]) -> dict[str, Any]:
    """Generate an integrated context health, composition, evolution, and cost report."""
    breakdown = analyze_breakdown(arguments)
    evolution = analyze_evolution(arguments)
    bloat = detect_bloat(arguments)

    cost_args: dict[str, Any] = {
        "model": arguments.get("model", "superai-standard"),
        "is_peak": bool(arguments.get("is_peak", False)),
        "input_tokens": breakdown["uncached_input_tokens"],
        "cache_read_tokens": breakdown["cache_tokens"],
        "cache_write_tokens": _safe_non_neg_int(arguments.get("cache_write_tokens"), "cache_write_tokens", 0),
        "output_tokens": _safe_non_neg_int(
            arguments.get("output_tokens"), "output_tokens", breakdown["buckets"]["assistant"]
        ),
    }
    if arguments.get("rate_card") is not None:
        cost_args["rate_card"] = arguments["rate_card"]
    cost = estimate_cost(cost_args)

    summary_line = (
        f"Active {breakdown['active_tokens']} / {breakdown['context_window']} tokens "
        f"({breakdown['occupancy_pct']}%), cache hit {breakdown['cache_hit_rate_pct']}%, "
        f"est. cost ${cost['cost_usd']['total']:.6f}, health {bloat['health_score']}/100 "
        f"({bloat['alert_count']} alerts)."
    )

    return {
        "plugin_id": PLUGIN_ID,
        "version": PLUGIN_VERSION,
        "summary": summary_line,
        "breakdown": breakdown,
        "evolution": {
            "point_count": evolution["point_count"],
            "peak_tokens": evolution["peak_tokens"],
            "peak_label": evolution["peak_label"],
            "total_growth_tokens": evolution["total_growth_tokens"],
            "total_reclaimed_tokens": evolution["total_reclaimed_tokens"],
            "events": evolution["events"],
            "series": evolution["series"],
        },
        "cost": cost,
        "bloat": bloat,
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "meter_breakdown",
        "description": "Break down context window tokens across system, tool_schemas, user, assistant, tool, attachment, and cache buckets with occupancy and headroom metrics.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Pricing/window profile ID (e.g., superai-standard)."},
                "context_window": {"type": "integer", "minimum": 1},
                "reserved_output_tokens": {"type": "integer", "minimum": 0},
                "reserved_headroom_tokens": {"type": "integer", "minimum": 0},
                "system_prompt": {"type": "string"},
                "tool_schemas": {"type": "array", "items": {"type": "object"}},
                "cache_read_tokens": {"type": "integer", "minimum": 0},
                "messages": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
    {
        "name": "meter_evolution",
        "description": "Compute turn-by-turn or step-by-step token evolution curve with signed category deltas and compaction/prune event detection.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string"},
                "context_window": {"type": "integer", "minimum": 1},
                "drop_threshold_tokens": {"type": "integer", "minimum": 1},
                "steps": {"type": "array", "items": {"type": "object"}},
                "messages": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
    {
        "name": "meter_estimate_cost",
        "description": "Estimate billed USD cost and cache savings from token counts or messages using built-in profiles or a custom per-1M rate card.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string"},
                "is_peak": {"type": "boolean"},
                "input_tokens": {"type": "integer", "minimum": 0},
                "cache_read_tokens": {"type": "integer", "minimum": 0},
                "cache_write_tokens": {"type": "integer", "minimum": 0},
                "output_tokens": {"type": "integer", "minimum": 0},
                "messages": {"type": "array", "items": {"type": "object"}},
                "rate_card": {"type": "object"},
            },
        },
    },
    {
        "name": "meter_detect_bloat",
        "description": "Detect oversized tool outputs, duplicates, heavy schemas, stale turns, and occupancy pressure, returning prioritized pruning advice.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string"},
                "context_window": {"type": "integer", "minimum": 1},
                "system_prompt": {"type": "string"},
                "tool_schemas": {"type": "array", "items": {"type": "object"}},
                "cache_read_tokens": {"type": "integer", "minimum": 0},
                "messages": {"type": "array", "items": {"type": "object"}},
                "thresholds": {"type": "object"},
            },
        },
    },
    {
        "name": "meter_report",
        "description": "Generate a combined context meter report including composition breakdown, evolution curve, cost estimate, health score, and pruning plan.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string"},
                "context_window": {"type": "integer", "minimum": 1},
                "is_peak": {"type": "boolean"},
                "system_prompt": {"type": "string"},
                "tool_schemas": {"type": "array", "items": {"type": "object"}},
                "cache_read_tokens": {"type": "integer", "minimum": 0},
                "cache_write_tokens": {"type": "integer", "minimum": 0},
                "output_tokens": {"type": "integer", "minimum": 0},
                "messages": {"type": "array", "items": {"type": "object"}},
                "steps": {"type": "array", "items": {"type": "object"}},
                "rate_card": {"type": "object"},
                "thresholds": {"type": "object"},
            },
        },
    },
    {
        "name": "meter_list_profiles",
        "description": "List built-in neutral context window and per-1M-token USD pricing profiles.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name and return a JSON-serializable dict."""
    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be a JSON object")

    if name == "meter_breakdown":
        return analyze_breakdown(args)
    if name == "meter_evolution":
        return analyze_evolution(args)
    if name == "meter_estimate_cost":
        return estimate_cost(args)
    if name == "meter_detect_bloat":
        return detect_bloat(args)
    if name == "meter_report":
        return build_report(args)
    if name == "meter_list_profiles":
        return list_pricing_profiles()
    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(
        prog=PLUGIN_ID,
        description="SuperAI Context Meter CLI — inspect token composition, evolution, cost, and bloat.",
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
