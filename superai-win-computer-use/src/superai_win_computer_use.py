"""SuperAI Windows Computer Use — pure stdlib safe desktop automation bridge.

Abstracts desktop observation and guarded input planning behind backend labels
(`win-uia-backend`, `win-input-bridge`, `ocr-engine`) with zero shell execution,
zero foreign-function bindings, and zero network imports.

Capabilities:
- Multi-monitor DPI scaling and screenshot pixel -> screen coordinate conversion
- UIA element tree traversal with depth/node caps and 5-minute runtime ID TTL cache
- Exact & fuzzy OCR bounding-box matching returning center click coordinates
- Screenshot capture region planner with downscale factor and grid tiling
- Action envelope builder with blocked-window & sensitive-window confirmation gates
- Quiet-lease classification, per-window rate limiting, dry-run executor & audit ledger
"""

from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sys
import time
from typing import Any

PLUGIN_ID = "superai-win-computer-use"
PLUGIN_VERSION = "1.0.0"

BACKEND_UIA = "win-uia-backend"
BACKEND_INPUT = "win-input-bridge"
BACKEND_OCR = "ocr-engine"

SUPPORTED_ACTIONS: tuple[str, ...] = (
    "click",
    "double_click",
    "right_click",
    "type",
    "scroll",
    "hotkey",
    "focus",
    "window_resize",
    "drag",
)

QUIET_ACTIONS: frozenset[str] = frozenset({"observe", "ocr_match", "plan_capture", "scale_coords", "focus"})
RUNTIME_ID_TTL_SEC = 300.0
DEFAULT_MAX_DEPTH = 12
DEFAULT_NODE_CAP = 200
DEFAULT_RATE_LIMIT_PER_MIN = 30

_BLOCKED_WINDOW_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\buac\b|elevation|admin\s+auth|security\s+prompt", re.I),
    re.compile(r"password\s+manager|secret\s+reveal|credential\s+dialog|vault\s+unlock", re.I),
    re.compile(r"sandbox\s+approval|approval\s+policy|terminal\s+approval", re.I),
)

_CONFIRM_WINDOW_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bbank|\bpayment|\bcheckout|\btransfer|\bbilling|\bpurchase", re.I),
    re.compile(r"privacy\s+settings|account\s+settings|security\s+settings|admin\s+console", re.I),
    re.compile(r"send\s+email|mail\s+compose|publish\s+dialog|delete\s+confirmation", re.I),
)

_DEFAULT_MONITORS: list[dict[str, Any]] = [
    {"index": 0, "name": "primary", "x": 0, "y": 0, "width": 1920, "height": 1080, "dpi_scale": 1.0, "primary": True}
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now_sec() -> float:
    return round(time.time(), 3)


def clamp_to_rect(x: float, y: float, rect: dict[str, Any]) -> dict[str, int]:
    rx = int(rect.get("x", 0))
    ry = int(rect.get("y", 0))
    rw = max(1, int(rect.get("width", 1920)))
    rh = max(1, int(rect.get("height", 1080)))
    cx = max(rx, min(rx + rw - 1, int(round(x))))
    cy = max(ry, min(ry + rh - 1, int(round(y))))
    return {"x": cx, "y": cy}


def scale_point(
    x: float,
    y: float,
    *,
    source_scale: float = 1.0,
    target_scale: float = 1.0,
    monitor: dict[str, Any] | None = None,
    clamp: bool = True,
) -> dict[str, Any]:
    """Convert point coordinates between logical/physical DPI spaces."""
    s_in = max(0.25, float(source_scale))
    s_out = max(0.25, float(target_scale))
    ratio = s_out / s_in
    mon = monitor or _DEFAULT_MONITORS[0]
    ox = float(mon.get("x", 0))
    oy = float(mon.get("y", 0))
    scaled_x = ox + (float(x) - ox) * ratio
    scaled_y = oy + (float(y) - oy) * ratio
    if clamp:
        pt = clamp_to_rect(
            scaled_x,
            scaled_y,
            {
                "x": ox,
                "y": oy,
                "width": max(1, int(round(float(mon.get("width", 1920)) * ratio))),
                "height": max(1, int(round(float(mon.get("height", 1080)) * ratio))),
            },
        )
    else:
        pt = {"x": int(round(scaled_x)), "y": int(round(scaled_y))}
    return {
        "x": pt["x"],
        "y": pt["y"],
        "source_scale": s_in,
        "target_scale": s_out,
        "ratio": round(ratio, 4),
        "monitor_index": int(mon.get("index", 0)),
    }


def map_image_to_screen(
    image_x: float,
    image_y: float,
    bounds: dict[str, Any],
    image_scale: float = 1.0,
) -> dict[str, Any]:
    """Map screenshot image pixel coordinates back to virtual desktop screen space."""
    scale = max(0.05, float(image_scale))
    ox = float(bounds.get("x", 0))
    oy = float(bounds.get("y", 0))
    sx = ox + float(image_x) / scale
    sy = oy + float(image_y) / scale
    clamped = clamp_to_rect(sx, sy, bounds)
    return {
        "screen_x": clamped["x"],
        "screen_y": clamped["y"],
        "image_x": float(image_x),
        "image_y": float(image_y),
        "image_scale": scale,
    }


def classify_window_safety(window_title: str, app_name: str = "") -> dict[str, Any]:
    """Classify target window into allow, confirm, or blocked safety tier."""
    combined = f"{window_title or ''} {app_name or ''}".strip()
    for pat in _BLOCKED_WINDOW_PATTERNS:
        if pat.search(combined):
            return {"tier": "blocked", "code": "E_BLOCKED_WINDOW", "reason": f"Automation blocked on sensitive window: {combined!r}"}
    for pat in _CONFIRM_WINDOW_PATTERNS:
        if pat.search(combined):
            return {"tier": "confirm", "code": "E_CONFIRM_REQUIRED", "reason": f"Explicit confirm=True required for window: {combined!r}"}
    return {"tier": "allow", "code": "OK", "reason": "Window permitted under default policy."}


def match_ocr_boxes(
    boxes: list[dict[str, Any]],
    query: str,
    *,
    min_confidence: float = 0.6,
    exact: bool = False,
    bounds: dict[str, Any] | None = None,
    image_scale: float = 1.0,
) -> dict[str, Any]:
    """Match target text across OCR bounding boxes and return screen-space center points."""
    needle = str(query or "").strip().lower()
    if not needle:
        return {"ok": False, "code": "E_EMPTY_QUERY", "error": "OCR query must not be empty.", "matches": []}
    min_conf = max(0.0, min(1.0, float(min_confidence)))
    matches: list[dict[str, Any]] = []
    for box in boxes or []:
        text = str(box.get("text") or "").strip()
        conf = float(box.get("confidence", 0.0))
        if conf < min_conf or not text:
            continue
        hay = text.lower()
        hit = (hay == needle) if exact else (needle in hay or (len(needle) >= 3 and hay in needle))
        if not hit:
            continue
        bx = float(box.get("x", 0))
        by = float(box.get("y", 0))
        bw = max(1.0, float(box.get("width", 1)))
        bh = max(1.0, float(box.get("height", 1)))
        cx = bx + bw / 2.0
        cy = by + bh / 2.0
        if bounds:
            mapped = map_image_to_screen(cx, cy, bounds, image_scale=image_scale)
            screen_x, screen_y = mapped["screen_x"], mapped["screen_y"]
        else:
            screen_x, screen_y = int(round(cx)), int(round(cy))
        score = 1.0 if hay == needle else round(min(0.95, len(needle) / max(len(hay), 1)), 4)
        matches.append(
            {
                "text": text,
                "source": "ocr",
                "backend": BACKEND_OCR,
                "confidence": round(conf, 4),
                "match_score": score,
                "center": {"x": screen_x, "y": screen_y},
                "bounds": {"x": int(round(bx)), "y": int(round(by)), "width": int(round(bw)), "height": int(round(bh))},
            }
        )
    matches.sort(key=lambda m: (m["match_score"], m["confidence"]), reverse=True)
    return {
        "ok": True,
        "query": query,
        "verification": "observed" if matches else "inconclusive",
        "match_count": len(matches),
        "matches": matches,
    }


def plan_capture_region(
    mode: str = "active_window",
    *,
    monitor: dict[str, Any] | None = None,
    window_bounds: dict[str, Any] | None = None,
    crop: dict[str, Any] | None = None,
    max_dim: int = 1280,
    tile_size: int = 0,
) -> dict[str, Any]:
    """Compute bounded capture region, downscale factor, and optional tile grid."""
    mon = monitor or _DEFAULT_MONITORS[0]
    mode_norm = str(mode or "active_window").strip().lower()
    if mode_norm == "full_screen":
        rect = {"x": int(mon["x"]), "y": int(mon["y"]), "width": int(mon["width"]), "height": int(mon["height"])}
    elif mode_norm == "monitor":
        rect = {"x": int(mon["x"]), "y": int(mon["y"]), "width": int(mon["width"]), "height": int(mon["height"])}
    elif mode_norm == "crop" and crop:
        cx = max(int(mon["x"]), int(crop.get("x", mon["x"])))
        cy = max(int(mon["y"]), int(crop.get("y", mon["y"])))
        cw = max(1, min(int(mon["x"]) + int(mon["width"]) - cx, int(crop.get("width", mon["width"]))))
        ch = max(1, min(int(mon["y"]) + int(mon["height"]) - cy, int(crop.get("height", mon["height"]))))
        rect = {"x": cx, "y": cy, "width": cw, "height": ch}
    elif window_bounds:
        wx = int(window_bounds.get("x", mon["x"]))
        wy = int(window_bounds.get("y", mon["y"]))
        ww = max(1, int(window_bounds.get("width", mon["width"])))
        wh = max(1, int(window_bounds.get("height", mon["height"])))
        rect = {"x": wx, "y": wy, "width": ww, "height": wh}
    else:
        rect = {"x": int(mon["x"]), "y": int(mon["y"]), "width": int(mon["width"]), "height": int(mon["height"])}

    limit_dim = max(64, int(max_dim))
    longest = max(rect["width"], rect["height"])
    image_scale = round(min(1.0, limit_dim / longest), 4)
    out_w = max(1, int(round(rect["width"] * image_scale)))
    out_h = max(1, int(round(rect["height"] * image_scale)))

    tiles: list[dict[str, int]] = []
    if int(tile_size) >= 64:
        ts = int(tile_size)
        for ty in range(rect["y"], rect["y"] + rect["height"], ts):
            for tx in range(rect["x"], rect["x"] + rect["width"], ts):
                tiles.append(
                    {
                        "x": tx,
                        "y": ty,
                        "width": min(ts, rect["x"] + rect["width"] - tx),
                        "height": min(ts, rect["y"] + rect["height"] - ty),
                    }
                )

    return {
        "ok": True,
        "mode": mode_norm,
        "backend": BACKEND_UIA,
        "region": rect,
        "image_scale": image_scale,
        "output_size": {"width": out_w, "height": out_h},
        "pixel_count": out_w * out_h,
        "tiles": tiles,
        "quiet_lease": True,
    }


def build_action_envelope(
    action: str,
    *,
    window_title: str = "",
    app_name: str = "",
    window_id: str = "",
    element_id: str = "",
    x: float | None = None,
    y: float | None = None,
    to_x: float | None = None,
    to_y: float | None = None,
    text: str = "",
    hotkey: list[str] | str | None = None,
    scroll_delta: int = 0,
    width: int | None = None,
    height: int | None = None,
    confirm: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Build a guarded desktop action envelope enforcing window safety policies."""
    act = str(action or "").strip().lower()
    if act not in SUPPORTED_ACTIONS:
        return {"ok": False, "code": "E_UNSUPPORTED_ACTION", "error": f"Unsupported action: {act!r}"}

    safety = classify_window_safety(window_title, app_name)
    if safety["tier"] == "blocked":
        return {"ok": False, "code": safety["code"], "safety": safety, "error": safety["reason"]}
    if safety["tier"] == "confirm" and not confirm:
        return {"ok": False, "code": safety["code"], "safety": safety, "error": safety["reason"]}

    if act in ("click", "double_click", "right_click") and not element_id and (x is None or y is None):
        return {"ok": False, "code": "E_MISSING_TARGET", "error": f"Action {act!r} requires element_id or (x, y)."}
    if act == "drag" and (x is None or y is None or to_x is None or to_y is None):
        return {"ok": False, "code": "E_MISSING_TARGET", "error": "Action 'drag' requires x, y, to_x, and to_y."}
    if act == "type" and not text:
        return {"ok": False, "code": "E_EMPTY_TEXT", "error": "Action 'type' requires non-empty text."}
    if act == "window_resize" and (width is None or height is None or int(width) <= 0 or int(height) <= 0):
        return {"ok": False, "code": "E_INVALID_SIZE", "error": "Action 'window_resize' requires positive width and height."}

    keys: list[str] = []
    if act == "hotkey":
        if isinstance(hotkey, str):
            keys = [k.strip().upper() for k in hotkey.split("+") if k.strip()]
        elif isinstance(hotkey, (list, tuple)):
            keys = [str(k).strip().upper() for k in hotkey if str(k).strip()]
        if not keys:
            return {"ok": False, "code": "E_MISSING_HOTKEY", "error": "Action 'hotkey' requires at least one key."}

    backend = BACKEND_UIA if (element_id and act in ("click", "double_click", "focus", "scroll")) else BACKEND_INPUT
    quiet = act in QUIET_ACTIONS or (backend == BACKEND_UIA and not x and not y)
    payload: dict[str, Any] = {
        "action": act,
        "backend": backend,
        "window_id": window_id or None,
        "window_title": window_title or None,
        "app_name": app_name or None,
        "element_id": element_id or None,
        "position": {"x": int(round(x)), "y": int(round(y))} if (x is not None and y is not None) else None,
        "destination": {"x": int(round(to_x)), "y": int(round(to_y))} if (to_x is not None and to_y is not None) else None,
        "text_length": len(text) if act == "type" else None,
        "hotkey": keys or None,
        "scroll_delta": int(scroll_delta) if act == "scroll" else None,
        "size": {"width": int(width), "height": int(height)} if (act == "window_resize" and width and height) else None,
        "quiet_lease": quiet,
        "dry_run": bool(dry_run),
        "verification": "planned" if dry_run else "sent",
        "ts": _utc_now(),
    }
    return {"ok": True, "safety": safety, "envelope": payload}


class WinComputerUseEngine:
    """Mockable stateful desktop automation planner, UIA cache, and audit ledger."""

    def __init__(
        self,
        store_dir: str | Path | None = None,
        *,
        monitors: list[dict[str, Any]] | None = None,
        rate_limit_per_min: int = DEFAULT_RATE_LIMIT_PER_MIN,
    ) -> None:
        self.monitors = list(monitors or _DEFAULT_MONITORS)
        self.rate_limit_per_min = max(1, int(rate_limit_per_min))
        self.element_cache: dict[str, dict[str, Any]] = {}
        self.ledger: list[dict[str, Any]] = []
        self._action_timestamps: deque[float] = deque()
        self.store_dir: Path | None = Path(store_dir).resolve() if store_dir else None
        if self.store_dir:
            self.store_dir.mkdir(parents=True, exist_ok=True)
            self._load()

    def _state_file(self) -> Path:
        if not self.store_dir:
            raise RuntimeError("store_dir is not configured.")
        return self.store_dir / "wcu_state.json"

    def _load(self) -> None:
        if not self.store_dir:
            return
        path = self._state_file()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.element_cache = data.get("element_cache") or {}
                    self.ledger = data.get("ledger") or []
            except (OSError, json.JSONDecodeError):
                pass

    def _save(self) -> None:
        if not self.store_dir:
            return
        self._state_file().write_text(
            json.dumps({"element_cache": self.element_cache, "ledger": self.ledger}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _prune_rate_window(self, now: float) -> None:
        while self._action_timestamps and (now - self._action_timestamps[0]) > 60.0:
            self._action_timestamps.popleft()

    def observe_tree(
        self,
        elements: list[dict[str, Any]],
        *,
        window_id: str = "win-0",
        process_id: int = 1000,
        role: str = "",
        name_contains: str = "",
        automation_id: str = "",
        enabled_only: bool = True,
        max_depth: int = DEFAULT_MAX_DEPTH,
        node_cap: int = DEFAULT_NODE_CAP,
        now_sec: float | None = None,
    ) -> dict[str, Any]:
        """Traverse and filter UIA-style elements with depth/node caps and TTL caching."""
        now = _now_sec() if now_sec is None else float(now_sec)
        depth_lim = max(1, int(max_depth))
        cap = max(1, int(node_cap))
        name_needle = str(name_contains or "").strip().lower()
        role_needle = str(role or "").strip().lower()
        aid_needle = str(automation_id or "").strip().lower()

        visited = 0
        truncated = False
        matched: list[dict[str, Any]] = []

        def walk(items: list[dict[str, Any]], depth: int) -> None:
            nonlocal visited, truncated
            if depth > depth_lim:
                truncated = True
                return
            for node in items:
                if visited >= cap:
                    truncated = True
                    return
                visited += 1
                rid = str(node.get("runtime_id") or f"rid-{window_id}-{visited}")
                rec = {
                    "runtime_id": rid,
                    "role": str(node.get("role") or "unknown"),
                    "name": str(node.get("name") or ""),
                    "automation_id": str(node.get("automation_id") or ""),
                    "enabled": bool(node.get("enabled", True)),
                    "visible": bool(node.get("visible", True)),
                    "bounds": node.get("bounds") or {"x": 0, "y": 0, "width": 0, "height": 0},
                    "depth": depth,
                    "window_id": window_id,
                    "process_id": int(process_id),
                    "expires_at": now + RUNTIME_ID_TTL_SEC,
                }
                self.element_cache[rid] = rec
                ok = True
                if enabled_only and not rec["enabled"]:
                    ok = False
                if role_needle and rec["role"].lower() != role_needle:
                    ok = False
                if name_needle and name_needle not in rec["name"].lower():
                    ok = False
                if aid_needle and rec["automation_id"].lower() != aid_needle:
                    ok = False
                if ok:
                    matched.append({k: v for k, v in rec.items() if k != "expires_at"})
                children = node.get("children") or []
                if children:
                    walk(children, depth + 1)

        walk(elements or [], 0)
        self._save()
        return {
            "ok": True,
            "backend": BACKEND_UIA,
            "window_id": window_id,
            "visited": visited,
            "truncated": truncated,
            "verification": "observed",
            "match_count": len(matched),
            "matches": matched,
        }

    def execute_action(
        self,
        action: str,
        *,
        window_title: str = "",
        app_name: str = "",
        window_id: str = "",
        element_id: str = "",
        x: float | None = None,
        y: float | None = None,
        to_x: float | None = None,
        to_y: float | None = None,
        text: str = "",
        hotkey: list[str] | str | None = None,
        scroll_delta: int = 0,
        width: int | None = None,
        height: int | None = None,
        confirm: bool = False,
        dry_run: bool = True,
        now_sec: float | None = None,
    ) -> dict[str, Any]:
        """Validate runtime ID freshness, rate limit, safety gate, and log action."""
        now = _now_sec() if now_sec is None else float(now_sec)
        self._prune_rate_window(now)
        if len(self._action_timestamps) >= self.rate_limit_per_min:
            return {"ok": False, "code": "E_RATE_LIMITED", "error": f"Exceeded {self.rate_limit_per_min} actions/min."}

        if element_id:
            cached = self.element_cache.get(element_id)
            if not cached:
                return {"ok": False, "code": "E_UNKNOWN_ELEMENT_ID", "error": f"Element {element_id!r} not in observation cache."}
            if float(cached.get("expires_at", 0.0)) < now:
                return {"ok": False, "code": "E_STALE_ELEMENT_ID", "error": f"Element {element_id!r} expired; re-observe first."}

        res = build_action_envelope(
            action,
            window_title=window_title,
            app_name=app_name,
            window_id=window_id,
            element_id=element_id,
            x=x,
            y=y,
            to_x=to_x,
            to_y=to_y,
            text=text,
            hotkey=hotkey,
            scroll_delta=scroll_delta,
            width=width,
            height=height,
            confirm=confirm,
            dry_run=dry_run,
        )
        if not res.get("ok"):
            self.ledger.append({"ts": _utc_now(), "action": action, "status": "denied", "code": res.get("code")})
            self._save()
            return res

        self._action_timestamps.append(now)
        env = res["envelope"]
        self.ledger.append({"ts": env["ts"], "action": env["action"], "status": env["verification"], "backend": env["backend"], "quiet_lease": env["quiet_lease"]})
        if len(self.ledger) > 200:
            del self.ledger[: len(self.ledger) - 200]
        self._save()
        return res

    def status(self) -> dict[str, Any]:
        return {
            "ok": True,
            "plugin_id": PLUGIN_ID,
            "backends": [BACKEND_UIA, BACKEND_INPUT, BACKEND_OCR],
            "monitors": self.monitors,
            "cached_elements": len(self.element_cache),
            "ledger_entries": len(self.ledger),
            "recent_ledger": self.ledger[-10:],
            "rate_limit_per_min": self.rate_limit_per_min,
        }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "wcu_observe",
        "description": "Query a UIA-style element tree with depth/node caps and 5-minute runtime ID TTL caching.",
        "inputSchema": {
            "type": "object",
            "required": ["elements"],
            "properties": {
                "elements": {"type": "array", "items": {"type": "object"}},
                "window_id": {"type": "string", "default": "win-0"},
                "process_id": {"type": "integer", "default": 1000},
                "role": {"type": "string"},
                "name_contains": {"type": "string"},
                "automation_id": {"type": "string"},
                "enabled_only": {"type": "boolean", "default": True},
                "max_depth": {"type": "integer", "default": DEFAULT_MAX_DEPTH},
                "node_cap": {"type": "integer", "default": DEFAULT_NODE_CAP},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "wcu_ocr_match",
        "description": "Match literal or fuzzy text over OCR bounding boxes with confidence gating and center coords.",
        "inputSchema": {
            "type": "object",
            "required": ["boxes", "query"],
            "properties": {
                "boxes": {"type": "array", "items": {"type": "object"}},
                "query": {"type": "string"},
                "min_confidence": {"type": "number", "default": 0.6},
                "exact": {"type": "boolean", "default": False},
                "bounds": {"type": "object"},
                "image_scale": {"type": "number", "default": 1.0},
            },
        },
    },
    {
        "name": "wcu_scale_coords",
        "description": "Convert coordinates between DPI spaces or map screenshot image pixels to screen space.",
        "inputSchema": {
            "type": "object",
            "required": ["x", "y"],
            "properties": {
                "mode": {"type": "string", "enum": ["dpi", "image_to_screen"], "default": "dpi"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "source_scale": {"type": "number", "default": 1.0},
                "target_scale": {"type": "number", "default": 1.0},
                "bounds": {"type": "object"},
                "image_scale": {"type": "number", "default": 1.0},
                "clamp": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "wcu_plan_capture",
        "description": "Plan screenshot capture region with downscale factor and optional tile grid.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["full_screen", "monitor", "active_window", "crop"], "default": "active_window"},
                "window_bounds": {"type": "object"},
                "crop": {"type": "object"},
                "max_dim": {"type": "integer", "default": 1280},
                "tile_size": {"type": "integer", "default": 0},
            },
        },
    },
    {
        "name": "wcu_action",
        "description": "Build and dry-run/log a guarded desktop action with sensitive-window confirmation gates.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": list(SUPPORTED_ACTIONS)},
                "window_title": {"type": "string"},
                "app_name": {"type": "string"},
                "window_id": {"type": "string"},
                "element_id": {"type": "string"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "to_x": {"type": "number"},
                "to_y": {"type": "number"},
                "text": {"type": "string"},
                "hotkey": {},
                "scroll_delta": {"type": "integer"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "confirm": {"type": "boolean", "default": False},
                "dry_run": {"type": "boolean", "default": True},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "wcu_ledger",
        "description": "Inspect engine status, monitors, cached element count, and recent action ledger.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "store_dir": {"type": "string"},
            },
        },
    },
]

_DEFAULT_ENGINE = WinComputerUseEngine()


def _resolve_engine(args: dict[str, Any]) -> WinComputerUseEngine:
    store_dir = args.get("store_dir")
    return WinComputerUseEngine(store_dir=str(store_dir)) if store_dir else _DEFAULT_ENGINE


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the desktop automation bridge engine."""
    args = dict(arguments or {})
    try:
        engine = _resolve_engine(args)
        if name == "wcu_observe":
            return engine.observe_tree(
                elements=args.get("elements") or [],
                window_id=str(args.get("window_id", "win-0")),
                process_id=int(args.get("process_id", 1000)),
                role=str(args.get("role", "")),
                name_contains=str(args.get("name_contains", "")),
                automation_id=str(args.get("automation_id", "")),
                enabled_only=bool(args.get("enabled_only", True)),
                max_depth=int(args.get("max_depth", DEFAULT_MAX_DEPTH)),
                node_cap=int(args.get("node_cap", DEFAULT_NODE_CAP)),
            )
        if name == "wcu_ocr_match":
            return match_ocr_boxes(
                boxes=args.get("boxes") or [],
                query=str(args.get("query", "")),
                min_confidence=float(args.get("min_confidence", 0.6)),
                exact=bool(args.get("exact", False)),
                bounds=args.get("bounds"),
                image_scale=float(args.get("image_scale", 1.0)),
            )
        if name == "wcu_scale_coords":
            if str(args.get("mode", "dpi")) == "image_to_screen":
                return {"ok": True, **map_image_to_screen(args.get("x", 0), args.get("y", 0), args.get("bounds") or _DEFAULT_MONITORS[0], float(args.get("image_scale", 1.0)))}
            return {
                "ok": True,
                **scale_point(
                    args.get("x", 0),
                    args.get("y", 0),
                    source_scale=float(args.get("source_scale", 1.0)),
                    target_scale=float(args.get("target_scale", 1.0)),
                    clamp=bool(args.get("clamp", True)),
                ),
            }
        if name == "wcu_plan_capture":
            return plan_capture_region(
                mode=str(args.get("mode", "active_window")),
                window_bounds=args.get("window_bounds"),
                crop=args.get("crop"),
                max_dim=int(args.get("max_dim", 1280)),
                tile_size=int(args.get("tile_size", 0)),
            )
        if name == "wcu_action":
            return engine.execute_action(
                action=str(args.get("action", "")),
                window_title=str(args.get("window_title", "")),
                app_name=str(args.get("app_name", "")),
                window_id=str(args.get("window_id", "")),
                element_id=str(args.get("element_id", "")),
                x=args.get("x"),
                y=args.get("y"),
                to_x=args.get("to_x"),
                to_y=args.get("to_y"),
                text=str(args.get("text", "")),
                hotkey=args.get("hotkey"),
                scroll_delta=int(args.get("scroll_delta", 0)),
                width=args.get("width"),
                height=args.get("height"),
                confirm=bool(args.get("confirm", False)),
                dry_run=bool(args.get("dry_run", True)),
            )
        if name == "wcu_ledger":
            return engine.status()
        return {"ok": False, "code": "E_UNKNOWN_TOOL", "error": f"Unknown tool: {name!r}"}
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "code": "E_INVALID_INPUT", "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Windows Computer Use CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments.")
    parser.add_argument("--store-dir", type=str, default="", help="Optional state storage directory.")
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
