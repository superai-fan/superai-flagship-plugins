"""SuperAI Omnichannel IM — pure stdlib 10-platform message gateway, router, and push scheduler.

Zero-dependency omnichannel messaging engine covering:
- 10 platform adapters: wechat, feishu, wecom, dingtalk, qq, telegram, whatsapp, slack, discord, matrix
- Unified inbound/outbound envelope normalization with strict native target field validation
- Idempotent SHA-256 deduplication and smart paragraph-aware message chunking
- Safe retry/backoff planner (retries definite failures up to 3x; never auto-retries uncertain deliveries)
- Access policy (open/allowlist/self_only, group mention gate, self-message suppression)
- Priority-ordered routing rules, proactive push scheduler with quiet hours, and delivery monitor
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import hashlib
import json
import re
import sys
import time
from typing import Any

PLUGIN_ID = "superai-omnichannel-im"
PLUGIN_VERSION = "1.0.0"

_TARGET_ID_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,128}$")
_HOUR_MIN_RE = re.compile(r"^([01]?[0-9]|2[0-3]):([0-5][0-9])$")


@dataclass(frozen=True)
class PlatformSpec:
    """Metadata and schema rules for a messaging platform adapter."""

    platform_id: str
    display_name: str
    transport: str
    max_chunk_chars: int
    supports_streaming: bool
    supports_threads: bool
    supports_files: bool
    supports_voice: bool
    target_schemas: dict[str, tuple[str, ...]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform_id": self.platform_id,
            "display_name": self.display_name,
            "transport": self.transport,
            "max_chunk_chars": self.max_chunk_chars,
            "capabilities": {
                "streaming": self.supports_streaming,
                "threads": self.supports_threads,
                "files": self.supports_files,
                "voice": self.supports_voice,
            },
            "target_schemas": {k: list(v) for k, v in self.target_schemas.items()},
        }


PLATFORM_SPECS: dict[str, PlatformSpec] = {
    "wechat": PlatformSpec(
        platform_id="wechat",
        display_name="WeChat",
        transport="long_poll",
        max_chunk_chars=1800,
        supports_streaming=False,
        supports_threads=False,
        supports_files=True,
        supports_voice=False,
        target_schemas={"user": ("toUserId",)},
    ),
    "feishu": PlatformSpec(
        platform_id="feishu",
        display_name="Feishu",
        transport="persistent_ws",
        max_chunk_chars=4000,
        supports_streaming=True,
        supports_threads=True,
        supports_files=True,
        supports_voice=True,
        target_schemas={"user": ("openId",), "group": ("chatId",)},
    ),
    "wecom": PlatformSpec(
        platform_id="wecom",
        display_name="WeCom",
        transport="persistent_ws",
        max_chunk_chars=2048,
        supports_streaming=True,
        supports_threads=False,
        supports_files=True,
        supports_voice=False,
        target_schemas={"user": ("chatId",), "group": ("chatId",)},
    ),
    "dingtalk": PlatformSpec(
        platform_id="dingtalk",
        display_name="DingTalk",
        transport="stream_card",
        max_chunk_chars=4000,
        supports_streaming=True,
        supports_threads=False,
        supports_files=True,
        supports_voice=False,
        target_schemas={"user": ("userId",), "group": ("openConversationId",)},
    ),
    "qq": PlatformSpec(
        platform_id="qq",
        display_name="QQ",
        transport="persistent_ws",
        max_chunk_chars=2000,
        supports_streaming=False,
        supports_threads=False,
        supports_files=True,
        supports_voice=False,
        target_schemas={"user": ("userOpenId",), "group": ("groupOpenId",)},
    ),
    "telegram": PlatformSpec(
        platform_id="telegram",
        display_name="Telegram",
        transport="long_poll",
        max_chunk_chars=4096,
        supports_streaming=True,
        supports_threads=True,
        supports_files=True,
        supports_voice=False,
        target_schemas={"chat": ("chatId",), "topic": ("chatId", "messageThreadId")},
    ),
    "whatsapp": PlatformSpec(
        platform_id="whatsapp",
        display_name="WhatsApp",
        transport="linked_session",
        max_chunk_chars=4096,
        supports_streaming=True,
        supports_threads=False,
        supports_files=True,
        supports_voice=False,
        target_schemas={"user": ("jid",), "group": ("jid",)},
    ),
    "slack": PlatformSpec(
        platform_id="slack",
        display_name="Slack",
        transport="socket_mode",
        max_chunk_chars=4000,
        supports_streaming=True,
        supports_threads=True,
        supports_files=True,
        supports_voice=False,
        target_schemas={"conversation": ("channelId",), "thread": ("channelId", "threadTs")},
    ),
    "discord": PlatformSpec(
        platform_id="discord",
        display_name="Discord",
        transport="gateway_ws",
        max_chunk_chars=2000,
        supports_streaming=True,
        supports_threads=True,
        supports_files=True,
        supports_voice=False,
        target_schemas={"channel": ("channelId",)},
    ),
    "matrix": PlatformSpec(
        platform_id="matrix",
        display_name="Matrix",
        transport="cs_long_poll",
        max_chunk_chars=8000,
        supports_streaming=True,
        supports_threads=True,
        supports_files=True,
        supports_voice=False,
        target_schemas={"room": ("roomId",), "thread": ("roomId", "threadRootId")},
    ),
}


@dataclass
class _GatewayStore:
    seen_keys: set[str] = field(default_factory=set)
    targets: dict[str, dict[str, Any]] = field(default_factory=dict)
    deliveries: list[dict[str, Any]] = field(default_factory=list)
    counters: dict[str, int] = field(
        default_factory=lambda: {
            "inbound_accepted": 0,
            "inbound_deduped": 0,
            "inbound_blocked": 0,
            "push_sent": 0,
            "push_queued_quiet": 0,
            "push_deduped": 0,
            "push_uncertain": 0,
        }
    )


_DEFAULT_STORE = _GatewayStore()


def _require_platform(raw_platform: Any) -> PlatformSpec:
    pid = str(raw_platform or "").strip().lower()
    spec = PLATFORM_SPECS.get(pid)
    if spec is None:
        supported = ", ".join(sorted(PLATFORM_SPECS))
        raise ValueError(f"Unsupported platform '{pid}'. Supported: {supported}")
    return spec


def _parse_hhmm(value: str) -> int:
    m = _HOUR_MIN_RE.match(value.strip())
    if not m:
        raise ValueError(f"Invalid HH:MM time string: '{value}'")
    return int(m.group(1)) * 60 + int(m.group(2))


def _in_quiet_hours(now_hhmm: str | None, quiet_start: str | None, quiet_end: str | None) -> bool:
    if not quiet_start or not quiet_end or not now_hhmm:
        return False
    cur = _parse_hhmm(now_hhmm)
    start = _parse_hhmm(quiet_start)
    end = _parse_hhmm(quiet_end)
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


def _validate_target_route(spec: PlatformSpec, target_type: str, route: dict[str, Any]) -> None:
    if target_type not in spec.target_schemas:
        valid = ", ".join(spec.target_schemas)
        raise ValueError(f"Invalid target_type '{target_type}' for {spec.platform_id}. Expected: {valid}")
    required = spec.target_schemas[target_type]
    req_set = set(required)
    extra = set(route.keys()) - req_set
    if extra:
        raise ValueError(f"Unexpected route field(s) for {spec.platform_id}/{target_type}: {', '.join(sorted(extra))}")
    for key in required:
        val = route.get(key)
        if val is None or (isinstance(val, str) and (not val or val != val.strip())):
            raise ValueError(f"Route field '{key}' must be non-empty without leading/trailing whitespace")
        if key == "messageThreadId":
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                raise ValueError("Route field 'messageThreadId' must be a positive integer")


def list_platforms() -> dict[str, Any]:
    """Return metadata for all 10 built-in platform adapters."""
    return {
        "plugin_id": PLUGIN_ID,
        "count": len(PLATFORM_SPECS),
        "platforms": [spec.to_dict() for spec in PLATFORM_SPECS.values()],
    }


def _split_chunks(text: str, max_chars: int) -> list[str]:
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while len(remaining) > max_chars:
        window = remaining[:max_chars]
        cut = -1
        for sep in ("\n\n", "\n", "。", ". ", " "):
            pos = window.rfind(sep)
            if pos >= int(max_chars * 0.4):
                cut = pos + len(sep)
                break
        if cut <= 0:
            cut = max_chars
        part = remaining[:cut].rstrip()
        if part:
            chunks.append(part)
        remaining = remaining[cut:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


def normalize_message(arguments: dict[str, Any], store: _GatewayStore | None = None) -> dict[str, Any]:
    """Normalize an inbound message, check idempotent deduplication, and apply access policy."""
    st = _DEFAULT_STORE if store is None else store
    spec = _require_platform(arguments.get("platform"))
    chat_type = str(arguments.get("chat_type") or "dm").strip().lower()
    if chat_type not in ("dm", "group", "channel", "thread"):
        raise ValueError("Field 'chat_type' must be one of: dm, group, channel, thread")

    sender_id = str(arguments.get("sender_id") or "").strip()
    conversation_id = str(arguments.get("conversation_id") or "").strip()
    if not sender_id or not conversation_id:
        raise ValueError("Fields 'sender_id' and 'conversation_id' are required")

    text = str(arguments.get("text") or "")
    msg_id = str(arguments.get("message_id") or "").strip()
    thread_id = str(arguments.get("thread_id") or "").strip() or None
    is_self = bool(arguments.get("is_self", False))
    mentioned = bool(arguments.get("mentioned", False))
    is_reply_to_bot = bool(arguments.get("is_reply_to_bot", False))
    in_bot_thread = bool(arguments.get("in_bot_thread", False))
    is_bot_sender = bool(arguments.get("is_bot_sender", False))

    dedup_source = f"{spec.platform_id}|{conversation_id}|{msg_id}|{text.strip()}"
    dedup_key = hashlib.sha256(dedup_source.encode("utf-8")).hexdigest()[:20]

    policy = arguments.get("policy") if isinstance(arguments.get("policy"), dict) else {}
    access_mode = str(policy.get("access_mode") or "open").lower()
    if access_mode not in ("open", "allowlist", "self_only"):
        raise ValueError("policy.access_mode must be 'open', 'allowlist', or 'self_only'")
    allowlist = {str(x).strip() for x in (policy.get("allowlist") or []) if str(x).strip()}
    require_mention = bool(policy.get("require_mention_in_group", True))
    allow_bot_mentions = bool(policy.get("allow_other_bot_mentions", False))

    decision = "accept"
    reason = "accepted"

    if is_self and access_mode != "self_only":
        decision = "block"
        reason = "self_message_suppressed"
    elif is_bot_sender and not (allow_bot_mentions and mentioned):
        decision = "block"
        reason = "bot_sender_suppressed"
    elif access_mode == "self_only" and not is_self:
        decision = "block"
        reason = "self_only_mode"
    elif access_mode == "allowlist" and sender_id not in allowlist and conversation_id not in allowlist:
        decision = "block"
        reason = "not_in_allowlist"
    elif chat_type in ("group", "channel") and require_mention and not (mentioned or is_reply_to_bot or in_bot_thread):
        decision = "block"
        reason = "group_mention_required"
    elif dedup_key in st.seen_keys:
        decision = "dedupe"
        reason = "duplicate_message"

    if decision == "accept":
        st.seen_keys.add(dedup_key)
        st.counters["inbound_accepted"] += 1
    elif decision == "dedupe":
        st.counters["inbound_deduped"] += 1
    else:
        st.counters["inbound_blocked"] += 1

    return {
        "plugin_id": PLUGIN_ID,
        "decision": decision,
        "reason": reason,
        "envelope": {
            "platform": spec.platform_id,
            "chat_type": chat_type,
            "conversation_id": conversation_id,
            "thread_id": thread_id,
            "sender_id": sender_id,
            "message_id": msg_id or dedup_key[:12],
            "text": text,
            "mentioned": mentioned,
            "is_reply_to_bot": is_reply_to_bot,
            "dedup_key": dedup_key,
            "timestamp": int(arguments.get("timestamp") or time.time()),
        },
        "capabilities": spec.to_dict()["capabilities"],
    }


def route_message(arguments: dict[str, Any]) -> dict[str, Any]:
    """Match a normalized message against priority-ordered routing rules."""
    envelope = arguments.get("envelope")
    if not isinstance(envelope, dict):
        raise ValueError("Field 'envelope' must be a normalized message object")
    rules = arguments.get("rules")
    if not isinstance(rules, list):
        raise ValueError("Field 'rules' must be a list of routing rule objects")
    default_target = str(arguments.get("default_route") or "default-agent")

    platform = str(envelope.get("platform") or "").lower()
    chat_type = str(envelope.get("chat_type") or "").lower()
    sender = str(envelope.get("sender_id") or "")
    conv = str(envelope.get("conversation_id") or "")
    text = str(envelope.get("text") or "")

    indexed_rules: list[tuple[int, int, dict[str, Any]]] = []
    for idx, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ValueError(f"Routing rule at index {idx} must be an object")
        if rule.get("enabled", True) is False:
            continue
        priority = int(rule.get("priority", 100))
        indexed_rules.append((priority, idx, rule))
    indexed_rules.sort(key=lambda item: (item[0], item[1]))

    for priority, _, rule in indexed_rules:
        match = rule.get("match") if isinstance(rule.get("match"), dict) else {}
        if match.get("platform") and str(match["platform"]).lower() != platform:
            continue
        if match.get("chat_type") and str(match["chat_type"]).lower() != chat_type:
            continue
        if match.get("sender_id") and str(match["sender_id"]) != sender:
            continue
        if match.get("conversation_id") and str(match["conversation_id"]) != conv:
            continue
        if match.get("prefix") and not text.startswith(str(match["prefix"])):
            continue
        if match.get("keyword") and str(match["keyword"]).lower() not in text.lower():
            continue
        return {
            "plugin_id": PLUGIN_ID,
            "matched": True,
            "rule_id": str(rule.get("id") or f"rule_p{priority}"),
            "priority": priority,
            "route_target": str(rule.get("target") or default_target),
            "reply_mode": str(rule.get("reply_mode") or "stream"),
        }

    return {
        "plugin_id": PLUGIN_ID,
        "matched": False,
        "rule_id": None,
        "priority": None,
        "route_target": default_target,
        "reply_mode": "plain",
    }


def chunk_and_plan_delivery(arguments: dict[str, Any]) -> dict[str, Any]:
    """Chunk outbound text for a platform and compute its retry/backoff schedule."""
    spec = _require_platform(arguments.get("platform"))
    text = str(arguments.get("text") or "")
    max_override = arguments.get("max_chunk_chars")
    max_chars = spec.max_chunk_chars if max_override is None else int(max_override)
    if max_chars < 16:
        raise ValueError("Field 'max_chunk_chars' must be >= 16")

    chunks = _split_chunks(text, max_chars)
    outcome = str(arguments.get("failure_kind") or "none").lower()
    if outcome not in ("none", "definite", "uncertain"):
        raise ValueError("Field 'failure_kind' must be 'none', 'definite', or 'uncertain'")

    max_attempts = max(1, min(5, int(arguments.get("max_attempts", 3))))
    base_delay_ms = max(100, int(arguments.get("base_delay_ms", 1000)))

    if outcome == "uncertain":
        retry_plan: list[dict[str, Any]] = []
        retry_policy = "retain_no_retry_to_prevent_duplicates"
    elif outcome == "definite":
        retry_plan = [
            {"attempt": attempt, "delay_ms": base_delay_ms * (2 ** (attempt - 1))}
            for attempt in range(1, max_attempts + 1)
        ]
        retry_policy = "exponential_backoff"
    else:
        retry_plan = [{"attempt": 1, "delay_ms": 0}]
        retry_policy = "immediate_single_attempt"

    return {
        "plugin_id": PLUGIN_ID,
        "platform": spec.platform_id,
        "max_chunk_chars": max_chars,
        "chunk_count": len(chunks),
        "chunks": chunks,
        "retry_policy": retry_policy,
        "retry_schedule": retry_plan,
        "streaming_preferred": spec.supports_streaming,
    }


def schedule_push(arguments: dict[str, Any], store: _GatewayStore | None = None) -> dict[str, Any]:
    """Validate a proactive delivery target and schedule/send a message honoring quiet hours."""
    st = _DEFAULT_STORE if store is None else store
    spec = _require_platform(arguments.get("platform"))
    bot_id = str(arguments.get("bot_id") or "").strip()
    target_id = str(arguments.get("target_id") or "").strip()
    if not bot_id:
        raise ValueError("Field 'bot_id' is required")
    if not _TARGET_ID_RE.match(target_id):
        raise ValueError("Field 'target_id' must be 1..128 chars of [A-Za-z0-9._:@-]")

    target_type = str(arguments.get("target_type") or next(iter(spec.target_schemas))).strip().lower()
    route = arguments.get("route")
    if not isinstance(route, dict):
        raise ValueError("Field 'route' must be an object containing platform-native IDs")
    _validate_target_route(spec, target_type, route)

    text = str(arguments.get("text") or "").strip()
    if not text:
        raise ValueError("Field 'text' must be non-empty")
    fmt = str(arguments.get("format") or "plain").lower()
    if fmt not in ("plain", "markdown"):
        raise ValueError("Field 'format' must be 'plain' or 'markdown'")

    target_key = f"{bot_id}:{target_id}"
    st.targets[target_key] = {
        "bot_id": bot_id,
        "target_id": target_id,
        "platform": spec.platform_id,
        "target_type": target_type,
        "route": dict(route),
    }

    chunks = _split_chunks(text, spec.max_chunk_chars)
    idempotency = str(arguments.get("idempotency_key") or "").strip()
    dedup_key = (
        hashlib.sha256(f"push|{target_key}|{idempotency}".encode("utf-8")).hexdigest()[:20]
        if idempotency
        else None
    )

    quiet_start = arguments.get("quiet_start")
    quiet_end = arguments.get("quiet_end")
    now_hhmm = arguments.get("current_hhmm")
    uncertain = bool(arguments.get("simulate_uncertain", False))

    if dedup_key and dedup_key in st.seen_keys:
        status = "deduplicated"
        st.counters["push_deduped"] += 1
    elif _in_quiet_hours(now_hhmm, quiet_start, quiet_end):
        status = "queued_quiet_hours"
        st.counters["push_queued_quiet"] += 1
    elif uncertain:
        status = "uncertain_no_retry"
        st.counters["push_uncertain"] += 1
    else:
        status = "sent"
        st.counters["push_sent"] += 1
        if dedup_key:
            st.seen_keys.add(dedup_key)

    record = {
        "delivery_id": f"dlv_{len(st.deliveries) + 1:04d}",
        "platform": spec.platform_id,
        "bot_id": bot_id,
        "target_id": target_id,
        "target_type": target_type,
        "format": fmt,
        "chunk_count": len(chunks),
        "status": status,
        "timestamp": int(time.time()),
    }
    st.deliveries.append(record)
    return {
        "plugin_id": PLUGIN_ID,
        "status": status,
        "delivery": record,
        "chunks": chunks,
    }


def get_delivery_status(arguments: dict[str, Any] | None = None, store: _GatewayStore | None = None) -> dict[str, Any]:
    """Return delivery monitor counters, registered targets, and recent events."""
    st = _DEFAULT_STORE if store is None else store
    args = arguments or {}
    if args.get("reset"):
        st.seen_keys.clear()
        st.targets.clear()
        st.deliveries.clear()
        for k in list(st.counters):
            st.counters[k] = 0
        return {"plugin_id": PLUGIN_ID, "reset": True, "counters": dict(st.counters)}

    limit = max(1, min(100, int(args.get("limit", 20))))
    by_platform: dict[str, int] = {}
    for item in st.deliveries:
        pid = item["platform"]
        by_platform[pid] = by_platform.get(pid, 0) + 1

    return {
        "plugin_id": PLUGIN_ID,
        "registered_targets": len(st.targets),
        "total_deliveries": len(st.deliveries),
        "counters": dict(st.counters),
        "by_platform": by_platform,
        "recent_deliveries": list(st.deliveries[-limit:]),
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "im_list_platforms",
        "description": "List all 10 supported omnichannel IM platform adapters with chunk limits, target schemas, and capabilities.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "im_normalize_message",
        "description": "Normalize an inbound IM message, check SHA-256 deduplication, and enforce allowlist/mention/bot-loop policies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {"type": "string"},
                "chat_type": {"type": "string", "enum": ["dm", "group", "channel", "thread"]},
                "sender_id": {"type": "string"},
                "conversation_id": {"type": "string"},
                "message_id": {"type": "string"},
                "thread_id": {"type": "string"},
                "text": {"type": "string"},
                "mentioned": {"type": "boolean"},
                "is_reply_to_bot": {"type": "boolean"},
                "in_bot_thread": {"type": "boolean"},
                "is_self": {"type": "boolean"},
                "is_bot_sender": {"type": "boolean"},
                "policy": {"type": "object"},
            },
            "required": ["platform", "sender_id", "conversation_id"],
        },
    },
    {
        "name": "im_route_message",
        "description": "Evaluate priority-ordered routing rules against a normalized message envelope.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "envelope": {"type": "object"},
                "rules": {"type": "array", "items": {"type": "object"}},
                "default_route": {"type": "string"},
            },
            "required": ["envelope", "rules"],
        },
    },
    {
        "name": "im_chunk_and_plan",
        "description": "Split outbound text to the target platform chunk limit and calculate safe exponential backoff retry schedules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {"type": "string"},
                "text": {"type": "string"},
                "max_chunk_chars": {"type": "integer", "minimum": 16},
                "failure_kind": {"type": "string", "enum": ["none", "definite", "uncertain"]},
                "max_attempts": {"type": "integer", "minimum": 1, "maximum": 5},
                "base_delay_ms": {"type": "integer", "minimum": 100},
            },
            "required": ["platform", "text"],
        },
    },
    {
        "name": "im_schedule_push",
        "description": "Validate a proactive delivery target alias and enqueue or dispatch a push honoring quiet hours and idempotency.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {"type": "string"},
                "bot_id": {"type": "string"},
                "target_id": {"type": "string"},
                "target_type": {"type": "string"},
                "route": {"type": "object"},
                "text": {"type": "string"},
                "format": {"type": "string", "enum": ["plain", "markdown"]},
                "idempotency_key": {"type": "string"},
                "quiet_start": {"type": "string"},
                "quiet_end": {"type": "string"},
                "current_hhmm": {"type": "string"},
                "simulate_uncertain": {"type": "boolean"},
            },
            "required": ["platform", "bot_id", "target_id", "route", "text"],
        },
    },
    {
        "name": "im_delivery_status",
        "description": "Inspect omnichannel delivery monitor counters, per-platform totals, and recent push logs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                "reset": {"type": "boolean"},
            },
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be a JSON object")

    if name == "im_list_platforms":
        return list_platforms()
    if name == "im_normalize_message":
        return normalize_message(args)
    if name == "im_route_message":
        return route_message(args)
    if name == "im_chunk_and_plan":
        return chunk_and_plan_delivery(args)
    if name == "im_schedule_push":
        return schedule_push(args)
    if name == "im_delivery_status":
        return get_delivery_status(args)
    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(
        prog=PLUGIN_ID,
        description="SuperAI Omnichannel IM CLI — normalize messages, route, chunk, schedule pushes, and inspect status.",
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
