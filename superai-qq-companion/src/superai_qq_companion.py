"""SuperAI QQ Companion — Pure stdlib OneBot v11 protocol & companion policy engine.

Provides offline CQ-code/segment parsing and encoding, OneBot v11 action payload
building, private/group allowlist & tier access control, group reply cadence and
burst-brake policy, normalized prompt-leak guard, and mockable event routing.
Zero real network calls, zero real credentials, zero real account IDs.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
import sys
from typing import Any
import unicodedata

PLUGIN_ID = "superai-qq-companion"
PLUGIN_VERSION = "1.0.0"

PERMISSION_LEVELS = ("full", "social", "chat")
ACTION_PERM_LEVELS = ("off", "owner", "all")

ALLOWED_ONEBOT_ACTIONS: dict[str, list[str]] = {
    "send_private_msg": ["user_id", "message"],
    "send_group_msg": ["group_id", "message"],
    "delete_msg": ["message_id"],
    "get_msg": ["message_id"],
    "get_login_info": [],
    "get_status": [],
    "get_group_info": ["group_id"],
    "get_group_member_list": ["group_id"],
    "set_group_ban": ["group_id", "user_id"],
}

DEFAULT_CONFIG: dict[str, Any] = {
    "owner_id": "100001",
    "bot_id": "2001",
    "owner_level": "full",
    "private_allowlist": ["100001", "100002"],
    "group_allowlist": ["900001", "900002"],
    "action_perms": {
        "nickname": "owner",
        "signature": "owner",
        "avatar": "owner",
        "friend_request": "owner",
        "allowlist": "owner",
        "group_admin": "owner",
    },
    "policy": {
        "wake_words": ["companion", "helper", "伙伴"],
        "interject_chance": 0.18,
        "cooldown_sec": 90,
        "max_per_hour": 6,
        "quiet_hours": [1, 8],
        "min_recent_messages": 3,
        "active_window_sec": 300,
        "interests": ["music", "books", "coding", "weather", "games", "咖啡", "读书", "天气", "代码", "音乐"],
        "min_relevance": 0.25,
        "engaged_max": 5,
        "burst_max": 8,
        "burst_window_sec": 120,
    },
}

_CQ_RE = re.compile(r"\[CQ:([a-zA-Z0-9_.-]+)((?:,[^\]\r\n]*)?)\]")
_SHORT_FOLLOWUP_RE = re.compile(r"[？?]|在吗|人呢|怎么了|说话|hello|still there", re.I)
_ZERO_WIDTH_CHARS = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\u2060"})
_SHINGLE_SIZES = (20, 18)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _cq_unescape(text: str, is_param: bool = False) -> str:
    out = text.replace("&#91;", "[").replace("&#93;", "]")
    if is_param:
        out = out.replace("&#44;", ",")
    return out.replace("&amp;", "&")


def _cq_escape(text: str, is_param: bool = False) -> str:
    out = str(text).replace("&", "&amp;").replace("[", "&#91;").replace("]", "&#93;")
    if is_param:
        out = out.replace(",", "&#44;")
    return out


def parse_cq_segments(text: str) -> list[dict[str, Any]]:
    """Decode an OneBot v11 CQ-code string into normalized message segments."""
    raw = str(text or "")
    segments: list[dict[str, Any]] = []
    pos = 0
    for match in _CQ_RE.finditer(raw):
        if match.start() > pos:
            plain = _cq_unescape(raw[pos : match.start()], is_param=False)
            if plain:
                segments.append({"type": "text", "data": {"text": plain}})
        seg_type = match.group(1)
        param_str = match.group(2) or ""
        data: dict[str, str] = {}
        if param_str.startswith(","):
            for pair in param_str[1:].split(","):
                if not pair:
                    continue
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    data[k.strip()] = _cq_unescape(v, is_param=True)
                else:
                    data[pair.strip()] = ""
        segments.append({"type": seg_type, "data": data})
        pos = match.end()
    if pos < len(raw):
        plain = _cq_unescape(raw[pos:], is_param=False)
        if plain:
            segments.append({"type": "text", "data": {"text": plain}})
    return segments


def build_cq_text(segments: list[dict[str, Any]]) -> str:
    """Encode normalized OneBot v11 message segments back into escaped CQ text."""
    parts: list[str] = []
    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        seg_type = str(seg.get("type") or "").strip()
        data = seg.get("data") if isinstance(seg.get("data"), dict) else {}
        if seg_type == "text":
            parts.append(_cq_escape(str(data.get("text") or ""), is_param=False))
        elif seg_type:
            kv = ",".join(f"{k}={_cq_escape(str(v), is_param=True)}" for k, v in data.items())
            parts.append(f"[CQ:{seg_type},{kv}]" if kv else f"[CQ:{seg_type}]")
    return "".join(parts)


def _segments_plain_text(segments: list[dict[str, Any]]) -> str:
    chunks: list[str] = []
    for seg in segments:
        if seg.get("type") == "text":
            chunks.append(str(seg.get("data", {}).get("text") or ""))
    return "".join(chunks).strip()


def build_action_payload(action: str, params: dict[str, Any] | None = None, echo: str = "") -> dict[str, Any]:
    """Validate and construct an OneBot v11 action request envelope."""
    act = (action or "").strip()
    if act not in ALLOWED_ONEBOT_ACTIONS:
        return {
            "ok": False,
            "error": f"Unsupported action: {act}",
            "supported_actions": sorted(ALLOWED_ONEBOT_ACTIONS.keys()),
        }
    payload_params = dict(params) if isinstance(params, dict) else {}
    required = ALLOWED_ONEBOT_ACTIONS[act]
    missing = [key for key in required if key not in payload_params or payload_params[key] in (None, "")]
    if missing:
        return {"ok": False, "error": f"Missing required parameter(s) for {act}: {', '.join(missing)}"}

    if not echo:
        digest = hashlib.sha256(f"{act}:{json.dumps(payload_params, sort_keys=True, ensure_ascii=False)}".encode("utf-8")).hexdigest()[:8]
        echo = f"echo-{digest}"
    return {
        "ok": True,
        "envelope": {"action": act, "params": payload_params, "echo": echo},
        "transport": "mock_local_bridge",
    }


def _merge_config(override: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if not isinstance(override, dict):
        return cfg
    for key in ("owner_id", "bot_id", "owner_level", "private_allowlist", "group_allowlist"):
        if key in override and override[key] is not None:
            cfg[key] = override[key]
    if isinstance(override.get("action_perms"), dict):
        cfg["action_perms"].update(override["action_perms"])
    if isinstance(override.get("policy"), dict):
        cfg["policy"].update(override["policy"])
    return cfg


def check_access(
    chat_kind: str,
    user_id: str,
    group_id: str = "",
    action_key: str = "",
    all_speakers_owner: bool = True,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate allowlist access, session permission tier, and sensitive action permissions."""
    cfg = _merge_config(config)
    kind = (chat_kind or "private").strip().lower()
    uid = str(user_id or "").strip()
    gid = str(group_id or "").strip()
    owner_id = str(cfg.get("owner_id") or "")
    is_owner = bool(uid and uid == owner_id)

    if kind == "private":
        priv_list = {str(x) for x in cfg.get("private_allowlist", [])}
        if is_owner:
            allowed, reason = True, "owner_dm"
        elif uid in priv_list:
            allowed, reason = True, "private_allowlist"
        else:
            allowed, reason = False, "not_in_private_allowlist"
    elif kind == "group":
        grp_list = {str(x) for x in cfg.get("group_allowlist", [])}
        if gid in grp_list:
            allowed, reason = True, "group_allowlist"
        else:
            allowed, reason = False, "not_in_group_allowlist"
    else:
        return {"ok": False, "error": f"Unsupported chat_kind: {chat_kind}. Use private or group."}

    # Groups never exceed 'social' tier regardless of speaker
    if kind == "private" and is_owner:
        owner_lvl = str(cfg.get("owner_level") or "full")
        tier = owner_lvl if owner_lvl in PERMISSION_LEVELS else "full"
    else:
        tier = "social" if allowed else "chat"

    action_check: dict[str, Any] | None = None
    if action_key:
        ak = str(action_key).strip()
        perm = str(cfg.get("action_perms", {}).get(ak, "owner"))
        if perm not in ACTION_PERM_LEVELS:
            perm = "owner"
        if perm == "off":
            action_check = {"action_key": ak, "policy": perm, "permitted": False, "reason": "disabled_by_policy"}
        elif perm == "all":
            action_check = {"action_key": ak, "policy": perm, "permitted": allowed, "reason": "allowed_all" if allowed else reason}
        else:
            ok_owner = kind == "private" and is_owner and bool(all_speakers_owner)
            action_check = {
                "action_key": ak,
                "policy": perm,
                "permitted": ok_owner,
                "reason": "owner_private_only" if ok_owner else "requires_owner_private_dm",
            }

    return {
        "ok": True,
        "chat_kind": kind,
        "user_id": uid,
        "group_id": gid,
        "is_owner": is_owner,
        "allowed": allowed,
        "reason": reason,
        "tier": tier,
        "action_check": action_check,
    }


def _in_quiet_hours(hour: int, quiet_hours: Any) -> bool:
    if not isinstance(quiet_hours, (list, tuple)) or len(quiet_hours) != 2:
        return False
    start, end = int(quiet_hours[0]) % 24, int(quiet_hours[1]) % 24
    h = int(hour) % 24
    if start == end:
        return False
    return start <= h < end if start < end else (h >= start or h < end)


def _topic_relevance(texts: list[str], interests: list[str], memory_score: float = 0.0) -> float:
    joined = " ".join(str(t) for t in texts).lower()
    hits = sum(1 for w in interests if w and str(w).lower() in joined)
    mem_bonus = max(0.0, min(1.0, float(memory_score))) * 0.5
    return round(min(1.0, hits * 0.3 + mem_bonus), 3)


def decide_group_reply(
    text: str,
    mentioned: bool = False,
    replied_to_bot: bool = False,
    at_other: bool = False,
    last_was_bot: bool = False,
    hour: int = 14,
    now_sec: float = 10_000.0,
    recent_times: list[float] | None = None,
    interject_times: list[float] | None = None,
    bot_reply_times: list[float] | None = None,
    recent_texts: list[str] | None = None,
    memory_score: float = 0.0,
    engaged_active: bool = False,
    engaged_run: int = 0,
    roll: float | None = None,
    policy_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Decide whether and how to reply to a group message (must/engaged/interject/none)."""
    cfg = _merge_config({"policy": policy_override} if policy_override else None)
    pol = cfg["policy"]
    body = str(text or "")
    rec_t = [float(t) for t in (recent_times or [])]
    int_t = [float(t) for t in (interject_times or [])]
    bot_t = [float(t) for t in (bot_reply_times or [])]
    context_texts = list(recent_texts or []) + [body]

    burst_window = float(pol.get("burst_window_sec", 120))
    burst_count = sum(1 for t in bot_t if now_sec - t < burst_window)
    wake_hit = "" if (at_other and not mentioned) else next((w for w in pol.get("wake_words", []) if w and str(w).lower() in body.lower()), "")
    short_followup = bool(burst_count > 0 and not last_was_bot and not at_other and len(body.strip()) <= 16 and _SHORT_FOLLOWUP_RE.search(body))
    direct_call = bool(mentioned or replied_to_bot or wake_hit or short_followup)
    relevance = _topic_relevance(context_texts, pol.get("interests", []), memory_score=memory_score)

    if burst_count >= int(pol.get("burst_max", 8)) and not direct_call:
        return {"ok": True, "reply": False, "mode": "none", "reason": "burst_brake_active", "relevance": relevance, "burst_count": burst_count}
    if mentioned:
        return {"ok": True, "reply": True, "mode": "must", "reason": "mentioned", "relevance": relevance, "burst_count": burst_count}
    if replied_to_bot:
        return {"ok": True, "reply": True, "mode": "must", "reason": "replied_to_bot", "relevance": relevance, "burst_count": burst_count}
    if wake_hit:
        return {"ok": True, "reply": True, "mode": "must", "reason": f"wake_word:{wake_hit}", "relevance": relevance, "burst_count": burst_count}
    if short_followup:
        return {"ok": True, "reply": True, "mode": "must", "reason": "short_followup", "relevance": relevance, "burst_count": burst_count}

    base_chance = float(pol.get("interject_chance", 0.18))
    if base_chance <= 0:
        return {"ok": True, "reply": False, "mode": "none", "reason": "interject_disabled", "relevance": relevance, "burst_count": burst_count}
    if _in_quiet_hours(hour, pol.get("quiet_hours", [1, 8])):
        return {"ok": True, "reply": False, "mode": "none", "reason": "quiet_hours", "relevance": relevance, "burst_count": burst_count}

    min_rel = float(pol.get("min_relevance", 0.25))
    if engaged_active and relevance >= min_rel and int(engaged_run) < int(pol.get("engaged_max", 5)):
        return {"ok": True, "reply": True, "mode": "engaged", "reason": "engaged_topic", "relevance": relevance, "burst_count": burst_count}

    last_hour_int = sum(1 for t in int_t if now_sec - t < 3600.0)
    if last_hour_int >= int(pol.get("max_per_hour", 6)):
        return {"ok": True, "reply": False, "mode": "none", "reason": "hourly_cap_reached", "relevance": relevance, "burst_count": burst_count}
    last_int = max(int_t) if int_t else -1e12
    if now_sec - last_int < float(pol.get("cooldown_sec", 90)):
        return {"ok": True, "reply": False, "mode": "none", "reason": "cooldown_active", "relevance": relevance, "burst_count": burst_count}
    recent_active = sum(1 for t in rec_t if now_sec - t < float(pol.get("active_window_sec", 300)))
    if recent_active < int(pol.get("min_recent_messages", 3)):
        return {"ok": True, "reply": False, "mode": "none", "reason": "group_not_active", "relevance": relevance, "burst_count": burst_count}
    if min_rel > 0 and relevance < min_rel:
        return {"ok": True, "reply": False, "mode": "none", "reason": "low_relevance", "relevance": relevance, "burst_count": burst_count}

    effective_chance = min(0.8, base_chance * (1.0 + 4.0 * relevance)) if min_rel > 0 else base_chance
    # Deterministic roll derived from message hash if caller does not specify roll
    sample = float(roll) if roll is not None else (int(hashlib.sha256(body.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF)
    if sample < effective_chance:
        return {
            "ok": True,
            "reply": True,
            "mode": "interject",
            "reason": "topic_interject",
            "relevance": relevance,
            "effective_chance": round(effective_chance, 3),
            "sample": round(sample, 3),
            "burst_count": burst_count,
        }
    return {
        "ok": True,
        "reply": False,
        "mode": "none",
        "reason": "probability_skip",
        "relevance": relevance,
        "effective_chance": round(effective_chance, 3),
        "sample": round(sample, 3),
        "burst_count": burst_count,
    }


def _normalize_for_match(text: str) -> tuple[str, list[int], list[int]]:
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for idx, ch in enumerate(str(text or "")):
        if ch in _ZERO_WIDTH_CHARS:
            continue
        cat = unicodedata.category(ch)
        if ch.isspace() or cat.startswith(("P", "S")):
            continue
        chars.append(ch.lower())
        starts.append(idx)
        ends.append(idx + 1)
    return "".join(chars), starts, ends


def run_leak_guard(
    outbound_text: str,
    prompt_sources: list[str] | None = None,
    user_text: str = "",
) -> dict[str, Any]:
    """Detect and strip leaked system/policy prompt fragments via 18/20-char shingles."""
    out = str(outbound_text or "")
    sources = [str(s) for s in (prompt_sources or []) if str(s).strip()]
    excluded, _, _ = _normalize_for_match(user_text)

    shingles: set[str] = set()
    for src in sources:
        for line in src.splitlines():
            norm_line, _, _ = _normalize_for_match(line)
            for size in _SHINGLE_SIZES:
                for i in range(max(0, len(norm_line) - size + 1)):
                    gram = norm_line[i : i + size]
                    if gram not in excluded:
                        shingles.add(gram)

    norm_out, starts, ends = _normalize_for_match(out)
    hits: list[tuple[int, int]] = []
    if shingles:
        for size in _SHINGLE_SIZES:
            for i in range(max(0, len(norm_out) - size + 1)):
                if norm_out[i : i + size] in shingles:
                    hits.append((starts[i], ends[i + size - 1]))

    # Merge overlapping spans
    hits.sort()
    merged: list[tuple[int, int]] = []
    for s, e in hits:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    cleaned = out
    for s, e in reversed(merged):
        cleaned = cleaned[:s] + cleaned[e:]
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()

    return {
        "ok": True,
        "leaked": bool(merged),
        "span_count": len(merged),
        "spans": [{"start": s, "end": e, "fragment": out[s:e]} for s, e in merged],
        "sanitized_text": cleaned,
    }


def route_event(
    event: dict[str, Any],
    candidate_reply: str = "",
    prompt_sources: list[str] | None = None,
    config: dict[str, Any] | None = None,
    hour: int = 14,
    roll: float | None = None,
) -> dict[str, Any]:
    """Simulate routing an inbound OneBot v11 event through policy, leak guard, and mock send."""
    if not isinstance(event, dict):
        return {"ok": False, "error": "event must be a JSON object."}
    cfg = _merge_config(config)
    msg_type = str(event.get("message_type") or "private").strip().lower()
    uid = str(event.get("user_id") or "")
    gid = str(event.get("group_id") or "")
    bot_id = str(cfg.get("bot_id") or "")
    raw_message = str(event.get("raw_message") or event.get("message") or "")
    segments = parse_cq_segments(raw_message)
    plain = _segments_plain_text(segments)

    mentioned = any(seg["type"] == "at" and str(seg["data"].get("qq")) == bot_id for seg in segments)
    at_other = any(seg["type"] == "at" and str(seg["data"].get("qq")) not in ("", bot_id, "all") for seg in segments)
    replied_to_bot = bool(event.get("replied_to_bot", False))

    access = check_access(chat_kind=msg_type, user_id=uid, group_id=gid, config=cfg)
    if not access["allowed"]:
        return {
            "ok": True,
            "accepted": False,
            "stage": "access_control",
            "reason": access["reason"],
            "access": access,
            "segments": segments,
            "outbound_action": None,
        }

    session_key = f"private:{uid}" if msg_type == "private" else f"group:{gid}"
    if msg_type == "group":
        decision = decide_group_reply(
            text=plain,
            mentioned=mentioned,
            replied_to_bot=replied_to_bot,
            at_other=at_other,
            hour=hour,
            recent_times=event.get("recent_times"),
            interject_times=event.get("interject_times"),
            bot_reply_times=event.get("bot_reply_times"),
            recent_texts=event.get("recent_texts"),
            memory_score=float(event.get("memory_score", 0.0)),
            roll=roll,
            policy_override=cfg.get("policy"),
        )
        if not decision["reply"]:
            return {
                "ok": True,
                "accepted": True,
                "session_key": session_key,
                "stage": "group_policy",
                "reply": False,
                "decision": decision,
                "access": access,
                "segments": segments,
                "outbound_action": None,
            }
    else:
        decision = {"ok": True, "reply": True, "mode": "must", "reason": "private_dm", "relevance": 1.0}

    reply_text = candidate_reply or f"Received: {plain or 'message'}"
    leak = run_leak_guard(reply_text, prompt_sources=prompt_sources, user_text=plain)
    final_text = leak["sanitized_text"] or "Understood."

    if msg_type == "private":
        action = build_action_payload("send_private_msg", {"user_id": uid, "message": final_text})
    else:
        action = build_action_payload("send_group_msg", {"group_id": gid, "message": final_text})

    return {
        "ok": True,
        "accepted": True,
        "session_key": session_key,
        "stage": "dispatched_mock",
        "reply": True,
        "access": access,
        "decision": decision,
        "segments": segments,
        "leak_guard": leak,
        "outbound_action": action.get("envelope"),
        "dispatched_at": _now_iso(),
    }


def get_status_config(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return normalized companion configuration and summary counters."""
    cfg = _merge_config(config)
    return {
        "ok": True,
        "plugin": PLUGIN_ID,
        "version": PLUGIN_VERSION,
        "transport_mode": "mock_local_bridge",
        "config": cfg,
        "summary": {
            "private_allow_count": len(cfg["private_allowlist"]),
            "group_allow_count": len(cfg["group_allowlist"]),
            "wake_words": len(cfg["policy"]["wake_words"]),
            "interests": len(cfg["policy"]["interests"]),
            "supported_actions": len(ALLOWED_ONEBOT_ACTIONS),
        },
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "companion_codec",
        "description": "Decode OneBot v11 CQ-code text into segments, encode segments back to CQ text, or build an action envelope.",
        "inputSchema": {
            "type": "object",
            "required": ["operation"],
            "properties": {
                "operation": {"type": "string", "enum": ["decode", "encode", "build_action"]},
                "text": {"type": "string"},
                "segments": {"type": "array", "items": {"type": "object"}},
                "action": {"type": "string"},
                "params": {"type": "object"},
                "echo": {"type": "string"},
            },
        },
    },
    {
        "name": "companion_check_access",
        "description": "Evaluate allowlist membership, session permission tier, and sensitive action permissions.",
        "inputSchema": {
            "type": "object",
            "required": ["chat_kind", "user_id"],
            "properties": {
                "chat_kind": {"type": "string", "enum": ["private", "group"]},
                "user_id": {"type": "string"},
                "group_id": {"type": "string"},
                "action_key": {"type": "string"},
                "all_speakers_owner": {"type": "boolean"},
                "config": {"type": "object"},
            },
        },
    },
    {
        "name": "companion_decide_reply",
        "description": "Evaluate group reply cadence policy (mentions, wake words, quiet hours, cooldown, burst brake, relevance).",
        "inputSchema": {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "mentioned": {"type": "boolean"},
                "replied_to_bot": {"type": "boolean"},
                "at_other": {"type": "boolean"},
                "last_was_bot": {"type": "boolean"},
                "hour": {"type": "integer"},
                "now_sec": {"type": "number"},
                "recent_times": {"type": "array", "items": {"type": "number"}},
                "interject_times": {"type": "array", "items": {"type": "number"}},
                "bot_reply_times": {"type": "array", "items": {"type": "number"}},
                "recent_texts": {"type": "array", "items": {"type": "string"}},
                "memory_score": {"type": "number"},
                "engaged_active": {"type": "boolean"},
                "engaged_run": {"type": "integer"},
                "roll": {"type": "number"},
                "policy_override": {"type": "object"},
            },
        },
    },
    {
        "name": "companion_leak_guard",
        "description": "Detect and strip leaked system/policy prompt fragments from outbound companion replies.",
        "inputSchema": {
            "type": "object",
            "required": ["outbound_text"],
            "properties": {
                "outbound_text": {"type": "string"},
                "prompt_sources": {"type": "array", "items": {"type": "string"}},
                "user_text": {"type": "string"},
            },
        },
    },
    {
        "name": "companion_route_event",
        "description": "Simulate end-to-end routing of an OneBot v11 message event with mock action dispatch.",
        "inputSchema": {
            "type": "object",
            "required": ["event"],
            "properties": {
                "event": {"type": "object"},
                "candidate_reply": {"type": "string"},
                "prompt_sources": {"type": "array", "items": {"type": "string"}},
                "config": {"type": "object"},
                "hour": {"type": "integer"},
                "roll": {"type": "number"},
            },
        },
    },
    {
        "name": "companion_status_config",
        "description": "Validate and return normalized companion configuration summary and supported OneBot v11 actions.",
        "inputSchema": {
            "type": "object",
            "properties": {"config": {"type": "object"}},
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool invocation by name."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "companion_codec":
        op = str(args.get("operation") or "").strip().lower()
        if op == "decode":
            segs = parse_cq_segments(str(args.get("text") or ""))
            return {"ok": True, "operation": "decode", "segments": segs, "plain_text": _segments_plain_text(segs)}
        if op == "encode":
            return {"ok": True, "operation": "encode", "text": build_cq_text(args.get("segments") or [])}
        if op == "build_action":
            return build_action_payload(str(args.get("action") or ""), args.get("params"), str(args.get("echo") or ""))
        return {"ok": False, "error": f"Unknown codec operation: {op}"}
    if name == "companion_check_access":
        return check_access(
            chat_kind=str(args.get("chat_kind") or "private"),
            user_id=str(args.get("user_id") or ""),
            group_id=str(args.get("group_id") or ""),
            action_key=str(args.get("action_key") or ""),
            all_speakers_owner=bool(args.get("all_speakers_owner", True)),
            config=args.get("config"),
        )
    if name == "companion_decide_reply":
        return decide_group_reply(
            text=str(args.get("text") or ""),
            mentioned=bool(args.get("mentioned", False)),
            replied_to_bot=bool(args.get("replied_to_bot", False)),
            at_other=bool(args.get("at_other", False)),
            last_was_bot=bool(args.get("last_was_bot", False)),
            hour=int(args.get("hour", 14)),
            now_sec=float(args.get("now_sec", 10_000.0)),
            recent_times=args.get("recent_times"),
            interject_times=args.get("interject_times"),
            bot_reply_times=args.get("bot_reply_times"),
            recent_texts=args.get("recent_texts"),
            memory_score=float(args.get("memory_score", 0.0)),
            engaged_active=bool(args.get("engaged_active", False)),
            engaged_run=int(args.get("engaged_run", 0)),
            roll=args.get("roll"),
            policy_override=args.get("policy_override"),
        )
    if name == "companion_leak_guard":
        return run_leak_guard(
            outbound_text=str(args.get("outbound_text") or ""),
            prompt_sources=args.get("prompt_sources"),
            user_text=str(args.get("user_text") or ""),
        )
    if name == "companion_route_event":
        return route_event(
            event=args.get("event") if isinstance(args.get("event"), dict) else {},
            candidate_reply=str(args.get("candidate_reply") or ""),
            prompt_sources=args.get("prompt_sources"),
            config=args.get("config"),
            hour=int(args.get("hour", 14)),
            roll=args.get("roll"),
        )
    if name == "companion_status_config":
        return get_status_config(config=args.get("config"))
    return {"ok": False, "error": f"Unknown tool: {name}", "available_tools": [t["name"] for t in TOOL_SPEC]}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI QQ Companion CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP tool specifications as JSON.")
    parser.add_argument("--tool", type=str, help="Invoke a named MCP tool.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of tool arguments.")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin": PLUGIN_ID, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0

    if parsed.tool:
        try:
            payload = json.loads(parsed.args or "{}")
            if not isinstance(payload, dict):
                raise ValueError("--args must decode to a JSON object.")
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 2
        result = handle_tool(parsed.tool, payload)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok", True) else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
