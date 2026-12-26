"""SuperAI Modular Pro OneBot v11 Companion Engine.

Pure Python 3.12 stdlib implementation with zero network imports:
- Sandboxed extension hook registry with explicit permission grants and fault isolation
- Multi-persona profile registry and deterministic weighted trait blender
- OneBot v11 segment codec, event normalizer, and mockable action transport
- Safe-default group/private rate-limit, quiet-hours, burst-brake, and moderation guard
- Per-conversation model routing priority resolver
- Proactive check-in scheduler honoring quiet hours and master switch
- Append-only audit console with dry-run outbound queue and stateful CLI/MCP interface
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any

PLUGIN_ID = "superai-qq-pro-bot"
API_VERSION = 1

HOOK_POINTS: tuple[str, ...] = (
    "group_decide",
    "prompt_build",
    "reply_split",
    "before_send",
    "model_select",
    "persona_inject",
)
SANDBOX_PERMISSIONS: frozenset[str] = frozenset({
    "read_events",
    "modify_prompt",
    "schedule_task",
    "send_message",
    "moderate_group",
    "manage_persona",
})
HIGH_RISK_PERMISSIONS: frozenset[str] = frozenset({"send_message", "moderate_group"})
MODULE_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
SEGMENT_RE = re.compile(r"\[CQ:([a-z0-9_]+)((?:,[^\]=]+=[^\]]*)*)\]")

DEFAULT_BLOCKED_TERMS: tuple[str, ...] = (
    "spam-link",
    "phishing-alert",
    "abuse-flood",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _escape_cq(value: str) -> str:
    return value.replace("&", "&amp;").replace("[", "&#91;").replace("]", "&#93;").replace(",", "&#44;")


def _unescape_cq(value: str) -> str:
    return value.replace("&#44;", ",").replace("&#91;", "[").replace("&#93;", "]").replace("&amp;", "&")


def parse_segments(raw: str | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parse OneBot v11 message string or array format into normalized segment dicts."""
    if isinstance(raw, list):
        out: list[dict[str, Any]] = []
        for item in raw:
            if isinstance(item, dict) and "type" in item:
                out.append({"type": str(item["type"]), "data": dict(item.get("data", {}))})
        return out
    text = str(raw or "")
    segments: list[dict[str, Any]] = []
    pos = 0
    for match in SEGMENT_RE.finditer(text):
        if match.start() > pos:
            plain = _unescape_cq(text[pos : match.start()])
            if plain:
                segments.append({"type": "text", "data": {"text": plain}})
        seg_type = match.group(1)
        data: dict[str, str] = {}
        raw_params = match.group(2)
        if raw_params:
            for pair in raw_params.lstrip(",").split(","):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    data[k.strip()] = _unescape_cq(v)
        segments.append({"type": seg_type, "data": data})
        pos = match.end()
    if pos < len(text):
        tail = _unescape_cq(text[pos:])
        if tail:
            segments.append({"type": "text", "data": {"text": tail}})
    return segments


def encode_segments(segments: list[dict[str, Any]]) -> str:
    """Serialize normalized OneBot v11 segments into compact wire text."""
    parts: list[str] = []
    for seg in segments:
        stype = str(seg.get("type", "text"))
        data = seg.get("data", {}) or {}
        if stype == "text":
            parts.append(str(data.get("text", "")))
        else:
            pairs = ",".join(f"{k}={_escape_cq(str(v))}" for k, v in data.items())
            parts.append(f"[CQ:{stype}{',' + pairs if pairs else ''}]")
    return "".join(parts)


def build_onebot_action(action: str, params: dict[str, Any], echo: str = "") -> dict[str, Any]:
    """Build a standard OneBot v11 action payload envelope."""
    allowed_actions = frozenset({
        "send_private_msg",
        "send_group_msg",
        "get_login_info",
        "set_group_ban",
        "delete_msg",
    })
    if action not in allowed_actions:
        raise ValueError(f"Unsupported OneBot action '{action}'")
    payload: dict[str, Any] = {"action": action, "params": dict(params)}
    if echo:
        payload["echo"] = echo
    return payload


def in_quiet_hours(hour: int, quiet_hours: list[int] | tuple[int, int]) -> bool:
    """Return True if hour (0-23) lies inside the [start, end) quiet window."""
    if not isinstance(quiet_hours, (list, tuple)) or len(quiet_hours) != 2:
        return False
    h = int(hour) % 24
    start = int(quiet_hours[0]) % 24
    end = int(quiet_hours[1]) % 24
    if start == end:
        return False
    return (start <= h < end) if start < end else (h >= start or h < end)


def topic_relevance(text: str, interests: list[str], memory_boost: float = 0.0) -> float:
    """Compute a bounded [0.0, 1.0] topic relevance score from interest keywords."""
    hay = text.lower()
    hits = sum(1 for kw in interests if kw and kw.lower() in hay)
    score = hits * 0.3 + max(0.0, min(1.0, float(memory_boost))) * 0.5
    return round(min(1.0, score), 3)


@dataclass
class ExtensionModule:
    """Sandboxed companion extension module registered on the hook kernel."""

    module_id: str
    name: str
    hooks: list[str]
    permissions: list[str]
    priority: int = 100
    enabled: bool = True
    builtin: bool = False
    version: str = "1.0.0"
    error_count: int = 0
    description: str = ""
    source: str = "builtin"

    def validate(self) -> None:
        if not MODULE_ID_RE.match(self.module_id):
            raise ValueError(f"Invalid module_id '{self.module_id}'; expected kebab-case 2-40 chars")
        bad_hooks = [h for h in self.hooks if h not in HOOK_POINTS]
        if bad_hooks:
            raise ValueError(f"Unsupported hook points: {bad_hooks}")
        bad_perms = [p for p in self.permissions if p not in SANDBOX_PERMISSIONS]
        if bad_perms:
            raise ValueError(f"Unsupported sandbox permissions: {bad_perms}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ExtensionModule:
        return cls(**raw)


@dataclass
class PersonaProfile:
    """Persona definition supporting multi-profile weighted blending."""

    persona_id: str
    name: str
    tone: str
    warmth: float
    verbosity: float
    humor: float
    wake_words: list[str] = field(default_factory=list)
    interests: list[str] = field(default_factory=list)
    traits: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PersonaProfile:
        return cls(**raw)


@dataclass
class ProactiveSlot:
    """Scheduled proactive check-in slot honoring quiet hours and master switch."""

    slot_id: str
    label: str
    target_scope: str
    target_id: str
    interval_minutes: int
    prompt_hint: str
    enabled: bool = True
    respect_quiet_hours: bool = True
    last_triggered_min: int = -10_000

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ProactiveSlot:
        return cls(**raw)


@dataclass
class PolicyConfig:
    """Safe-default companion policy (master switch off, dry-run enabled)."""

    enabled: bool = False
    dry_run: bool = True
    bot_alias: str = "companion-bot"
    owner_ids: list[str] = field(default_factory=lambda: ["user-owner-01"])
    allow_groups: list[str] = field(default_factory=lambda: ["group-demo-01"])
    allow_privates: list[str] = field(default_factory=lambda: ["user-owner-01"])
    quiet_hours: list[int] = field(default_factory=lambda: [1, 8])
    interject_chance: float = 0.25
    cooldown_sec: int = 60
    max_per_hour: int = 6
    burst_max: int = 6
    burst_window_sec: int = 120
    min_relevance: float = 0.25
    blocked_terms: list[str] = field(default_factory=lambda: list(DEFAULT_BLOCKED_TERMS))
    global_model: str = "superai-chat-default"
    private_default_model: str = ""
    group_default_model: str = ""
    private_models: dict[str, str] = field(default_factory=dict)
    group_models: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PolicyConfig:
        return cls(**raw)


class ProBotEngine:
    """Modular Pro OneBot v11 companion engine with mockable transport and audit console."""

    def __init__(self) -> None:
        self.policy = PolicyConfig()
        self._modules: dict[str, ExtensionModule] = {}
        self._personas: dict[str, PersonaProfile] = {}
        self._active_persona_weights: dict[str, float] = {}
        self._schedules: dict[str, ProactiveSlot] = {}
        self._audit_log: list[dict[str, Any]] = []
        self._outbound_queue: list[dict[str, Any]] = []
        self._interject_times: dict[str, list[float]] = {}
        self._reply_times: dict[str, list[float]] = {}
        self._seq = 1
        self._seed_defaults()

    def _next_id(self, prefix: str) -> str:
        val = f"{prefix}-{self._seq:04d}"
        self._seq += 1
        return val

    def _audit(self, kind: str, target: str, decision: str, detail: str) -> dict[str, Any]:
        entry = {
            "audit_id": self._next_id("aud"),
            "timestamp": _utc_now(),
            "kind": kind,
            "target": target,
            "decision": decision,
            "detail": detail[:220],
        }
        self._audit_log.append(entry)
        if len(self._audit_log) > 200:
            self._audit_log = self._audit_log[-200:]
        return entry

    def _seed_defaults(self) -> None:
        builtins = [
            ExtensionModule(
                module_id="mod-group-policy",
                name="Group Reply Policy",
                hooks=["group_decide"],
                permissions=["read_events"],
                priority=10,
                builtin=True,
                description="Controls wake-word, cooldown, quiet-hours, and burst-brake gating.",
            ),
            ExtensionModule(
                module_id="mod-persona-blender",
                name="Persona Profile Blender",
                hooks=["persona_inject", "prompt_build"],
                permissions=["manage_persona", "modify_prompt"],
                priority=20,
                builtin=True,
                description="Blends weighted persona traits without breaking cached prefixes.",
            ),
            ExtensionModule(
                module_id="mod-moderation-guard",
                name="Moderation & Rate Guard",
                hooks=["before_send"],
                permissions=["read_events", "moderate_group"],
                priority=30,
                builtin=True,
                description="Blocks forbidden terms and excessive outbound repetition.",
            ),
            ExtensionModule(
                module_id="mod-proactive-scheduler",
                name="Proactive Check-In Scheduler",
                hooks=["model_select"],
                permissions=["schedule_task", "read_events"],
                priority=40,
                builtin=True,
                description="Triggers quiet-hour-aware proactive check-in slots.",
            ),
        ]
        for mod in builtins:
            self._modules[mod.module_id] = mod

        personas = [
            PersonaProfile(
                persona_id="calm-mentor",
                name="Calm Mentor",
                tone="composed and concise",
                warmth=0.65,
                verbosity=0.45,
                humor=0.25,
                wake_words=["mentor", "助手"],
                interests=["architecture", "python", "design", "读书"],
                traits=["structured", "patient", "evidence-first"],
            ),
            PersonaProfile(
                persona_id="witty-companion",
                name="Witty Companion",
                tone="playful and upbeat",
                warmth=0.88,
                verbosity=0.60,
                humor=0.82,
                wake_words=["buddy", "小伙伴"],
                interests=["music", "games", "coffee", "猫", "天气"],
                traits=["expressive", "curious", "encouraging"],
            ),
            PersonaProfile(
                persona_id="strict-reviewer",
                name="Strict Reviewer",
                tone="direct and analytical",
                warmth=0.35,
                verbosity=0.35,
                humor=0.10,
                wake_words=["review", "审查"],
                interests=["security", "testing", "performance"],
                traits=["precise", "skeptical", "concise"],
            ),
        ]
        for p in personas:
            self._personas[p.persona_id] = p
        self._active_persona_weights = {"calm-mentor": 0.7, "witty-companion": 0.3}

        self._schedules["slot-morning"] = ProactiveSlot(
            slot_id="slot-morning",
            label="Morning Digest Check-In",
            target_scope="private",
            target_id="user-owner-01",
            interval_minutes=1440,
            prompt_hint="Share a concise morning task overview.",
            enabled=True,
            respect_quiet_hours=True,
        )

    # ---- Extension module kernel -------------------------------------------

    def register_module(
        self,
        module_id: str,
        name: str,
        hooks: list[str],
        permissions: list[str],
        priority: int = 100,
        description: str = "",
        approve_high_risk: bool = False,
    ) -> dict[str, Any]:
        risky = [p for p in permissions if p in HIGH_RISK_PERMISSIONS]
        if risky and not approve_high_risk:
            raise ValueError(f"High-risk permissions {risky} require approve_high_risk=true")
        existing = self._modules.get(module_id)
        mod = ExtensionModule(
            module_id=module_id,
            name=name.strip() or module_id,
            hooks=list(hooks),
            permissions=list(permissions),
            priority=int(priority),
            enabled=True,
            builtin=False,
            description=description[:200],
            source="user-override" if (existing and existing.builtin) else "user",
        )
        mod.validate()
        self._modules[module_id] = mod
        self._audit("module", module_id, "registered", f"hooks={mod.hooks} perms={mod.permissions}")
        return mod.to_dict()

    def set_module_enabled(self, module_id: str, enabled: bool) -> dict[str, Any]:
        mod = self._modules.get(module_id)
        if mod is None:
            raise KeyError(f"Unknown module_id: {module_id}")
        mod.enabled = bool(enabled)
        self._audit("module", module_id, "enabled" if enabled else "disabled", f"source={mod.source}")
        return mod.to_dict()

    def active_hooks(self, hook_point: str) -> list[dict[str, Any]]:
        if hook_point not in HOOK_POINTS:
            raise ValueError(f"Unknown hook_point '{hook_point}'")
        mods = [m for m in self._modules.values() if m.enabled and hook_point in m.hooks]
        mods.sort(key=lambda m: (m.priority, m.module_id))
        return [m.to_dict() for m in mods]

    # ---- Multi-persona engine ----------------------------------------------

    def register_persona(self, profile: PersonaProfile) -> dict[str, Any]:
        pid = profile.persona_id.strip()
        if not pid:
            raise ValueError("persona_id must be non-empty")
        profile.warmth = max(0.0, min(1.0, float(profile.warmth)))
        profile.verbosity = max(0.0, min(1.0, float(profile.verbosity)))
        profile.humor = max(0.0, min(1.0, float(profile.humor)))
        self._personas[pid] = profile
        self._audit("persona", pid, "registered", profile.name)
        return profile.to_dict()

    def blend_personas(self, weights: dict[str, float]) -> dict[str, Any]:
        if not weights:
            raise ValueError("weights must contain at least one persona_id")
        resolved: list[tuple[PersonaProfile, float]] = []
        total_w = 0.0
        for pid, raw_w in weights.items():
            w = float(raw_w)
            if w <= 0:
                continue
            prof = self._personas.get(pid)
            if prof is None:
                raise KeyError(f"Unknown persona_id: {pid}")
            resolved.append((prof, w))
            total_w += w
        if total_w <= 0:
            raise ValueError("at least one positive weight is required")

        norm = {p.persona_id: round(w / total_w, 4) for p, w in resolved}
        self._active_persona_weights = norm
        warmth = round(sum(p.warmth * (w / total_w) for p, w in resolved), 3)
        verbosity = round(sum(p.verbosity * (w / total_w) for p, w in resolved), 3)
        humor = round(sum(p.humor * (w / total_w) for p, w in resolved), 3)
        dominant = max(resolved, key=lambda pair: pair[1])[0]

        wake_words: list[str] = []
        interests: list[str] = []
        traits: list[str] = []
        for p, _ in resolved:
            for item in p.wake_words:
                if item not in wake_words:
                    wake_words.append(item)
            for item in p.interests:
                if item not in interests:
                    interests.append(item)
            for item in p.traits:
                if item not in traits:
                    traits.append(item)

        self._audit("persona", "blend", "updated", json.dumps(norm, ensure_ascii=False))
        return {
            "weights": norm,
            "dominant_persona": dominant.persona_id,
            "tone": dominant.tone,
            "metrics": {"warmth": warmth, "verbosity": verbosity, "humor": humor},
            "wake_words": wake_words,
            "interests": interests,
            "traits": traits,
        }

    # ---- Model routing & moderation ----------------------------------------

    def resolve_model(self, scope: str, target_id: str) -> str:
        if scope == "private":
            if target_id in self.policy.private_models:
                return self.policy.private_models[target_id]
            if self.policy.private_default_model:
                return self.policy.private_default_model
        elif scope == "group":
            if target_id in self.policy.group_models:
                return self.policy.group_models[target_id]
            if self.policy.group_default_model:
                return self.policy.group_default_model
        return self.policy.global_model

    def moderate_text(self, text: str) -> dict[str, Any]:
        low = text.lower()
        hits = [term for term in self.policy.blocked_terms if term and term.lower() in low]
        if hits:
            return {"allowed": False, "reason": "blocked_term", "matched": hits}
        if len(text) > 2000:
            return {"allowed": False, "reason": "message_too_long", "matched": []}
        return {"allowed": True, "reason": "clean", "matched": []}

    # ---- OneBot v11 event processing ---------------------------------------

    def process_event(
        self,
        event: dict[str, Any],
        now_ts: float = 1_700_000_000.0,
        hour: int = 14,
        memory_boost: float = 0.0,
    ) -> dict[str, Any]:
        msg_type = str(event.get("message_type", "group")).strip().lower()
        user_id = str(event.get("user_id", "user-guest-01"))
        group_id = str(event.get("group_id", "")) if msg_type == "group" else ""
        target_id = group_id if msg_type == "group" else user_id
        segments = parse_segments(event.get("message", ""))
        plain_text = " ".join(s["data"].get("text", "") for s in segments if s["type"] == "text").strip()
        mentioned = any(s["type"] == "at" and str(s["data"].get("qq", "")) in {"self", self.policy.bot_alias} for s in segments)
        replied_to_bot = bool(event.get("replied_to_bot", False))
        from_owner = user_id in self.policy.owner_ids

        # Allowlist gate
        if msg_type == "group" and self.policy.allow_groups and group_id not in self.policy.allow_groups:
            entry = self._audit("event", target_id, "blocked", "group_not_allowlisted")
            return {"reply": False, "mode": "none", "reason": "group_not_allowlisted", "audit": entry}
        if msg_type == "private" and self.policy.allow_privates and user_id not in self.policy.allow_privates:
            entry = self._audit("event", target_id, "blocked", "private_not_allowlisted")
            return {"reply": False, "mode": "none", "reason": "private_not_allowlisted", "audit": entry}

        # Moderation check
        mod_check = self.moderate_text(plain_text)
        if not mod_check["allowed"]:
            entry = self._audit("moderation", target_id, "blocked", mod_check["reason"])
            return {"reply": False, "mode": "none", "reason": mod_check["reason"], "matched": mod_check["matched"], "audit": entry}

        blended = self.blend_personas(self._active_persona_weights)
        rel = topic_relevance(plain_text, blended["interests"], memory_boost=memory_boost)
        wake_hit = any(w.lower() in plain_text.lower() for w in blended["wake_words"] if w)

        should_reply = False
        mode = "none"
        reason = "ignored"

        if msg_type == "private":
            should_reply = True
            mode = "must"
            reason = "private_direct"
        else:
            # Burst brake check
            recent_replies = [t for t in self._reply_times.get(target_id, []) if now_ts - t < self.policy.burst_window_sec]
            self._reply_times[target_id] = recent_replies
            if len(recent_replies) >= self.policy.burst_max and not (from_owner and (mentioned or replied_to_bot)):
                reason = "burst_brake_active"
            elif mentioned:
                should_reply, mode, reason = True, "must", "mentioned"
            elif replied_to_bot:
                should_reply, mode, reason = True, "must", "replied_to_bot"
            elif wake_hit:
                should_reply, mode, reason = True, "must", "wake_word"
            elif in_quiet_hours(hour, self.policy.quiet_hours):
                reason = "quiet_hours"
            else:
                interjects = [t for t in self._interject_times.get(target_id, []) if now_ts - t < 3600]
                self._interject_times[target_id] = interjects
                if len(interjects) >= self.policy.max_per_hour:
                    reason = "hourly_cap_reached"
                elif interjects and (now_ts - max(interjects)) < self.policy.cooldown_sec:
                    reason = "cooldown_active"
                elif rel >= self.policy.min_relevance:
                    should_reply, mode, reason = True, "interject", f"topic_relevant:{rel}"
                else:
                    reason = f"low_relevance:{rel}"

        if not should_reply:
            entry = self._audit("event", target_id, "skipped", reason)
            return {"reply": False, "mode": mode, "reason": reason, "relevance": rel, "audit": entry}

        selected_model = self.resolve_model(msg_type, target_id)
        hooks_fired = [m["module_id"] for h in ("group_decide", "persona_inject", "prompt_build", "model_select", "before_send") for m in self.active_hooks(h)]
        reply_text = f"[{blended['dominant_persona']}] Reply ({mode}) via {selected_model}: {plain_text[:80]}"

        action_name = "send_group_msg" if msg_type == "group" else "send_private_msg"
        action_params: dict[str, Any] = {"message": encode_segments([{"type": "text", "data": {"text": reply_text}}])}
        if msg_type == "group":
            action_params["group_id"] = group_id
        else:
            action_params["user_id"] = user_id
        action = build_onebot_action(action_name, action_params, echo=self._next_id("echo"))

        dispatched = False
        if self.policy.enabled and not self.policy.dry_run:
            dispatched = True
            self._outbound_queue.append(action)
            self._reply_times.setdefault(target_id, []).append(now_ts)
            if mode == "interject":
                self._interject_times.setdefault(target_id, []).append(now_ts)
            decision = "dispatched"
        else:
            self._outbound_queue.append({**action, "dry_run": True})
            decision = "dry_run" if self.policy.dry_run else "master_off"

        entry = self._audit("event", target_id, decision, f"mode={mode} model={selected_model} reason={reason}")
        return {
            "reply": True,
            "mode": mode,
            "reason": reason,
            "relevance": rel,
            "model": selected_model,
            "dispatched": dispatched,
            "dry_run": self.policy.dry_run or not self.policy.enabled,
            "action": action,
            "hooks_fired": sorted(set(hooks_fired)),
            "audit": entry,
        }

    # ---- Proactive scheduler -----------------------------------------------

    def upsert_schedule(self, slot: ProactiveSlot) -> dict[str, Any]:
        if slot.interval_minutes < 1:
            raise ValueError("interval_minutes must be at least 1")
        self._schedules[slot.slot_id] = slot
        self._audit("schedule", slot.slot_id, "upserted", f"interval={slot.interval_minutes}m enabled={slot.enabled}")
        return slot.to_dict()

    def evaluate_schedules(self, hour: int, current_minute: int) -> dict[str, Any]:
        due: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for slot in self._schedules.values():
            if not slot.enabled:
                skipped.append({"slot_id": slot.slot_id, "reason": "disabled"})
                continue
            if slot.respect_quiet_hours and in_quiet_hours(hour, self.policy.quiet_hours):
                skipped.append({"slot_id": slot.slot_id, "reason": "quiet_hours"})
                continue
            if current_minute - slot.last_triggered_min >= slot.interval_minutes:
                slot.last_triggered_min = current_minute
                due.append({
                    "slot_id": slot.slot_id,
                    "label": slot.label,
                    "target_scope": slot.target_scope,
                    "target_id": slot.target_id,
                    "prompt_hint": slot.prompt_hint,
                    "dry_run": not (self.policy.enabled and not self.policy.dry_run),
                })
                self._audit("schedule", slot.slot_id, "triggered", f"hour={hour} min={current_minute}")
            else:
                skipped.append({"slot_id": slot.slot_id, "reason": "interval_not_elapsed"})
        return {"due": due, "skipped": skipped, "master_enabled": self.policy.enabled}

    # ---- Console snapshot & persistence ------------------------------------

    def console_snapshot(self, audit_limit: int = 20) -> dict[str, Any]:
        return {
            "api_version": API_VERSION,
            "policy": self.policy.to_dict(),
            "modules": [m.to_dict() for m in sorted(self._modules.values(), key=lambda x: (x.priority, x.module_id))],
            "personas": [p.to_dict() for p in self._personas.values()],
            "active_persona_weights": dict(self._active_persona_weights),
            "schedules": [s.to_dict() for s in self._schedules.values()],
            "outbound_queue_size": len(self._outbound_queue),
            "recent_outbound": self._outbound_queue[-5:],
            "audit_count": len(self._audit_log),
            "audit_log": self._audit_log[-max(1, min(100, int(audit_limit))):],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": PLUGIN_ID,
            "seq": self._seq,
            "policy": self.policy.to_dict(),
            "modules": [m.to_dict() for m in self._modules.values()],
            "personas": [p.to_dict() for p in self._personas.values()],
            "active_persona_weights": dict(self._active_persona_weights),
            "schedules": [s.to_dict() for s in self._schedules.values()],
            "audit_log": self._audit_log[-200:],
            "outbound_queue": self._outbound_queue[-50:],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ProBotEngine:
        eng = cls()
        eng._seq = int(raw.get("seq", 1))
        if "policy" in raw:
            eng.policy = PolicyConfig.from_dict(raw["policy"])
        if "modules" in raw:
            eng._modules = {item["module_id"]: ExtensionModule.from_dict(item) for item in raw["modules"]}
        if "personas" in raw:
            eng._personas = {item["persona_id"]: PersonaProfile.from_dict(item) for item in raw["personas"]}
        if "active_persona_weights" in raw:
            eng._active_persona_weights = dict(raw["active_persona_weights"])
        if "schedules" in raw:
            eng._schedules = {item["slot_id"]: ProactiveSlot.from_dict(item) for item in raw["schedules"]}
        eng._audit_log = list(raw.get("audit_log", []))
        eng._outbound_queue = list(raw.get("outbound_queue", []))
        return eng


# ---------------------------------------------------------------------------
# MCP TOOL_SPEC & dispatcher
# ---------------------------------------------------------------------------

TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "probot_module_manage",
        "description": "List, register, or toggle sandboxed extension hook modules with permission checks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "register", "toggle", "active_hooks"], "default": "list"},
                "module_id": {"type": "string"},
                "name": {"type": "string"},
                "hooks": {"type": "array", "items": {"type": "string"}},
                "permissions": {"type": "array", "items": {"type": "string"}},
                "priority": {"type": "integer", "default": 100},
                "enabled": {"type": "boolean"},
                "approve_high_risk": {"type": "boolean", "default": False},
                "hook_point": {"type": "string"},
            },
        },
    },
    {
        "name": "probot_persona_blend",
        "description": "Register personas or blend multiple persona profiles with normalized weights.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "register", "blend"], "default": "list"},
                "persona": {"type": "object"},
                "weights": {"type": "object"},
            },
        },
    },
    {
        "name": "probot_event_process",
        "description": "Process a OneBot v11 message event through moderation, rate-limit, hooks, and mockable transport.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event": {"type": "object"},
                "now_ts": {"type": "number", "default": 1700000000},
                "hour": {"type": "integer", "minimum": 0, "maximum": 23, "default": 14},
                "memory_boost": {"type": "number", "default": 0.0},
            },
            "required": ["event"],
        },
    },
    {
        "name": "probot_policy_update",
        "description": "Update master switch, dry-run mode, quiet hours, rate limits, moderation terms, or model routing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean"},
                "dry_run": {"type": "boolean"},
                "quiet_hours": {"type": "array", "items": {"type": "integer"}},
                "cooldown_sec": {"type": "integer", "minimum": 0},
                "burst_max": {"type": "integer", "minimum": 1},
                "blocked_terms": {"type": "array", "items": {"type": "string"}},
                "global_model": {"type": "string"},
                "private_default_model": {"type": "string"},
                "group_default_model": {"type": "string"},
                "private_models": {"type": "object"},
                "group_models": {"type": "object"},
            },
        },
    },
    {
        "name": "probot_scheduler_manage",
        "description": "Create/update proactive check-in slots or evaluate due check-ins respecting quiet hours.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "upsert", "evaluate"], "default": "list"},
                "slot": {"type": "object"},
                "hour": {"type": "integer", "minimum": 0, "maximum": 23, "default": 10},
                "current_minute": {"type": "integer", "default": 0},
            },
        },
    },
    {
        "name": "probot_audit_console",
        "description": "Inspect policy, modules, personas, outbound mock queue, and recent audit entries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "audit_limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
        },
    },
]

_ENGINE = ProBotEngine()


def reset_engine() -> None:
    """Reset the module-level companion engine (useful for isolated tests)."""
    global _ENGINE
    _ENGINE = ProBotEngine()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the Pro companion engine."""
    args = dict(arguments) if arguments else {}
    try:
        if name == "probot_module_manage":
            action = str(args.get("action", "list"))
            if action == "list":
                return {"ok": True, "plugin_id": PLUGIN_ID, "modules": _ENGINE.console_snapshot()["modules"]}
            if action == "register":
                mod = _ENGINE.register_module(
                    module_id=str(args.get("module_id", "")),
                    name=str(args.get("name", "")),
                    hooks=list(args.get("hooks", [])),
                    permissions=list(args.get("permissions", [])),
                    priority=int(args.get("priority", 100)),
                    description=str(args.get("description", "")),
                    approve_high_risk=bool(args.get("approve_high_risk", False)),
                )
                return {"ok": True, "plugin_id": PLUGIN_ID, "module": mod}
            if action == "toggle":
                mod = _ENGINE.set_module_enabled(str(args.get("module_id", "")), bool(args.get("enabled", True)))
                return {"ok": True, "plugin_id": PLUGIN_ID, "module": mod}
            if action == "active_hooks":
                return {"ok": True, "plugin_id": PLUGIN_ID, "modules": _ENGINE.active_hooks(str(args.get("hook_point", "")))}
            raise ValueError(f"Unsupported module action '{action}'")

        if name == "probot_persona_blend":
            action = str(args.get("action", "list"))
            if action == "list":
                snap = _ENGINE.console_snapshot()
                return {"ok": True, "plugin_id": PLUGIN_ID, "personas": snap["personas"], "weights": snap["active_persona_weights"]}
            if action == "register":
                raw_p = args.get("persona")
                if not isinstance(raw_p, dict):
                    raise ValueError("'persona' must be an object")
                prof = PersonaProfile.from_dict(raw_p)
                return {"ok": True, "plugin_id": PLUGIN_ID, "persona": _ENGINE.register_persona(prof)}
            if action == "blend":
                blended = _ENGINE.blend_personas(dict(args.get("weights") or {}))
                return {"ok": True, "plugin_id": PLUGIN_ID, **blended}
            raise ValueError(f"Unsupported persona action '{action}'")

        if name == "probot_event_process":
            event = args.get("event")
            if not isinstance(event, dict):
                raise ValueError("'event' must be a OneBot v11 message object")
            res = _ENGINE.process_event(
                event=event,
                now_ts=float(args.get("now_ts", 1_700_000_000.0)),
                hour=int(args.get("hour", 14)),
                memory_boost=float(args.get("memory_boost", 0.0)),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, **res}

        if name == "probot_policy_update":
            pol = _ENGINE.policy
            for field_name in (
                "enabled", "dry_run", "quiet_hours", "cooldown_sec", "burst_max",
                "blocked_terms", "global_model", "private_default_model",
                "group_default_model", "private_models", "group_models",
            ):
                if field_name in args:
                    setattr(pol, field_name, args[field_name])
            _ENGINE._audit("policy", "global", "updated", f"enabled={pol.enabled} dry_run={pol.dry_run}")
            return {"ok": True, "plugin_id": PLUGIN_ID, "policy": pol.to_dict()}

        if name == "probot_scheduler_manage":
            action = str(args.get("action", "list"))
            if action == "list":
                return {"ok": True, "plugin_id": PLUGIN_ID, "schedules": _ENGINE.console_snapshot()["schedules"]}
            if action == "upsert":
                raw_slot = args.get("slot")
                if not isinstance(raw_slot, dict):
                    raise ValueError("'slot' must be an object")
                slot = ProactiveSlot.from_dict(raw_slot)
                return {"ok": True, "plugin_id": PLUGIN_ID, "slot": _ENGINE.upsert_schedule(slot)}
            if action == "evaluate":
                res = _ENGINE.evaluate_schedules(hour=int(args.get("hour", 10)), current_minute=int(args.get("current_minute", 0)))
                return {"ok": True, "plugin_id": PLUGIN_ID, **res}
            raise ValueError(f"Unsupported scheduler action '{action}'")

        if name == "probot_audit_console":
            return {"ok": True, "plugin_id": PLUGIN_ID, **_ENGINE.console_snapshot(int(args.get("audit_limit", 20)))}

        raise ValueError(f"Unknown tool: {name}")
    except (ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "plugin_id": PLUGIN_ID, "error": str(exc), "tool": name}


def _load_state(path: Path) -> None:
    global _ENGINE
    if not path.exists():
        return
    _ENGINE = ProBotEngine.from_dict(json.loads(path.read_text(encoding="utf-8")))


def _save_state(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_ENGINE.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, --args, and --state-file."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Pro Companion Bot Engine")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="MCP tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of tool arguments.")
    parser.add_argument("--state-file", type=str, default="", help="Optional JSON file for state persistence.")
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
