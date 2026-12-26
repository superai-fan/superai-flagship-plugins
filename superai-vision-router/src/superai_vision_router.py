"""Capability-aware multimodal vision router and pure-stdlib pixel utilities.

Zero-trust Python 3.12 implementation with strict local-only privacy gating,
latency-weighted fallback selection, per-backend circuit breakers, structured
failure classification, and pixel crop / color histogram / diff grid tools.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

PLUGIN_ID = "superai-vision-router"
PLUGIN_VERSION = "1.0.0"

FAILURE_KINDS = (
    "AUTH",
    "RATE_LIMIT",
    "TIMEOUT",
    "SERVER",
    "INVALID_REQUEST",
    "NETWORK",
    "QUOTA",
    "REGION",
    "POLICY",
    "NO_ADAPTER",
    "REPETITION",
    "OTHER",
)

DEFAULT_COOLDOWNS: dict[str, int] = {
    "AUTH": 3600,
    "RATE_LIMIT": 60,
    "QUOTA": 1800,
    "TIMEOUT": 45,
    "SERVER": 30,
    "NETWORK": 30,
    "REGION": 3600,
    "POLICY": 1800,
    "NO_ADAPTER": 3600,
    "INVALID_REQUEST": 0,
    "REPETITION": 15,
    "OTHER": 20,
}

_STATUS_TO_KIND: dict[int, str] = {
    400: "INVALID_REQUEST",
    401: "AUTH",
    402: "QUOTA",
    403: "AUTH",
    404: "INVALID_REQUEST",
    422: "INVALID_REQUEST",
    429: "RATE_LIMIT",
}

_CODE_TO_KIND: dict[str, str] = {
    "AUTH": "AUTH",
    "UNAUTHORIZED": "AUTH",
    "RATE_LIMIT": "RATE_LIMIT",
    "TIMEOUT": "TIMEOUT",
    "TRANSPORT": "NETWORK",
    "NETWORK": "NETWORK",
    "SERVER": "SERVER",
    "EMPTY_RESPONSE": "SERVER",
    "INVALID_REQUEST": "INVALID_REQUEST",
    "NO_ADAPTER": "NO_ADAPTER",
    "QUOTA": "QUOTA",
    "REGION": "REGION",
    "POLICY": "POLICY",
    "REPETITION": "REPETITION",
}

_MESSAGE_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("AUTH", ("unauthorized", "invalid api key", "forbidden", "authentication failed")),
    ("RATE_LIMIT", ("rate limit", "too many requests", "throttl")),
    ("QUOTA", ("insufficient", "balance", "credits", "billing quota")),
    ("TIMEOUT", ("timeout", "timed out", "deadline exceeded", "aborted")),
    ("REGION", ("not available in your region", "prohibited region", "unsupported region")),
    ("POLICY", ("terms of service", "content policy", "safety block")),
    ("NO_ADAPTER", ("no adapter registered", "adapter not found", "no adapter for provider")),
    ("REPETITION", ("repetition loop", "degenerate loop")),
    ("INVALID_REQUEST", ("does not support image", "invalid model", "no such model", "unsupported content")),
    ("NETWORK", ("connection reset", "name resolution", "network unreachable", "dns failure")),
    ("SERVER", ("bad gateway", "service unavailable", "internal server error")),
)

_DO_NOT_RETRY_KINDS = frozenset({"AUTH", "QUOTA", "REGION", "POLICY", "NO_ADAPTER"})
_TERMINAL_MARKS = (".", "!", "?", "。")


@dataclass
class BreakerRecord:
    """State snapshot for a single vision backend circuit breaker."""

    backend_id: str
    state: str = "closed"
    last_kind: str = ""
    failures: int = 0
    credential_fingerprint: str = ""
    opened_at: float = 0.0
    cooldown_until: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _ensure_punctuation(text: str) -> str:
    cleaned = str(text).strip()
    if not cleaned:
        return ""
    return cleaned if cleaned.endswith(_TERMINAL_MARKS) else f"{cleaned}."


def _extract_http_5xx(message: str) -> int | None:
    lowered = message[:2048].lower()
    idx = 0
    n = len(lowered)
    while idx < n:
        pos = lowered.find("http", idx)
        if pos == -1:
            break
        cursor = pos + 4
        while cursor < n and lowered[cursor] in " /:=#-":
            cursor += 1
        if cursor + 3 <= n and lowered[cursor] == "5" and lowered[cursor + 1 : cursor + 3].isdigit():
            end = cursor + 3
            if end == n or not lowered[end].isalnum():
                return int(lowered[cursor:end])
        idx = pos + 4
    return None


def classify_failure(
    *,
    status: int | str | None = None,
    code: str | None = None,
    message: str = "",
    retry_after_seconds: int | float | None = None,
) -> dict[str, Any]:
    """Classify a backend error into a structured taxonomy with retry guidance."""
    kind: str | None = None
    numeric_status: int | None = None

    if isinstance(status, int) and 100 <= status <= 599:
        numeric_status = status
    elif isinstance(status, str) and len(status) == 3 and status.isdigit():
        parsed = int(status)
        if 100 <= parsed <= 599:
            numeric_status = parsed

    if numeric_status is not None:
        if numeric_status in _STATUS_TO_KIND:
            kind = _STATUS_TO_KIND[numeric_status]
        elif numeric_status >= 500:
            kind = "SERVER"

    if kind is None and isinstance(code, str) and code.strip():
        kind = _CODE_TO_KIND.get(code.strip().upper())

    text_lower = str(message or "")[:2048].lower()
    if kind is None and text_lower:
        if _extract_http_5xx(text_lower) is not None:
            kind = "SERVER"
        else:
            for candidate_kind, needles in _MESSAGE_HINTS:
                if any(needle in text_lower for needle in needles):
                    kind = candidate_kind
                    break

    if kind is None:
        kind = "OTHER"

    cooldown = DEFAULT_COOLDOWNS.get(kind, 20)
    if kind == "RATE_LIMIT" and isinstance(retry_after_seconds, (int, float)) and retry_after_seconds > 0:
        cooldown = max(5, min(int(retry_after_seconds), 3600))

    retry_provider = kind in {"TIMEOUT", "SERVER", "NETWORK"}
    advance_fallback = kind != "INVALID_REQUEST"
    do_not_retry_turn = kind in _DO_NOT_RETRY_KINDS

    advice_map = {
        "AUTH": "Verify backend credentials; do not retry unchanged credentials this turn.",
        "RATE_LIMIT": f"Advance to next fallback backend and wait {cooldown}s before probing again.",
        "QUOTA": "Backend quota exhausted; switch backend or replenish account balance.",
        "TIMEOUT": "Shared task deadline exceeded; advance to a lower-latency backend.",
        "SERVER": "Upstream server failure; advance to the next healthy fallback.",
        "NETWORK": "Transport unreachable; check local route or use a local backend.",
        "REGION": "Backend unavailable in current region; disable or move down the fallback chain.",
        "POLICY": "Request rejected by backend policy; avoid retrying identical input.",
        "INVALID_REQUEST": "Payload or capability mismatch; inspect image bounds and format.",
        "NO_ADAPTER": "No adapter registered for this backend identifier.",
        "REPETITION": "Degenerate output detected; switch backend or lower sampling temperature.",
        "OTHER": "Unexpected backend error; advance to next fallback and record diagnostics.",
    }

    return {
        "kind": kind,
        "status": numeric_status,
        "retry_same_backend": retry_provider,
        "advance_fallback": advance_fallback,
        "do_not_retry_turn": do_not_retry_turn,
        "cooldown_seconds": cooldown,
        "advice": _ensure_punctuation(advice_map[kind]),
    }


class CircuitBreakerStore:
    """Per-backend circuit breaker manager with optional atomic JSON persistence."""

    def __init__(self, state_path: Path | None = None) -> None:
        self.state_path = state_path
        self._records: dict[str, BreakerRecord] = {}
        if state_path is not None and state_path.exists():
            self._load()

    def _load(self) -> None:
        if self.state_path is None:
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return
        backends = raw.get("backends", {}) if isinstance(raw, dict) else {}
        if not isinstance(backends, dict):
            return
        for backend_id, item in backends.items():
            if not isinstance(item, dict):
                continue
            self._records[str(backend_id)] = BreakerRecord(
                backend_id=str(backend_id),
                state=str(item.get("state", "closed")),
                last_kind=str(item.get("last_kind", "")),
                failures=int(item.get("failures", 0)),
                credential_fingerprint=str(item.get("credential_fingerprint", "")),
                opened_at=float(item.get("opened_at", 0.0)),
                cooldown_until=float(item.get("cooldown_until", 0.0)),
                reason=str(item.get("reason", "")),
            )

    def _save(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "1.0",
            "updated_at": _utc_now_iso(),
            "backends": {bid: rec.to_dict() for bid, rec in sorted(self._records.items())},
        }
        tmp_path = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp_path, self.state_path)

    def is_available(
        self,
        backend_id: str,
        now: float | None = None,
        credential_fingerprint: str = "",
    ) -> tuple[bool, str]:
        ts = time.time() if now is None else float(now)
        rec = self._records.get(backend_id)
        if rec is None or rec.state == "closed":
            return True, "closed"
        if (
            rec.last_kind == "AUTH"
            and credential_fingerprint
            and rec.credential_fingerprint
            and rec.credential_fingerprint != credential_fingerprint
        ):
            rec.state = "closed"
            rec.cooldown_until = 0.0
            rec.reason = "credential_rotated"
            self._save()
            return True, "credential_rotated"
        if ts >= rec.cooldown_until:
            rec.state = "half_open"
            return True, "half_open"
        remaining = max(1, int(rec.cooldown_until - ts))
        return False, f"open:{rec.last_kind}:{remaining}s"

    def record_failure(
        self,
        backend_id: str,
        failure_info: dict[str, Any],
        now: float | None = None,
        credential_fingerprint: str = "",
    ) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        kind = str(failure_info.get("kind", "OTHER"))
        cooldown = int(failure_info.get("cooldown_seconds", DEFAULT_COOLDOWNS.get(kind, 20)))
        rec = self._records.get(backend_id) or BreakerRecord(backend_id=backend_id)
        rec.failures += 1
        rec.last_kind = kind
        rec.reason = str(failure_info.get("advice", ""))
        if credential_fingerprint:
            rec.credential_fingerprint = credential_fingerprint
        if cooldown > 0:
            rec.state = "open"
            rec.opened_at = ts
            rec.cooldown_until = ts + cooldown
        self._records[backend_id] = rec
        self._save()
        return rec.to_dict()

    def record_success(self, backend_id: str) -> dict[str, Any]:
        rec = BreakerRecord(backend_id=backend_id, state="closed", failures=0)
        self._records[backend_id] = rec
        self._save()
        return rec.to_dict()

    def reset(self, backend_id: str | None = None) -> None:
        if backend_id:
            self._records.pop(backend_id, None)
        else:
            self._records.clear()
        self._save()

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        items: list[dict[str, Any]] = []
        for bid in sorted(self._records):
            rec = self._records[bid]
            entry = rec.to_dict()
            entry["remaining_seconds"] = max(0, int(rec.cooldown_until - ts)) if rec.state == "open" else 0
            items.append(entry)
        return {"count": len(items), "backends": items}


def plan_ocr_chunks(
    image_height: int,
    chunk_height: int = 1200,
    overlap: int = 120,
) -> dict[str, Any]:
    """Compute overlapping vertical chunk slices for long-screenshot OCR."""
    if image_height <= 0:
        return {"ok": False, "error": "image_height must be positive."}
    ch = max(64, int(chunk_height))
    ov = max(0, min(int(overlap), ch // 2))
    step = ch - ov
    chunks: list[dict[str, int]] = []
    y = 0
    index = 0
    while y < image_height:
        y2 = min(image_height, y + ch)
        chunks.append({"index": index, "y1": y, "y2": y2, "height": y2 - y})
        if y2 >= image_height:
            break
        y += step
        index += 1
    return {
        "ok": True,
        "image_height": image_height,
        "chunk_height": ch,
        "overlap": ov,
        "chunk_count": len(chunks),
        "chunks": chunks,
    }


def _backend_score(backend: dict[str, Any], task: str) -> float:
    caps = backend.get("capabilities", {})
    cap_score = float(caps.get(task, 0.5)) if isinstance(caps, dict) else 0.5
    latency_ms = max(10.0, float(backend.get("latency_ms", 500.0)))
    success_rate = max(0.0, min(1.0, float(backend.get("success_rate", 0.95))))
    # Higher capability & success rate win; lower latency adds a smooth bonus.
    latency_factor = 1.0 / (1.0 + latency_ms / 1000.0)
    return round((cap_score * 0.60 + success_rate * 0.25 + latency_factor * 0.15) * 100.0, 3)


def route_vision_request(
    *,
    task: str = "general",
    backends: list[dict[str, Any]],
    local_only: bool = True,
    mode: str = "auto",
    failed_this_turn: list[str] | None = None,
    breaker_store: CircuitBreakerStore | None = None,
    min_capability: float = 0.0,
    now: float | None = None,
) -> dict[str, Any]:
    """Select an ordered fallback chain honoring privacy, breakers, and latency."""
    normalized_task = str(task or "general").strip().lower()
    normalized_mode = "ordered" if str(mode).lower() == "ordered" else "auto"
    failed_set = {str(x) for x in (failed_this_turn or [])}
    store = breaker_store or CircuitBreakerStore()

    eligible: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for index, backend in enumerate(backends):
        if not isinstance(backend, dict) or not backend.get("id"):
            continue
        bid = str(backend["id"])
        is_local = bool(backend.get("is_local", False))
        enabled = bool(backend.get("enabled", True))
        caps = backend.get("capabilities", {}) if isinstance(backend.get("capabilities"), dict) else {}
        cap_score = float(caps.get(normalized_task, 0.5)) if normalized_task in caps or not caps else 0.0
        fingerprint = str(backend.get("credential_fingerprint", ""))

        if not enabled:
            skipped.append({"id": bid, "reason": "disabled"})
            continue
        if local_only and not is_local:
            skipped.append({"id": bid, "reason": "local_only_blocked"})
            continue
        if bid in failed_set:
            skipped.append({"id": bid, "reason": "failed_this_turn"})
            continue
        if cap_score < float(min_capability):
            skipped.append({"id": bid, "reason": "capability_below_threshold", "capability": cap_score})
            continue

        available, breaker_state = store.is_available(bid, now=now, credential_fingerprint=fingerprint)
        if not available:
            skipped.append({"id": bid, "reason": "breaker_open", "detail": breaker_state})
            continue

        score = _backend_score(backend, normalized_task)
        eligible.append(
            {
                "id": bid,
                "is_local": is_local,
                "latency_ms": int(backend.get("latency_ms", 500)),
                "capability_score": round(cap_score, 3),
                "routing_score": score,
                "breaker_state": breaker_state,
                "configured_index": index,
            }
        )

    if normalized_mode == "auto":
        eligible.sort(key=lambda item: (-item["routing_score"], item["latency_ms"], item["configured_index"]))
    else:
        eligible.sort(key=lambda item: item["configured_index"])

    egress_warning = any(not item["is_local"] for item in eligible)
    if not eligible:
        blocked_for_privacy = (
            local_only
            and any(s["reason"] == "local_only_blocked" for s in skipped)
            and not any(s["reason"] in {"failed_this_turn", "breaker_open"} for s in skipped)
        )
        code = "PRIVACY_BLOCKED" if blocked_for_privacy else "VISION_BACKEND_UNAVAILABLE_THIS_TURN"
        return {
            "ok": False,
            "plugin": PLUGIN_ID,
            "code": code,
            "task": normalized_task,
            "mode": normalized_mode,
            "local_only": local_only,
            "image_egress_possible": False,
            "primary": None,
            "fallback_chain": [],
            "skipped": skipped,
            "advice": (
                "No local backend is available under strict local_only privacy mode."
                if blocked_for_privacy
                else "All eligible vision backends are unavailable this turn; continue with text context."
            ),
        }

    return {
        "ok": True,
        "plugin": PLUGIN_ID,
        "task": normalized_task,
        "mode": normalized_mode,
        "local_only": local_only,
        "image_egress_possible": egress_warning,
        "primary": eligible[0]["id"],
        "fallback_chain": eligible,
        "skipped": skipped,
    }


def crop_region(
    *,
    width: int,
    height: int,
    region: list[int] | tuple[int, ...],
    source_width: int | None = None,
    source_height: int | None = None,
    pixels: list[list[list[int]]] | None = None,
) -> dict[str, Any]:
    """Validate, optionally rescale, and slice a bounding box [x1, y1, x2, y2]."""
    if width <= 0 or height <= 0:
        return {"ok": False, "error": "Target width and height must be positive."}
    if not isinstance(region, (list, tuple)) or len(region) != 4:
        return {"ok": False, "error": "region must contain exactly 4 coordinates [x1, y1, x2, y2]."}

    x1, y1, x2, y2 = (float(region[0]), float(region[1]), float(region[2]), float(region[3]))
    if source_width and source_height and source_width > 0 and source_height > 0:
        sx = width / float(source_width)
        sy = height / float(source_height)
        x1, x2 = x1 * sx, x2 * sx
        y1, y2 = y1 * sy, y2 * sy

    ix1 = max(0, min(width - 1, int(round(min(x1, x2)))))
    iy1 = max(0, min(height - 1, int(round(min(y1, y2)))))
    ix2 = max(ix1 + 1, min(width, int(round(max(x1, x2)))))
    iy2 = max(iy1 + 1, min(height, int(round(max(y1, y2)))))

    result: dict[str, Any] = {
        "ok": True,
        "box": [ix1, iy1, ix2, iy2],
        "crop_width": ix2 - ix1,
        "crop_height": iy2 - iy1,
        "area_ratio": round(((ix2 - ix1) * (iy2 - iy1)) / float(width * height), 4),
    }

    if isinstance(pixels, list):
        sliced = [row[ix1:ix2] for row in pixels[iy1:iy2]]
        result["pixels"] = sliced
    return result


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, b)):02X}"


def _luminance(r: int, g: int, b: int) -> float:
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def color_histogram(
    *,
    pixels: list[list[int]] | list[list[list[int]]],
    top: int = 8,
    quantize_step: int = 16,
) -> dict[str, Any]:
    """Compute dominant quantized hex colors and luminance summary from RGB pixels."""
    step = max(1, min(int(quantize_step), 64))
    flat: list[tuple[int, int, int]] = []
    for entry in pixels:
        if not isinstance(entry, list) or not entry:
            continue
        if isinstance(entry[0], list):
            for px in entry:
                if isinstance(px, list) and len(px) >= 3:
                    flat.append((int(px[0]), int(px[1]), int(px[2])))
        elif len(entry) >= 3:
            flat.append((int(entry[0]), int(entry[1]), int(entry[2])))

    if not flat:
        return {"ok": False, "error": "No valid RGB pixels provided."}

    counts: Counter[tuple[int, int, int]] = Counter()
    lum_total = 0.0
    for r, g, b in flat:
        qr = min(255, (max(0, r) // step) * step)
        qg = min(255, (max(0, g) // step) * step)
        qb = min(255, (max(0, b) // step) * step)
        counts[(qr, qg, qb)] += 1
        lum_total += _luminance(r, g, b)

    total = len(flat)
    top_n = max(1, min(int(top), 32))
    palette = [
        {
            "hex": _rgb_to_hex(rgb[0], rgb[1], rgb[2]),
            "rgb": list(rgb),
            "count": cnt,
            "share": round(cnt / total, 4),
        }
        for rgb, cnt in counts.most_common(top_n)
    ]
    avg_lum = round(lum_total / total, 2)
    return {
        "ok": True,
        "total_pixels": total,
        "unique_buckets": len(counts),
        "avg_luminance": avg_lum,
        "polarity": "light" if avg_lum >= 128.0 else "dark",
        "dominant": palette,
    }


def pixel_diff_grid(
    *,
    original: list[list[list[int]]],
    rebuilt: list[list[list[int]]],
    threshold: int = 16,
    grid_n: int = 8,
    top_regions: int = 5,
) -> dict[str, Any]:
    """Compare two RGB pixel grids and report worst grid_n x grid_n diff cells."""
    if not original or not rebuilt:
        return {"ok": False, "error": "Both original and rebuilt pixel grids must be non-empty."}
    h = len(original)
    w = len(original[0]) if isinstance(original[0], list) else 0
    if h == 0 or w == 0 or len(rebuilt) != h or len(rebuilt[0]) != w:
        return {"ok": False, "error": "Original and rebuilt grids must have identical non-zero dimensions."}

    tol = max(0, int(threshold))
    gn = max(1, min(int(grid_n), min(h, w)))
    diff_pixels = 0
    cell_totals: dict[tuple[int, int], int] = {}
    cell_diffs: dict[tuple[int, int], int] = {}

    for y in range(h):
        gy = min(gn - 1, (y * gn) // h)
        row_a = original[y]
        row_b = rebuilt[y]
        for x in range(w):
            gx = min(gn - 1, (x * gn) // w)
            key = (gx, gy)
            cell_totals[key] = cell_totals.get(key, 0) + 1
            pa = row_a[x]
            pb = row_b[x]
            delta = max(abs(int(pa[0]) - int(pb[0])), abs(int(pa[1]) - int(pb[1])), abs(int(pa[2]) - int(pb[2])))
            if delta > tol:
                diff_pixels += 1
                cell_diffs[key] = cell_diffs.get(key, 0) + 1

    total = h * w
    worst = []
    for (gx, gy), total_in_cell in cell_totals.items():
        d_in_cell = cell_diffs.get((gx, gy), 0)
        if d_in_cell == 0:
            continue
        worst.append(
            {
                "cell": [gx, gy],
                "diff_pixels": d_in_cell,
                "total_pixels": total_in_cell,
                "diff_ratio": round(d_in_cell / total_in_cell, 4),
            }
        )
    worst.sort(key=lambda item: (-item["diff_ratio"], -item["diff_pixels"], item["cell"]))

    return {
        "ok": True,
        "width": w,
        "height": h,
        "threshold": tol,
        "grid_n": gn,
        "diff_pixels": diff_pixels,
        "total_pixels": total,
        "diff_ratio": round(diff_pixels / total, 4),
        "diff_percent": round((diff_pixels / total) * 100.0, 2),
        "worst_regions": worst[: max(1, int(top_regions))],
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "vision_route_plan",
        "description": "Plan a privacy-enforced, capability- and latency-weighted fallback chain across vision backends.",
        "inputSchema": {
            "type": "object",
            "required": ["backends"],
            "properties": {
                "task": {"type": "string", "default": "general"},
                "backends": {"type": "array", "items": {"type": "object"}},
                "local_only": {"type": "boolean", "default": True},
                "mode": {"type": "string", "enum": ["auto", "ordered"], "default": "auto"},
                "failed_this_turn": {"type": "array", "items": {"type": "string"}},
                "state_path": {"type": "string"},
                "min_capability": {"type": "number", "default": 0.0},
                "ocr_image_height": {"type": "integer"},
                "ocr_chunk_height": {"type": "integer", "default": 1200},
                "ocr_overlap": {"type": "integer", "default": 120},
            },
        },
    },
    {
        "name": "vision_breaker_status",
        "description": "Inspect, record failure/success, or reset per-backend circuit breakers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "record_failure", "record_success", "reset"],
                    "default": "status",
                },
                "backend_id": {"type": "string"},
                "state_path": {"type": "string"},
                "failure": {"type": "object"},
                "credential_fingerprint": {"type": "string"},
            },
        },
    },
    {
        "name": "vision_classify_failure",
        "description": "Classify a vision backend failure into a structured taxonomy with cooldown and retry guidance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": ["integer", "string"]},
                "code": {"type": "string"},
                "message": {"type": "string", "default": ""},
                "retry_after_seconds": {"type": "number"},
            },
        },
    },
    {
        "name": "vision_crop_region",
        "description": "Validate, rescale across coordinate frames, and optionally slice a pixel bounding box [x1, y1, x2, y2].",
        "inputSchema": {
            "type": "object",
            "required": ["width", "height", "region"],
            "properties": {
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "region": {"type": "array", "items": {"type": "number"}},
                "source_width": {"type": "integer"},
                "source_height": {"type": "integer"},
                "pixels": {"type": "array"},
            },
        },
    },
    {
        "name": "vision_color_histogram",
        "description": "Compute dominant quantized hex colors, shares, and luminance polarity from RGB pixel rows.",
        "inputSchema": {
            "type": "object",
            "required": ["pixels"],
            "properties": {
                "pixels": {"type": "array"},
                "top": {"type": "integer", "default": 8},
                "quantize_step": {"type": "integer", "default": 16},
            },
        },
    },
    {
        "name": "vision_pixel_diff",
        "description": "Compare two RGB pixel grids and return overall diff ratio plus worst grid_n x grid_n hotspot regions.",
        "inputSchema": {
            "type": "object",
            "required": ["original", "rebuilt"],
            "properties": {
                "original": {"type": "array"},
                "rebuilt": {"type": "array"},
                "threshold": {"type": "integer", "default": 16},
                "grid_n": {"type": "integer", "default": 8},
                "top_regions": {"type": "integer", "default": 5},
            },
        },
    },
]


def _handle_breaker(args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "status").lower()
    state_raw = args.get("state_path")
    store = CircuitBreakerStore(Path(state_raw) if isinstance(state_raw, str) and state_raw else None)
    backend_id = str(args.get("backend_id") or "").strip()

    if action == "status":
        snap = store.snapshot()
        return {"ok": True, "plugin": PLUGIN_ID, **snap}
    if action == "reset":
        store.reset(backend_id or None)
        return {"ok": True, "plugin": PLUGIN_ID, "reset": backend_id or "all", **store.snapshot()}
    if not backend_id:
        return {"ok": False, "error": "backend_id is required for this breaker action."}
    if action == "record_success":
        rec = store.record_success(backend_id)
        return {"ok": True, "plugin": PLUGIN_ID, "record": rec}
    if action == "record_failure":
        raw_failure = args.get("failure") if isinstance(args.get("failure"), dict) else {}
        classified = classify_failure(
            status=raw_failure.get("status"),
            code=raw_failure.get("code"),
            message=str(raw_failure.get("message", "")),
            retry_after_seconds=raw_failure.get("retry_after_seconds"),
        )
        rec = store.record_failure(
            backend_id,
            classified,
            credential_fingerprint=str(args.get("credential_fingerprint", "")),
        )
        return {"ok": True, "plugin": PLUGIN_ID, "classification": classified, "record": rec}
    return {"ok": False, "error": f"Unknown breaker action: {action}"}


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "vision_route_plan":
        backends = args.get("backends")
        if not isinstance(backends, list):
            return {"ok": False, "error": "backends must be a list of backend dicts."}
        state_raw = args.get("state_path")
        store = CircuitBreakerStore(Path(state_raw) if isinstance(state_raw, str) and state_raw else None)
        plan = route_vision_request(
            task=str(args.get("task", "general")),
            backends=backends,
            local_only=bool(args.get("local_only", True)),
            mode=str(args.get("mode", "auto")),
            failed_this_turn=args.get("failed_this_turn") if isinstance(args.get("failed_this_turn"), list) else None,
            breaker_store=store,
            min_capability=float(args.get("min_capability", 0.0)),
        )
        if isinstance(args.get("ocr_image_height"), int) and args["ocr_image_height"] > 0:
            plan["ocr_chunks"] = plan_ocr_chunks(
                image_height=args["ocr_image_height"],
                chunk_height=int(args.get("ocr_chunk_height", 1200)),
                overlap=int(args.get("ocr_overlap", 120)),
            )
        return plan
    if name == "vision_breaker_status":
        return _handle_breaker(args)
    if name == "vision_classify_failure":
        return {
            "ok": True,
            "plugin": PLUGIN_ID,
            **classify_failure(
                status=args.get("status"),
                code=args.get("code"),
                message=str(args.get("message", "")),
                retry_after_seconds=args.get("retry_after_seconds"),
            ),
        }
    if name == "vision_crop_region":
        return crop_region(
            width=int(args.get("width", 0)),
            height=int(args.get("height", 0)),
            region=args.get("region", []),
            source_width=int(args["source_width"]) if args.get("source_width") else None,
            source_height=int(args["source_height"]) if args.get("source_height") else None,
            pixels=args.get("pixels") if isinstance(args.get("pixels"), list) else None,
        )
    if name == "vision_color_histogram":
        pixels = args.get("pixels")
        if not isinstance(pixels, list):
            return {"ok": False, "error": "pixels must be a list of RGB rows or tuples."}
        return color_histogram(
            pixels=pixels,
            top=int(args.get("top", 8)),
            quantize_step=int(args.get("quantize_step", 16)),
        )
    if name == "vision_pixel_diff":
        original = args.get("original")
        rebuilt = args.get("rebuilt")
        if not isinstance(original, list) or not isinstance(rebuilt, list):
            return {"ok": False, "error": "original and rebuilt must be 3D RGB pixel grids."}
        return pixel_diff_grid(
            original=original,
            rebuilt=rebuilt,
            threshold=int(args.get("threshold", 16)),
            grid_n=int(args.get("grid_n", 8)),
            top_regions=int(args.get("top_regions", 5)),
        )
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Vision Router CLI")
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
