"""Multi-modal token-plan connector and sliding-window quota hub.

Pure Python 3.12 standard library implementation featuring default-off modality
toggles, vision and thinking-level capability auto-fill, four rolling quota
windows (5-hour requests, weekly requests, daily images, daily videos),
exponential backoff rate-limit protection, and compact composer pill formatting.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

PLUGIN_ID = "superai-model-quota-hub"
PLUGIN_VERSION = "1.0.0"

WINDOW_SECONDS: dict[str, int] = {
    "requests_5h": 5 * 3600,
    "requests_weekly": 7 * 86400,
    "images_daily": 86400,
    "videos_daily": 86400,
}

DEFAULT_LIMITS: dict[str, int] = {
    "requests_5h": 120,
    "requests_weekly": 2000,
    "images_daily": 60,
    "videos_daily": 12,
}

_CREDENTIAL_REFUSALS = frozenset({"LOGIN_REJECTED", "VERIFICATION_REQUIRED", "MISSING_CREDENTIALS"})
_AUTH_HEADER_RE = re.compile(r"(Authorization\s*[:=]\s*)(?:Bearer|Basic)?\s*\S+", re.IGNORECASE)
_KV_SECRET_RE = re.compile(r"\b(password|access_token|refresh_token|api_key|token|secret)\s*=\s*[^\s&;]+", re.IGNORECASE)

MODEL_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "pulse-lite-text",
        "label": "Pulse Lite",
        "modality": "text",
        "context_window": 128_000,
        "cost_multiplier": 0.0,
        "vision": True,
        "thinking_level": "low",
    },
    {
        "id": "pulse-pro-text",
        "label": "Pulse Pro",
        "modality": "text",
        "context_window": 256_000,
        "cost_multiplier": 1.0,
        "vision": True,
        "thinking_level": "high",
    },
    {
        "id": "prism-vision-flash",
        "label": "Prism Vision Flash",
        "modality": "text",
        "context_window": 128_000,
        "cost_multiplier": 0.5,
        "vision": True,
        "thinking_level": "medium",
    },
    {
        "id": "canvas-image-std",
        "label": "Canvas Image Standard",
        "modality": "image",
        "context_window": 4_096,
        "cost_multiplier": 1.0,
        "vision": False,
        "thinking_level": "none",
    },
    {
        "id": "canvas-image-hd",
        "label": "Canvas Image HD",
        "modality": "image",
        "context_window": 4_096,
        "cost_multiplier": 2.0,
        "vision": False,
        "thinking_level": "none",
    },
    {
        "id": "motion-video-lite",
        "label": "Motion Video Lite",
        "modality": "video",
        "context_window": 4_096,
        "cost_multiplier": 2.5,
        "vision": False,
        "thinking_level": "none",
    },
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def redact_diagnostic(text: str) -> str:
    """Strip authorization headers and secret-like key/value pairs from diagnostics."""
    cleaned = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", str(text or ""))
    return _KV_SECRET_RE.sub(r"\1=[REDACTED]", cleaned)


def autofill_capabilities(entry: dict[str, Any]) -> dict[str, Any]:
    """Automatically fill vision, thinking level, modalities, and free badge."""
    model_id = str(entry.get("id", "")).strip()
    lowered = model_id.lower()
    modality = str(entry.get("modality", "text")).strip().lower()
    if modality not in {"text", "image", "video"}:
        modality = "text"

    vision = entry.get("vision")
    if not isinstance(vision, bool):
        vision = modality == "text" and ("vision" in lowered or "pro" in lowered or "prism" in lowered or "pulse" in lowered)

    thinking = str(entry.get("thinking_level", "")).strip().lower()
    if thinking not in {"none", "low", "medium", "high"}:
        if modality != "text":
            thinking = "none"
        elif "pro" in lowered or "reason" in lowered:
            thinking = "high"
        elif "flash" in lowered or "vision" in lowered:
            thinking = "medium"
        else:
            thinking = "low"

    raw_cost = entry.get("cost_multiplier")
    cost_mult = float(raw_cost) if isinstance(raw_cost, (int, float)) and raw_cost >= 0 else 1.0
    is_free = cost_mult == 0.0
    modalities = ["text", "image"] if (modality == "text" and vision) else [modality]

    return {
        "id": model_id,
        "label": str(entry.get("label") or model_id),
        "modality": modality,
        "modalities": modalities,
        "vision": vision,
        "thinking_level": thinking,
        "context_window": int(entry.get("context_window", 128_000 if modality == "text" else 4_096)),
        "cost_multiplier": round(cost_mult, 2),
        "is_free": is_free,
        "price_badge": "free" if is_free else f"x{cost_mult:.2f}",
    }


def format_composer_pill(windows: dict[str, dict[str, Any]]) -> str:
    """Format a compact single-line quota pill string for the composer bar."""
    w5 = windows.get("requests_5h", {})
    ww = windows.get("requests_weekly", {})
    wi = windows.get("images_daily", {})
    wv = windows.get("videos_daily", {})
    return (
        f"5h: {w5.get('used', 0)}/{w5.get('limit', 0)} · "
        f"Wk: {ww.get('used', 0)}/{ww.get('limit', 0)} · "
        f"Img: {wi.get('used', 0)}/{wi.get('limit', 0)} · "
        f"Vid: {wv.get('used', 0)}/{wv.get('limit', 0)}"
    )


class QuotaHubStore:
    """Persistent sliding-window quota, default-off toggles, and backoff store."""

    def __init__(self, state_path: Path | None = None) -> None:
        self.state_path = state_path
        self.toggles: dict[str, bool] = {"text_enabled": False, "image_enabled": False, "video_enabled": False}
        self.limits: dict[str, int] = dict(DEFAULT_LIMITS)
        self.events: list[dict[str, Any]] = []
        self.cumulative: dict[str, int] = {
            "total_requests": 0,
            "total_images": 0,
            "total_videos": 0,
            "total_tokens": 0,
        }
        self.backoff: dict[str, Any] = {
            "state": "idle",  # idle | backoff | parked
            "attempts": 0,
            "next_retry_at": 0.0,
            "last_code": "",
            "last_message": "",
            "needs_user_action": False,
        }
        if state_path is not None and state_path.exists():
            self._load()

    def _load(self) -> None:
        if self.state_path is None:
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(raw, dict):
            return
        toggles = raw.get("toggles")
        if isinstance(toggles, dict):
            for key in ("text_enabled", "image_enabled", "video_enabled"):
                if isinstance(toggles.get(key), bool):
                    self.toggles[key] = toggles[key]
        limits = raw.get("limits")
        if isinstance(limits, dict):
            for key in DEFAULT_LIMITS:
                val = limits.get(key)
                if isinstance(val, int) and val > 0:
                    self.limits[key] = val
        events = raw.get("events")
        if isinstance(events, list):
            self.events = [e for e in events if isinstance(e, dict) and "ts" in e and "modality" in e]
        cumulative = raw.get("cumulative")
        if isinstance(cumulative, dict):
            for key in self.cumulative:
                val = cumulative.get(key)
                if isinstance(val, int) and val >= 0:
                    self.cumulative[key] = val
        backoff = raw.get("backoff")
        if isinstance(backoff, dict):
            self.backoff.update(backoff)

    def _save(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "1.0",
            "updated_at": _utc_now_iso(),
            "toggles": self.toggles,
            "limits": self.limits,
            "events": self.events[-5000:],
            "cumulative": self.cumulative,
            "backoff": self.backoff,
        }
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _prune(self, now: float) -> None:
        max_horizon = WINDOW_SECONDS["requests_weekly"]
        cutoff = now - max_horizon
        self.events = [e for e in self.events if float(e.get("ts", 0.0)) >= cutoff]

    def compute_windows(self, now: float | None = None) -> dict[str, dict[str, Any]]:
        ts = time.time() if now is None else float(now)
        self._prune(ts)

        def summarize(window_key: str, predicate: Any) -> dict[str, Any]:
            span = WINDOW_SECONDS[window_key]
            cutoff = ts - span
            matching = [e for e in self.events if float(e["ts"]) >= cutoff and predicate(e)]
            used = sum(int(e.get("count", 1)) for e in matching)
            limit = int(self.limits[window_key])
            remaining = max(0, limit - used)
            pct = round((used / limit) * 100.0, 1) if limit > 0 else 100.0
            oldest_ts = min((float(e["ts"]) for e in matching), default=0.0)
            reset_in = max(0, int((oldest_ts + span) - ts)) if matching else 0
            status = "exhausted" if used >= limit else ("warn" if pct >= 80.0 else "ok")
            return {
                "used": used,
                "limit": limit,
                "remaining": remaining,
                "utilization_pct": pct,
                "reset_in_seconds": reset_in,
                "status": status,
            }

        return {
            "requests_5h": summarize("requests_5h", lambda e: True),
            "requests_weekly": summarize("requests_weekly", lambda e: True),
            "images_daily": summarize("images_daily", lambda e: e.get("modality") == "image"),
            "videos_daily": summarize("videos_daily", lambda e: e.get("modality") == "video"),
        }

    def configure(
        self,
        *,
        text_enabled: bool | None = None,
        image_enabled: bool | None = None,
        video_enabled: bool | None = None,
        limits: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if isinstance(text_enabled, bool):
            self.toggles["text_enabled"] = text_enabled
        if isinstance(image_enabled, bool):
            self.toggles["image_enabled"] = image_enabled
        if isinstance(video_enabled, bool):
            self.toggles["video_enabled"] = video_enabled
        if isinstance(limits, dict):
            for key in DEFAULT_LIMITS:
                val = limits.get(key)
                if isinstance(val, int) and val > 0:
                    self.limits[key] = val
        self._save()
        return {"ok": True, **self.status()}

    def record_usage(
        self,
        *,
        modality: str,
        count: int = 1,
        tokens: int = 0,
        model_id: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        mod = str(modality or "text").strip().lower()
        if mod not in {"text", "image", "video"}:
            return {"ok": False, "error": f"Unsupported modality '{modality}'."}

        toggle_key = f"{mod}_enabled"
        if not self.toggles.get(toggle_key, False):
            return {"ok": False, "code": "MODALITY_DISABLED", "error": f"Modality '{mod}' is disabled by default toggle."}

        if self.backoff.get("state") == "parked":
            return {"ok": False, "code": "USER_ACTION_REQUIRED", "error": "Connector is parked pending user action."}
        if self.backoff.get("state") == "backoff" and ts < float(self.backoff.get("next_retry_at", 0.0)):
            wait_s = max(1, int(float(self.backoff["next_retry_at"]) - ts))
            return {"ok": False, "code": "RATE_LIMITED_BACKOFF", "retry_in_seconds": wait_s}

        qty = max(1, int(count))
        tok = max(0, int(tokens))
        windows = self.compute_windows(now=ts)

        if windows["requests_5h"]["used"] + qty > windows["requests_5h"]["limit"]:
            return {"ok": False, "code": "QUOTA_5H_EXHAUSTED", "windows": windows}
        if windows["requests_weekly"]["used"] + qty > windows["requests_weekly"]["limit"]:
            return {"ok": False, "code": "QUOTA_WEEKLY_EXHAUSTED", "windows": windows}
        if mod == "image" and windows["images_daily"]["used"] + qty > windows["images_daily"]["limit"]:
            return {"ok": False, "code": "QUOTA_IMAGES_EXHAUSTED", "windows": windows}
        if mod == "video" and windows["videos_daily"]["used"] + qty > windows["videos_daily"]["limit"]:
            return {"ok": False, "code": "QUOTA_VIDEOS_EXHAUSTED", "windows": windows}

        self.events.append({"ts": ts, "modality": mod, "count": qty, "tokens": tok, "model_id": model_id})
        self.cumulative["total_requests"] += qty
        self.cumulative["total_tokens"] += tok
        if mod == "image":
            self.cumulative["total_images"] += qty
        elif mod == "video":
            self.cumulative["total_videos"] += qty

        # Successful request clears transient backoff.
        if self.backoff.get("state") == "backoff":
            self.reset_backoff()
        self._save()
        return {"ok": True, "recorded": {"modality": mod, "count": qty, "tokens": tok}, **self.status(now=ts)}

    def record_rate_limit(
        self,
        *,
        code: str = "RATE_LIMITED",
        message: str = "",
        retry_after_seconds: int | float | None = None,
        base_delay_seconds: int = 15,
        max_delay_seconds: int = 900,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        norm_code = str(code or "RATE_LIMITED").strip().upper()
        safe_msg = redact_diagnostic(message)

        if norm_code in _CREDENTIAL_REFUSALS:
            self.backoff = {
                "state": "parked",
                "attempts": int(self.backoff.get("attempts", 0)) + 1,
                "next_retry_at": 0.0,
                "last_code": norm_code,
                "last_message": safe_msg,
                "needs_user_action": True,
            }
            self._save()
            return {"ok": True, "backoff_delay_seconds": 0, **self.status(now=ts)}

        attempts = int(self.backoff.get("attempts", 0)) + 1
        computed = min(int(max_delay_seconds), int(base_delay_seconds) * (2 ** (attempts - 1)))
        if isinstance(retry_after_seconds, (int, float)) and retry_after_seconds > 0:
            delay = max(computed, min(int(max_delay_seconds), int(retry_after_seconds)))
        else:
            delay = computed

        self.backoff = {
            "state": "backoff",
            "attempts": attempts,
            "next_retry_at": ts + delay,
            "last_code": norm_code,
            "last_message": safe_msg,
            "needs_user_action": False,
        }
        self._save()
        return {"ok": True, "backoff_delay_seconds": delay, **self.status(now=ts)}

    def reset_backoff(self) -> dict[str, Any]:
        self.backoff = {
            "state": "idle",
            "attempts": 0,
            "next_retry_at": 0.0,
            "last_code": "",
            "last_message": "",
            "needs_user_action": False,
        }
        self._save()
        return {"ok": True, **self.status()}

    def status(self, now: float | None = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        windows = self.compute_windows(now=ts)
        retry_in = (
            max(0, int(float(self.backoff.get("next_retry_at", 0.0)) - ts))
            if self.backoff.get("state") == "backoff"
            else 0
        )
        return {
            "plugin": PLUGIN_ID,
            "toggles": dict(self.toggles),
            "windows": windows,
            "cumulative": dict(self.cumulative),
            "backoff": {**self.backoff, "retry_in_seconds": retry_in},
            "composer_pill": format_composer_pill(windows),
        }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "quota_list_models",
        "description": "List multi-modal models with auto-filled vision, thinking level, context, and free badge flags.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "modality": {"type": "string", "enum": ["all", "text", "image", "video"], "default": "all"},
            },
        },
    },
    {
        "name": "quota_configure_toggles",
        "description": "Update default-off text/image/video modality switches and optional rolling window limits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "state_path": {"type": "string"},
                "text_enabled": {"type": "boolean"},
                "image_enabled": {"type": "boolean"},
                "video_enabled": {"type": "boolean"},
                "limits": {"type": "object"},
            },
        },
    },
    {
        "name": "quota_record_usage",
        "description": "Enforce toggle, backoff, and 4 rolling quota window gates then record a usage event.",
        "inputSchema": {
            "type": "object",
            "required": ["modality"],
            "properties": {
                "state_path": {"type": "string"},
                "modality": {"type": "string", "enum": ["text", "image", "video"]},
                "count": {"type": "integer", "default": 1},
                "tokens": {"type": "integer", "default": 0},
                "model_id": {"type": "string", "default": ""},
            },
        },
    },
    {
        "name": "quota_status",
        "description": "Inspect all 4 sliding quota windows, cumulative usage totals, backoff state, and composer pill string.",
        "inputSchema": {"type": "object", "properties": {"state_path": {"type": "string"}}},
    },
    {
        "name": "quota_handle_rate_limit",
        "description": "Record a rate-limit or credential refusal event, manage exponential backoff, or reset backoff state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["record", "reset"], "default": "record"},
                "state_path": {"type": "string"},
                "code": {"type": "string", "default": "RATE_LIMITED"},
                "message": {"type": "string", "default": ""},
                "retry_after_seconds": {"type": "number"},
            },
        },
    },
]


def _open_store(args: dict[str, Any]) -> QuotaHubStore:
    raw = args.get("state_path")
    return QuotaHubStore(Path(raw) if isinstance(raw, str) and raw.strip() else None)


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "quota_list_models":
        mod = str(args.get("modality", "all")).lower()
        models = [autofill_capabilities(m) for m in MODEL_CATALOG]
        if mod in {"text", "image", "video"}:
            models = [m for m in models if m["modality"] == mod]
        return {"ok": True, "plugin": PLUGIN_ID, "count": len(models), "models": models}
    if name == "quota_configure_toggles":
        store = _open_store(args)
        return store.configure(
            text_enabled=args.get("text_enabled"),
            image_enabled=args.get("image_enabled"),
            video_enabled=args.get("video_enabled"),
            limits=args.get("limits") if isinstance(args.get("limits"), dict) else None,
        )
    if name == "quota_record_usage":
        store = _open_store(args)
        return store.record_usage(
            modality=str(args.get("modality", "text")),
            count=int(args.get("count", 1)),
            tokens=int(args.get("tokens", 0)),
            model_id=str(args.get("model_id", "")),
        )
    if name == "quota_status":
        store = _open_store(args)
        return {"ok": True, **store.status()}
    if name == "quota_handle_rate_limit":
        store = _open_store(args)
        if str(args.get("action", "record")).lower() == "reset":
            return store.reset_backoff()
        return store.record_rate_limit(
            code=str(args.get("code", "RATE_LIMITED")),
            message=str(args.get("message", "")),
            retry_after_seconds=args.get("retry_after_seconds"),
        )
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Model Quota Hub CLI")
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
