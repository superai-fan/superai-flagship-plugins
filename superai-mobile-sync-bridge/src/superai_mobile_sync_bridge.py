"""SuperAI Mobile & LAN/Mesh Live-Sync Bridge Engine.

Pure Python 3.12 stdlib implementation with zero network imports and zero hardcoded IPs:
- Ephemeral pairing token generation and grace-window rotation (hmac.compare_digest)
- SSE event encoder/decoder and WebSocket JSON envelope codec
- Bounded cursor replay buffer for lossless mobile reconnect recovery
- Pure-string route proxy policy, origin allowlist (blocks bare '*'), and header sanitizer
- Entry-route pairing-token to session-token exchange without upstream secret exposure
- Per-device sliding-window rate limiter and heartbeat liveness tracker
- Mockable live-sync relay bridge and stateful CLI/MCP interface
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sys
from typing import Any

PLUGIN_ID = "superai-mobile-sync-bridge"
DEFAULT_BRIDGE_PORT = 3723
DEFAULT_HEARTBEAT_TIMEOUT_SEC = 45.0
DEFAULT_STALE_SEC = 20.0
DEFAULT_REPLAY_CAPACITY = 256
MAX_WS_PAYLOAD_BYTES = 64 * 1024

ALLOWED_ENTRY_PATHS: frozenset[str] = frozenset({"/", "/connect"})
ALLOWED_ROUTE_PREFIXES: tuple[str, ...] = ("/", "/connect", "/api/", "/events", "/ws")
HOP_BY_HOP_HEADERS: frozenset[str] = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
})
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,126}[a-z0-9])?(?::\d{1,5})?$", re.IGNORECASE)
_HEADER_SAFE_RE = re.compile(r"^[^\r\n]+$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def _mask_token(token: str) -> str:
    if len(token) <= 6:
        return "tok_••••"
    return f"tok_••••{token[-4:]}"


def _constant_time_eq(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def encode_sse_event(event_id: int, event_type: str, data: dict[str, Any] | str) -> str:
    """Encode an event payload into a standard Server-Sent Events frame."""
    etype = str(event_type or "message").strip()
    if not _HEADER_SAFE_RE.match(etype):
        raise ValueError("event_type must not contain CR or LF characters")
    serialized = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    lines = [f"id: {int(event_id)}", f"event: {etype}"]
    for chunk in serialized.splitlines() or [""]:
        lines.append(f"data: {chunk}")
    return "\n".join(lines) + "\n\n"


def parse_sse_event(raw_frame: str) -> dict[str, Any]:
    """Parse a single SSE frame into event_id, event_type, and decoded data."""
    event_id: int | None = None
    event_type = "message"
    data_lines: list[str] = []
    for line in raw_frame.splitlines():
        if not line or line.startswith(":"):
            continue
        if ":" in line:
            field_name, value = line.split(":", 1)
            value = value.lstrip(" ")
        else:
            field_name, value = line, ""
        if field_name == "id" and value.isdigit():
            event_id = int(value)
        elif field_name == "event":
            event_type = value
        elif field_name == "data":
            data_lines.append(value)
    joined = "\n".join(data_lines)
    decoded: Any = joined
    if joined:
        try:
            decoded = json.loads(joined)
        except json.JSONDecodeError:
            decoded = joined
    return {"id": event_id, "event": event_type, "data": decoded}


def encode_ws_envelope(seq: int, channel: str, payload: dict[str, Any]) -> str:
    """Encode a WebSocket live-sync JSON message envelope with size enforcement."""
    ch = str(channel or "sync").strip()
    if not ch or not _HEADER_SAFE_RE.match(ch):
        raise ValueError("channel must be a clean non-empty string")
    envelope = {"seq": int(seq), "channel": ch, "ts": _utc_now(), "payload": payload}
    encoded = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_WS_PAYLOAD_BYTES:
        raise ValueError(f"WS envelope exceeds max payload cap ({MAX_WS_PAYLOAD_BYTES} bytes)")
    return encoded


def decode_ws_envelope(raw: str) -> dict[str, Any]:
    """Decode and validate a WebSocket live-sync JSON envelope."""
    if len(raw.encode("utf-8")) > MAX_WS_PAYLOAD_BYTES:
        raise ValueError("WS envelope exceeds size cap")
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError("WS envelope must decode to a JSON object")
    for key in ("seq", "channel", "payload"):
        if key not in obj:
            raise ValueError(f"WS envelope missing required field '{key}'")
    if not isinstance(obj["seq"], int) or obj["seq"] < 0:
        raise ValueError("WS envelope 'seq' must be a non-negative integer")
    return obj


def _parse_query(path_with_query: str) -> tuple[str, list[tuple[str, str]]]:
    if "?" not in path_with_query:
        return path_with_query or "/", []
    path, query = path_with_query.split("?", 1)
    pairs: list[tuple[str, str]] = []
    for part in query.split("&"):
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            pairs.append((k, v))
        else:
            pairs.append((part, ""))
    return path or "/", pairs


def _build_query(path: str, pairs: list[tuple[str, str]]) -> str:
    if not pairs:
        return path
    return f"{path}?" + "&".join(f"{k}={v}" for k, v in pairs)


@dataclass
class DeviceSession:
    """Paired mobile or mesh client tracking connectivity and resume cursor."""

    device_id: str
    label: str
    transport: str
    origin_host: str
    paired_at: str
    last_seen_ts: float
    last_cursor: int = 0
    heartbeat_count: int = 1
    subscribed_channels: list[str] = field(default_factory=lambda: ["session", "status"])

    def status(self, now_ts: float, stale_sec: float = DEFAULT_STALE_SEC, timeout_sec: float = DEFAULT_HEARTBEAT_TIMEOUT_SEC) -> str:
        age = max(0.0, now_ts - self.last_seen_ts)
        if age >= timeout_sec:
            return "offline"
        if age >= stale_sec:
            return "stale"
        return "online"

    def to_dict(self, now_ts: float | None = None) -> dict[str, Any]:
        payload = asdict(self)
        if now_ts is not None:
            payload["status"] = self.status(now_ts)
            payload["age_sec"] = round(max(0.0, now_ts - self.last_seen_ts), 2)
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DeviceSession:
        clean = {k: v for k, v in raw.items() if k not in {"status", "age_sec"}}
        return cls(**clean)


@dataclass
class ReplayEvent:
    """Single sequenced event stored in the bounded resume buffer."""

    event_id: int
    channel: str
    event_type: str
    payload: dict[str, Any]
    timestamp: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ReplayEvent:
        return cls(**raw)


class MobileSyncBridge:
    """Stateful LAN/Mesh live-sync bridge engine with token rotation and replay buffer."""

    def __init__(
        self,
        bridge_port: int = DEFAULT_BRIDGE_PORT,
        upstream_authority: str = "desktop.local:3720",
        allowed_origins: list[str] | None = None,
        replay_capacity: int = DEFAULT_REPLAY_CAPACITY,
        rate_limit_max: int = 30,
        rate_limit_window_sec: float = 60.0,
    ) -> None:
        if not (1 <= int(bridge_port) <= 65535):
            raise ValueError("bridge_port must be in 1..65535")
        if replay_capacity < 4:
            raise ValueError("replay_capacity must be at least 4")
        self.bridge_port = int(bridge_port)
        self.upstream_authority = upstream_authority
        self.allowed_origins: list[str] = list(
            allowed_origins or ["desktop.local", "phone.mesh.example", "tablet.mesh.example"]
        )
        self._validate_origin_allowlist(self.allowed_origins)
        self.replay_capacity = int(replay_capacity)
        self.rate_limit_max = max(1, int(rate_limit_max))
        self.rate_limit_window_sec = max(1.0, float(rate_limit_window_sec))

        # Generate ephemeral runtime tokens (never hardcoded)
        self._pairing_token = secrets.token_urlsafe(32)
        self._previous_token: str | None = None
        self._previous_token_expires_ts = 0.0
        self._token_generation = 1
        self._live_session_token = secrets.token_urlsafe(24)

        self._devices: dict[str, DeviceSession] = {}
        self._replay: deque[ReplayEvent] = deque(maxlen=self.replay_capacity)
        self._rate_buckets: dict[str, list[float]] = {}
        self._next_event_id = 1
        self._delivery_log: list[dict[str, Any]] = []
        self._rejected_count = 0

    @staticmethod
    def _validate_origin_allowlist(origins: list[str]) -> None:
        for origin in origins:
            clean = origin.strip()
            if clean == "*" or not clean:
                raise ValueError("origin allowlist must not contain bare '*' or blank entries")
            if not _HOST_RE.match(clean):
                raise ValueError(f"invalid origin host entry '{origin}'")

    def set_allowed_origins(self, origins: list[str]) -> list[str]:
        self._validate_origin_allowlist(origins)
        self.allowed_origins = [o.strip() for o in origins]
        return list(self.allowed_origins)

    def current_token_meta(self) -> dict[str, Any]:
        return {
            "generation": self._token_generation,
            "digest": _token_digest(self._pairing_token),
            "preview": _mask_token(self._pairing_token),
            "grace_active": self._previous_token is not None,
        }

    def issue_pairing_token_for_test(self) -> str:
        """Return active pairing token for explicit local pairing handoff."""
        return self._pairing_token

    def rotate_token(self, now_ts: float = 1_700_000_000.0, grace_window_sec: float = 30.0) -> dict[str, Any]:
        """Rotate the pairing token with an optional grace window for seamless reconnects."""
        self._previous_token = self._pairing_token if grace_window_sec > 0 else None
        self._previous_token_expires_ts = (now_ts + max(0.0, float(grace_window_sec))) if self._previous_token else 0.0
        self._pairing_token = secrets.token_urlsafe(32)
        self._live_session_token = secrets.token_urlsafe(24)
        self._token_generation += 1
        return {
            **self.current_token_meta(),
            "grace_window_sec": max(0.0, float(grace_window_sec)),
            "grace_expires_ts": self._previous_token_expires_ts,
        }

    def verify_pairing_token(self, candidate: str, now_ts: float = 1_700_000_000.0) -> dict[str, Any]:
        """Constant-time verification against current token or unexpired grace token."""
        cand = str(candidate or "")
        if _constant_time_eq(cand, self._pairing_token):
            return {"valid": True, "matched": "current", "generation": self._token_generation}
        if self._previous_token and now_ts <= self._previous_token_expires_ts:
            if _constant_time_eq(cand, self._previous_token):
                return {"valid": True, "matched": "grace", "generation": self._token_generation - 1}
        elif self._previous_token and now_ts > self._previous_token_expires_ts:
            self._previous_token = None
            self._previous_token_expires_ts = 0.0
        self._rejected_count += 1
        return {"valid": False, "matched": "none", "generation": self._token_generation}

    # ---- Device pairing & heartbeat ----------------------------------------

    def pair_device(
        self,
        device_id: str,
        label: str,
        origin_host: str,
        token: str,
        transport: str = "mesh",
        now_ts: float = 1_700_000_000.0,
    ) -> dict[str, Any]:
        did = device_id.strip()
        if not did:
            raise ValueError("device_id must be non-empty")
        if transport not in {"lan", "mesh"}:
            raise ValueError("transport must be 'lan' or 'mesh'")
        if not self._is_origin_allowed(origin_host):
            self._rejected_count += 1
            raise ValueError(f"origin host '{origin_host}' is not in the allowlist")
        verdict = self.verify_pairing_token(token, now_ts=now_ts)
        if not verdict["valid"]:
            raise ValueError("invalid or expired pairing token")
        sess = DeviceSession(
            device_id=did,
            label=str(label or did).strip()[:60],
            transport=transport,
            origin_host=origin_host.strip(),
            paired_at=_utc_now(),
            last_seen_ts=float(now_ts),
            last_cursor=max(0, self._next_event_id - 1),
        )
        self._devices[did] = sess
        return {"paired": True, "token_matched": verdict["matched"], "device": sess.to_dict(now_ts=now_ts)}

    def record_heartbeat(self, device_id: str, now_ts: float, cursor: int | None = None) -> dict[str, Any]:
        sess = self._devices.get(device_id)
        if sess is None:
            raise KeyError(f"Unknown device_id: {device_id}")
        sess.last_seen_ts = float(now_ts)
        sess.heartbeat_count += 1
        if cursor is not None:
            sess.last_cursor = max(sess.last_cursor, int(cursor))
        return sess.to_dict(now_ts=now_ts)

    # ---- Proxy route policy, header sanitization, rate limit ---------------

    def _is_origin_allowed(self, origin_host: str) -> bool:
        clean = origin_host.strip().lower()
        if not clean or clean == "*" or not _HOST_RE.match(clean):
            return False
        host_only = clean.split(":", 1)[0]
        return any(
            clean == entry.lower() or host_only == entry.lower().split(":", 1)[0]
            for entry in self.allowed_origins
        )

    def check_rate_limit(self, key: str, now_ts: float) -> dict[str, Any]:
        bucket = [t for t in self._rate_buckets.get(key, []) if now_ts - t < self.rate_limit_window_sec]
        if len(bucket) >= self.rate_limit_max:
            retry_after = max(0.0, self.rate_limit_window_sec - (now_ts - min(bucket)))
            self._rate_buckets[key] = bucket
            self._rejected_count += 1
            return {"allowed": False, "remaining": 0, "retry_after_sec": round(retry_after, 2)}
        bucket.append(now_ts)
        self._rate_buckets[key] = bucket
        return {"allowed": True, "remaining": self.rate_limit_max - len(bucket), "retry_after_sec": 0.0}

    def evaluate_proxy_request(
        self,
        raw_path: str,
        origin_host: str,
        headers: dict[str, str] | None = None,
        now_ts: float = 1_700_000_000.0,
    ) -> dict[str, Any]:
        path, pairs = _parse_query(raw_path)
        if ".." in path.split("/"):
            self._rejected_count += 1
            return {"allowed": False, "reason": "path_traversal_blocked"}
        if not any(path == p if p == "/" else path.startswith(p) for p in ALLOWED_ROUTE_PREFIXES):
            self._rejected_count += 1
            return {"allowed": False, "reason": "route_not_allowed", "path": path}
        if not self._is_origin_allowed(origin_host):
            self._rejected_count += 1
            return {"allowed": False, "reason": "origin_denied", "origin_host": origin_host}

        rl = self.check_rate_limit(f"origin:{origin_host}", now_ts)
        if not rl["allowed"]:
            return {"allowed": False, "reason": "rate_limited", "rate_limit": rl}

        # Exchange persistent pairing token -> live session token on entry routes only
        exchanged = False
        out_pairs: list[tuple[str, str]] = []
        tokens = [v for k, v in pairs if k == "token"]
        if path in ALLOWED_ENTRY_PATHS and len(tokens) == 1:
            check = self.verify_pairing_token(tokens[0], now_ts=now_ts)
            if not check["valid"]:
                return {"allowed": False, "reason": "invalid_token"}
            exchanged = True
            for k, v in pairs:
                out_pairs.append((k, "<session-token>" if k == "token" else v))
        else:
            out_pairs = list(pairs)

        # Sanitize headers (strip hop-by-hop + prevent CRLF injection)
        sanitized: dict[str, str] = {}
        for k, v in (headers or {}).items():
            lk = k.lower().strip()
            sv = str(v)
            if not _HEADER_SAFE_RE.match(lk) or (sv and not _HEADER_SAFE_RE.match(sv)):
                return {"allowed": False, "reason": "invalid_header_chars"}
            if lk in HOP_BY_HOP_HEADERS or lk == "host":
                continue
            if lk == "origin":
                sanitized["origin"] = f"http://{self.upstream_authority}"
            elif lk == "sec-fetch-site" and sv.lower() == "cross-site":
                sanitized["sec-fetch-site"] = "same-origin"
            else:
                sanitized[lk] = sv
        sanitized["host"] = self.upstream_authority

        return {
            "allowed": True,
            "path": path,
            "rewritten_path": _build_query(path, out_pairs),
            "token_exchanged": exchanged,
            "upstream_headers": sanitized,
            "rate_limit": rl,
        }

    # ---- Event stream relay & cursor replay --------------------------------

    def publish_event(
        self,
        channel: str,
        event_type: str,
        payload: dict[str, Any],
        now_ts: float = 1_700_000_000.0,
    ) -> dict[str, Any]:
        eid = self._next_event_id
        self._next_event_id += 1
        evt = ReplayEvent(
            event_id=eid,
            channel=str(channel or "session"),
            event_type=str(event_type or "update"),
            payload=dict(payload),
            timestamp=_utc_now(),
        )
        self._replay.append(evt)
        sse_frame = encode_sse_event(eid, evt.event_type, {"channel": evt.channel, **evt.payload})
        ws_frame = encode_ws_envelope(eid, evt.channel, evt.payload)

        targets = [
            d.device_id
            for d in self._devices.values()
            if d.status(now_ts) != "offline" and evt.channel in d.subscribed_channels
        ]
        self._delivery_log.append({
            "event_id": eid,
            "channel": evt.channel,
            "targets": targets,
            "dry_run": True,
        })
        if len(self._delivery_log) > 100:
            self._delivery_log = self._delivery_log[-100:]
        return {
            "event": evt.to_dict(),
            "sse_frame": sse_frame,
            "ws_frame": ws_frame,
            "delivered_to": targets,
        }

    def resume_from_cursor(self, last_cursor: int, device_id: str | None = None) -> dict[str, Any]:
        cursor = max(0, int(last_cursor))
        oldest_id = self._replay[0].event_id if self._replay else self._next_event_id
        cursor_expired = bool(self._replay) and cursor < (oldest_id - 1)
        missed = [e for e in self._replay if e.event_id > cursor]
        if device_id and device_id in self._devices and missed:
            self._devices[device_id].last_cursor = missed[-1].event_id
        return {
            "requested_cursor": cursor,
            "latest_cursor": max(0, self._next_event_id - 1),
            "cursor_expired": cursor_expired,
            "reset_required": cursor_expired,
            "replayed_count": len(missed),
            "events": [e.to_dict() for e in missed],
            "sse_frames": [encode_sse_event(e.event_id, e.event_type, {"channel": e.channel, **e.payload}) for e in missed],
        }

    def status_summary(self, now_ts: float = 1_700_000_000.0) -> dict[str, Any]:
        devs = [d.to_dict(now_ts=now_ts) for d in self._devices.values()]
        online = sum(1 for d in devs if d.get("status") == "online")
        return {
            "bridge_port": self.bridge_port,
            "upstream_authority": self.upstream_authority,
            "allowed_origins": list(self.allowed_origins),
            "token": self.current_token_meta(),
            "device_count": len(devs),
            "online_count": online,
            "devices": devs,
            "replay_buffered": len(self._replay),
            "replay_capacity": self.replay_capacity,
            "latest_cursor": max(0, self._next_event_id - 1),
            "rejected_requests": self._rejected_count,
            "recent_deliveries": self._delivery_log[-10:],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": PLUGIN_ID,
            "bridge_port": self.bridge_port,
            "upstream_authority": self.upstream_authority,
            "allowed_origins": self.allowed_origins,
            "replay_capacity": self.replay_capacity,
            "rate_limit_max": self.rate_limit_max,
            "rate_limit_window_sec": self.rate_limit_window_sec,
            "token_generation": self._token_generation,
            "next_event_id": self._next_event_id,
            "rejected_count": self._rejected_count,
            "devices": [d.to_dict() for d in self._devices.values()],
            "replay": [e.to_dict() for e in self._replay],
            "delivery_log": self._delivery_log[-100:],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> MobileSyncBridge:
        bridge = cls(
            bridge_port=int(raw.get("bridge_port", DEFAULT_BRIDGE_PORT)),
            upstream_authority=str(raw.get("upstream_authority", "desktop.local:3720")),
            allowed_origins=raw.get("allowed_origins"),
            replay_capacity=int(raw.get("replay_capacity", DEFAULT_REPLAY_CAPACITY)),
            rate_limit_max=int(raw.get("rate_limit_max", 30)),
            rate_limit_window_sec=float(raw.get("rate_limit_window_sec", 60.0)),
        )
        bridge._token_generation = int(raw.get("token_generation", 1))
        bridge._next_event_id = int(raw.get("next_event_id", 1))
        bridge._rejected_count = int(raw.get("rejected_count", 0))
        bridge._devices = {item["device_id"]: DeviceSession.from_dict(item) for item in raw.get("devices", [])}
        bridge._replay = deque((ReplayEvent.from_dict(e) for e in raw.get("replay", [])), maxlen=bridge.replay_capacity)
        bridge._delivery_log = list(raw.get("delivery_log", []))
        return bridge


# ---------------------------------------------------------------------------
# MCP TOOL_SPEC & dispatcher
# ---------------------------------------------------------------------------

TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "bridge_pair_device",
        "description": "Pair a LAN/mesh device with constant-time token check or rotate the pairing token.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["pair", "rotate"], "default": "pair"},
                "device_id": {"type": "string"},
                "label": {"type": "string"},
                "origin_host": {"type": "string"},
                "token": {"type": "string"},
                "transport": {"type": "string", "enum": ["lan", "mesh"], "default": "mesh"},
                "grace_window_sec": {"type": "number", "default": 30},
                "now_ts": {"type": "number", "default": 1700000000},
            },
        },
    },
    {
        "name": "bridge_route_check",
        "description": "Validate reverse-proxy route, origin allowlist, header sanitization, and token exchange.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_path": {"type": "string"},
                "origin_host": {"type": "string"},
                "headers": {"type": "object"},
                "now_ts": {"type": "number", "default": 1700000000},
            },
            "required": ["raw_path", "origin_host"],
        },
    },
    {
        "name": "bridge_publish_event",
        "description": "Publish an event into the bounded replay buffer and encode SSE/WebSocket frames.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {"type": "string", "default": "session"},
                "event_type": {"type": "string", "default": "update"},
                "payload": {"type": "object"},
                "now_ts": {"type": "number", "default": 1700000000},
            },
            "required": ["payload"],
        },
    },
    {
        "name": "bridge_resume_sync",
        "description": "Replay missed events after a reconnecting device's last_cursor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "last_cursor": {"type": "integer", "minimum": 0},
                "device_id": {"type": "string"},
            },
            "required": ["last_cursor"],
        },
    },
    {
        "name": "bridge_heartbeat",
        "description": "Record a device heartbeat and compute online/stale/offline status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": {"type": "string"},
                "now_ts": {"type": "number"},
                "cursor": {"type": "integer"},
            },
            "required": ["device_id", "now_ts"],
        },
    },
    {
        "name": "bridge_status",
        "description": "Inspect bridge config, masked token metadata, connected devices, and replay stats.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "now_ts": {"type": "number", "default": 1700000000},
            },
        },
    },
]

_BRIDGE = MobileSyncBridge()


def reset_bridge() -> None:
    """Reset the module-level bridge instance (for isolated tests)."""
    global _BRIDGE
    _BRIDGE = MobileSyncBridge()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the mobile sync bridge engine."""
    args = dict(arguments) if arguments else {}
    try:
        if name == "bridge_pair_device":
            action = str(args.get("action", "pair"))
            now_ts = float(args.get("now_ts", 1_700_000_000.0))
            if action == "rotate":
                meta = _BRIDGE.rotate_token(now_ts=now_ts, grace_window_sec=float(args.get("grace_window_sec", 30.0)))
                return {"ok": True, "plugin_id": PLUGIN_ID, "token": meta}
            if action == "pair":
                res = _BRIDGE.pair_device(
                    device_id=str(args.get("device_id", "")),
                    label=str(args.get("label", "")),
                    origin_host=str(args.get("origin_host", "")),
                    token=str(args.get("token", "")),
                    transport=str(args.get("transport", "mesh")),
                    now_ts=now_ts,
                )
                return {"ok": True, "plugin_id": PLUGIN_ID, **res}
            raise ValueError(f"Unsupported pair action '{action}'")

        if name == "bridge_route_check":
            res = _BRIDGE.evaluate_proxy_request(
                raw_path=str(args.get("raw_path", "")),
                origin_host=str(args.get("origin_host", "")),
                headers=args.get("headers"),
                now_ts=float(args.get("now_ts", 1_700_000_000.0)),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, **res}

        if name == "bridge_publish_event":
            payload = args.get("payload")
            if not isinstance(payload, dict):
                raise ValueError("'payload' must be a JSON object")
            res = _BRIDGE.publish_event(
                channel=str(args.get("channel", "session")),
                event_type=str(args.get("event_type", "update")),
                payload=payload,
                now_ts=float(args.get("now_ts", 1_700_000_000.0)),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, **res}

        if name == "bridge_resume_sync":
            res = _BRIDGE.resume_from_cursor(
                last_cursor=int(args.get("last_cursor", 0)),
                device_id=args.get("device_id"),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, **res}

        if name == "bridge_heartbeat":
            dev = _BRIDGE.record_heartbeat(
                device_id=str(args.get("device_id", "")),
                now_ts=float(args.get("now_ts", 1_700_000_000.0)),
                cursor=args.get("cursor"),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, "device": dev}

        if name == "bridge_status":
            return {"ok": True, "plugin_id": PLUGIN_ID, **_BRIDGE.status_summary(float(args.get("now_ts", 1_700_000_000.0)))}

        raise ValueError(f"Unknown tool: {name}")
    except (ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "plugin_id": PLUGIN_ID, "error": str(exc), "tool": name}


def _load_state(path: Path) -> None:
    global _BRIDGE
    if not path.exists():
        return
    _BRIDGE = MobileSyncBridge.from_dict(json.loads(path.read_text(encoding="utf-8")))


def _save_state(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_BRIDGE.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, --args, and --state-file."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Mobile Sync Bridge")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="MCP tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of tool arguments.")
    parser.add_argument("--state-file", type=str, default="", help="Optional JSON file for bridge persistence.")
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
            _load_state(state_path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(json.dumps({"ok": False, "error": f"Failed to load state file: {exc}"}), file=sys.stderr)
            return 2

    result = handle_tool(ns.tool, parsed_args)

    if state_path is not None and result.get("ok"):
        try:
            _save_state(state_path)
        except OSError as exc:
            print(json.dumps({"ok": False, "error": f"Failed to save state file: {exc}"}), file=sys.stderr)
            return 2

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
