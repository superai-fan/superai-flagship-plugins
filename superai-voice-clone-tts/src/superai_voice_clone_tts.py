"""Pure Python 3.12 stdlib engine for SuperAI Voice Clone TTS Studio.

Implements:
- Curated dual-mode voice preset library (local GSV-Lite clone + cloud quick mode)
- Markdown/URL/code/emoji TTS text cleaner
- Abbreviation-safe progressive sentence segmenter (Chinese & English)
- Reference audio clip QA validator for voice cloning readiness
- Emotion & prosody markup builder with duration estimation
- Dual-mode local/cloud synthesis router with offline-only privacy guard
- Auto-read & barge-in rule evaluator
- LRU audio-store metadata index with safe filename enforcement
- Setup checklist & provider migration resolver
- MCP TOOL_SPEC / handle_tool dispatcher and CLI entrypoint
"""

from __future__ import annotations

import argparse
import collections
import copy
import hashlib
import json
import re
import sys
import time
from typing import Any

PLUGIN_ID = "superai-voice-clone-tts"
PLUGIN_VERSION = "1.0.0"

MAX_TEXT_LENGTH = 6000
MAX_SEGMENTED_LENGTH = 30000
DEFAULT_SEGMENT_MAX_CHARS = 800
SAFE_AUDIO_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+\.(wav|mp3|ogg|flac)$")

VOICE_PRESETS: list[dict[str, Any]] = [
    {
        "id": "zh-CN-XiaoxiaoNeural",
        "name": "Xiaoxiao (Cloud)",
        "provider": "cloud_edge",
        "language": "zh-CN",
        "gender": "female",
        "style": "warm-assistant",
        "cloneable": False,
        "format": "mp3",
    },
    {
        "id": "zh-CN-YunxiNeural",
        "name": "Yunxi (Cloud)",
        "provider": "cloud_edge",
        "language": "zh-CN",
        "gender": "male",
        "style": "clear-narration",
        "cloneable": False,
        "format": "mp3",
    },
    {
        "id": "zh-CN-YunjianNeural",
        "name": "Yunjian (Cloud)",
        "provider": "cloud_edge",
        "language": "zh-CN",
        "gender": "male",
        "style": "documentary",
        "cloneable": False,
        "format": "mp3",
    },
    {
        "id": "zh-CN-XiaoyiNeural",
        "name": "Xiaoyi (Cloud)",
        "provider": "cloud_edge",
        "language": "zh-CN",
        "gender": "female",
        "style": "lively-chat",
        "cloneable": False,
        "format": "mp3",
    },
    {
        "id": "en-US-AriaNeural",
        "name": "Aria (Cloud)",
        "provider": "cloud_edge",
        "language": "en-US",
        "gender": "female",
        "style": "conversational",
        "cloneable": False,
        "format": "mp3",
    },
    {
        "id": "en-US-GuyNeural",
        "name": "Guy (Cloud)",
        "provider": "cloud_edge",
        "language": "en-US",
        "gender": "male",
        "style": "newscast",
        "cloneable": False,
        "format": "mp3",
    },
    {
        "id": "local-narrator-zh",
        "name": "Local Narrator ZH (GSV-Lite)",
        "provider": "local_gsv",
        "language": "zh-CN",
        "gender": "female",
        "style": "neutral-clone",
        "cloneable": True,
        "format": "wav",
    },
    {
        "id": "local-calm-zh",
        "name": "Local Calm ZH (GSV-Lite)",
        "provider": "local_gsv",
        "language": "zh-CN",
        "gender": "male",
        "style": "calm-clone",
        "cloneable": True,
        "format": "wav",
    },
    {
        "id": "local-warm-en",
        "name": "Local Warm EN (GSV-Lite)",
        "provider": "local_gsv",
        "language": "en-US",
        "gender": "female",
        "style": "warm-clone",
        "cloneable": True,
        "format": "wav",
    },
]

EMOTION_PROFILES: dict[str, dict[str, Any]] = {
    "neutral": {"rate_delta": 0.0, "pitch_delta": 0, "volume_delta": 0, "pause_ms": 220},
    "warm": {"rate_delta": -0.05, "pitch_delta": 1, "volume_delta": 0, "pause_ms": 280},
    "cheerful": {"rate_delta": 0.08, "pitch_delta": 4, "volume_delta": 3, "pause_ms": 180},
    "calm": {"rate_delta": -0.10, "pitch_delta": -2, "volume_delta": -3, "pause_ms": 340},
    "serious": {"rate_delta": -0.04, "pitch_delta": -3, "volume_delta": 0, "pause_ms": 300},
    "urgent": {"rate_delta": 0.14, "pitch_delta": 2, "volume_delta": 5, "pause_ms": 120},
}

_ABBR_RE = re.compile(
    r"\b(?:e\.g|i\.e|Mr|Mrs|Ms|Dr|St|Mt|Sr|Jr|vs|etc|approx|Fig|No|Dept|Jan|Feb|Mar|Apr|Aug|Sept|Sep|Oct|Nov|Dec)\.(?=[\s,;:)])"
)
_SENT_TOKEN = "\u0000"
_DOT_HOLD = "\u0001"
_EMOJI_RE = re.compile(
    "["
    "\U0001F1E6-\U0001F1FF"
    "\U0001F300-\U0001FAFF"
    "\u2600-\u27BF"
    "\u200D"
    "\uFE0F"
    "]+"
)


def list_voices(provider: str | None = None, language: str | None = None) -> list[dict[str, Any]]:
    """Filter the curated voice preset library by provider and/or language prefix."""
    items = VOICE_PRESETS
    if provider:
        prov = provider.strip().lower()
        items = [v for v in items if v["provider"].lower() == prov]
    if language:
        lang = language.strip().lower()
        items = [v for v in items if v["language"].lower().startswith(lang)]
    return [copy.deepcopy(v) for v in items]


def _get_voice(voice_id: str) -> dict[str, Any] | None:
    for v in VOICE_PRESETS:
        if v["id"] == voice_id:
            return v
    return None


def clean_tts_text(text: str) -> str:
    """Clean markdown, links, code blocks, tables, and emojis for natural speech synthesis."""
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    s = text
    # Convert markdown links BEFORE stripping bare URLs so trailing labels stay intact
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"https?://\S+", "", s)
    # Remove fenced and inline code
    s = re.sub(r"```[\s\S]*?```", "", s)
    s = re.sub(r"`[^`]*`", "", s)
    # Strip markdown structural markers
    s = re.sub(r"^#{1,6}\s+", "", s, flags=re.MULTILINE)
    s = re.sub(r"^>\s?", "", s, flags=re.MULTILINE)
    s = re.sub(r"^\s*[-*+]\s+", "", s, flags=re.MULTILINE)
    s = re.sub(r"^\s*\d+[.)]\s+", "", s, flags=re.MULTILINE)
    # Remove markdown table data rows, then separator rows
    s = re.sub(r"^\s*\|.*\|\s*$", "", s, flags=re.MULTILINE)
    s = re.sub(r"^\s*\|?[\s\-|:]+\|?\s*$", "", s, flags=re.MULTILINE)
    # Unwrap emphasis and strikethrough
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"(^|\s)\*([^*\n]+)\*(?=\s|$)", r"\1\2", s)
    s = re.sub(r"~~([^~]+)~~", r"\1", s)
    s = re.sub(r"(^|\s)_([^_\n]+)_(?=\s|$)", r"\1\2", s)
    # Strip pictographs / emojis
    s = _EMOJI_RE.sub("", s)
    # Collapse whitespace
    s = re.sub(r"\s+", " ", s).strip()
    return s


def split_segments(text: str, max_chars: int = DEFAULT_SEGMENT_MAX_CHARS) -> list[str]:
    """Split long bilingual text into sentence-aligned segments without breaking decimals or abbreviations."""
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars < 10:
        raise ValueError("max_chars must be an integer >= 10")
    cleaned = (text or "").strip()
    if not cleaned:
        return []

    held = _ABBR_RE.sub(lambda m: m.group(0)[:-1] + _DOT_HOLD, cleaned)
    marked = re.sub(r"([。！？…；;!?])", r"\1" + _SENT_TOKEN, held)
    marked = re.sub(r"([.])(?=\s|$)", r"\1" + _SENT_TOKEN, marked)
    marked = marked.replace("、", "、" + _SENT_TOKEN)

    atoms = [part.replace(_DOT_HOLD, ".").strip() for part in marked.split(_SENT_TOKEN)]
    atoms = [a for a in atoms if a]

    segments: list[str] = []
    buf = ""

    def flush() -> None:
        nonlocal buf
        if buf:
            segments.append(buf)
            buf = ""

    for atom in atoms:
        if len(atom) > max_chars:
            flush()
            for idx in range(0, len(atom), max_chars):
                segments.append(atom[idx : idx + max_chars])
            continue
        if buf and len(buf) + len(atom) > max_chars:
            flush()
        buf += atom
    flush()
    return segments


def validate_reference_clip(meta: dict[str, Any]) -> dict[str, Any]:
    """Validate reference audio clip metadata for local GSV-Lite voice cloning."""
    if not isinstance(meta, dict):
        raise ValueError("meta must be an object")

    issues: list[dict[str, str]] = []
    score = 100

    fmt = str(meta.get("format", "")).strip().lower().lstrip(".")
    if fmt not in ("wav", "flac", "mp3", "ogg"):
        issues.append({"severity": "ERROR", "code": "UNSUPPORTED_FORMAT", "detail": f"Format '{fmt}' unsupported; use wav/flac/mp3/ogg."})
        score -= 40
    elif fmt in ("mp3", "ogg"):
        issues.append({"severity": "WARN", "code": "LOSSY_FORMAT", "detail": "Lossless wav/flac recommended for cloning fidelity."})
        score -= 8

    duration = float(meta.get("duration_sec", 0.0))
    if duration < 1.0 or duration > 30.0:
        issues.append({"severity": "ERROR", "code": "DURATION_OUT_OF_RANGE", "detail": f"Duration {duration}s must be between 1s and 30s."})
        score -= 45
    elif duration < 3.0 or duration > 15.0:
        issues.append({"severity": "WARN", "code": "DURATION_SUBOPTIMAL", "detail": f"Duration {duration}s works, but 3s-15s is optimal."})
        score -= 12

    sample_rate = int(meta.get("sample_rate_hz", 0))
    if sample_rate < 16000:
        issues.append({"severity": "ERROR", "code": "LOW_SAMPLE_RATE", "detail": f"Sample rate {sample_rate}Hz < 16000Hz minimum."})
        score -= 30
    elif sample_rate < 24000:
        issues.append({"severity": "WARN", "code": "SAMPLE_RATE_SUBOPTIMAL", "detail": "24000Hz-48000Hz recommended for crisp timbre."})
        score -= 8

    channels = int(meta.get("channels", 1))
    if channels != 1:
        issues.append({"severity": "WARN", "code": "NON_MONO", "detail": f"{channels} channels detected; mono mixdown recommended."})
        score -= 6

    snr_db = meta.get("snr_db")
    if snr_db is not None and float(snr_db) < 15.0:
        issues.append({"severity": "WARN", "code": "LOW_SNR", "detail": f"Estimated SNR {snr_db}dB < 15dB; background noise may degrade clone."})
        score -= 18

    clipping = float(meta.get("clipping_ratio", 0.0))
    if clipping > 0.01:
        issues.append({"severity": "WARN", "code": "CLIPPING_DETECTED", "detail": f"Clipping ratio {clipping:.3f} > 0.010; reduce input gain."})
        score -= 15

    transcript = str(meta.get("reference_text", "")).strip()
    if not transcript:
        issues.append({"severity": "ERROR", "code": "MISSING_TRANSCRIPT", "detail": "reference_text is required to align cloning timbre."})
        score -= 35

    score = max(0, min(100, score))
    has_error = any(i["severity"] == "ERROR" for i in issues)
    has_warn = any(i["severity"] == "WARN" for i in issues)
    verdict = "REJECT" if has_error else ("WARN" if has_warn else "PASS")

    return {
        "verdict": verdict,
        "score": score,
        "clone_ready": not has_error,
        "metadata": {
            "format": fmt,
            "duration_sec": duration,
            "sample_rate_hz": sample_rate,
            "channels": channels,
            "has_transcript": bool(transcript),
        },
        "issues": issues,
    }


def _estimate_duration_sec(text: str, speed: float) -> float:
    han_count = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    latin_words = len(re.findall(r"[A-Za-z0-9]+", text))
    # Baseline: ~4.0 Chinese chars/sec, ~2.5 English words/sec
    base = (han_count / 4.0) + (latin_words / 2.5)
    return round(max(0.2, base / max(0.25, speed)), 2)


def _escape_markup(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_prosody_plan(
    text: str,
    voice_id: str = "zh-CN-XiaoxiaoNeural",
    emotion: str = "neutral",
    speed: float = 1.0,
    pitch_pct: int = 0,
    volume_pct: int = 0,
    max_segment_chars: int = DEFAULT_SEGMENT_MAX_CHARS,
) -> dict[str, Any]:
    """Clean text, segment progressively, and build emotion/prosody markup."""
    emo_key = (emotion or "neutral").strip().lower()
    if emo_key not in EMOTION_PROFILES:
        raise ValueError(f"Unknown emotion '{emo_key}'. Valid: {sorted(EMOTION_PROFILES)}")
    if speed < 0.5 or speed > 2.5:
        raise ValueError("speed must be between 0.5 and 2.5")
    if pitch_pct < -50 or pitch_pct > 50:
        raise ValueError("pitch_pct must be between -50 and 50")
    if volume_pct < -50 or volume_pct > 50:
        raise ValueError("volume_pct must be between -50 and 50")

    cleaned = clean_tts_text(text)
    if not cleaned:
        raise ValueError("Text is empty after cleaning markdown/urls/emojis")
    if len(cleaned) > MAX_SEGMENTED_LENGTH:
        raise ValueError(f"Cleaned text ({len(cleaned)} chars) exceeds MAX_SEGMENTED_LENGTH ({MAX_SEGMENTED_LENGTH})")

    profile = EMOTION_PROFILES[emo_key]
    effective_speed = round(max(0.5, min(2.5, speed + profile["rate_delta"])), 2)
    effective_pitch = max(-50, min(50, int(pitch_pct) + profile["pitch_delta"]))
    effective_volume = max(-50, min(50, int(volume_pct) + profile["volume_delta"]))
    rate_pct = int(round((effective_speed - 1.0) * 100))

    segments = split_segments(cleaned, max_chars=max_segment_chars)
    rate_str = f"{rate_pct:+d}%"
    pitch_str = f"{effective_pitch:+d}%"
    vol_str = f"{effective_volume:+d}%"
    break_tag = f'<break time="{profile["pause_ms"]}ms"/>'

    markup_segments = [
        f'<prosody rate="{rate_str}" pitch="{pitch_str}" volume="{vol_str}">{_escape_markup(seg)}</prosody>'
        for seg in segments
    ]
    ssml = (
        f'<speak version="1.0" voice="{_escape_markup(voice_id)}" style="{emo_key}">'
        + break_tag.join(markup_segments)
        + "</speak>"
    )

    return {
        "voice_id": voice_id,
        "emotion": emo_key,
        "cleaned_text": cleaned,
        "char_count": len(cleaned),
        "segment_count": len(segments),
        "segments": segments,
        "prosody": {
            "speed": effective_speed,
            "rate": rate_str,
            "pitch": pitch_str,
            "volume": vol_str,
            "pause_ms": profile["pause_ms"],
        },
        "estimated_duration_sec": _estimate_duration_sec(cleaned, effective_speed),
        "markup": ssml,
    }


def route_synthesis(
    text: str,
    *,
    preferred_provider: str = "cloud_edge",
    voice_id: str | None = None,
    offline_only: bool = False,
    local_engine_ready: bool = True,
    cloud_available: bool = True,
    emotion: str = "neutral",
    speed: float = 1.0,
    pitch_pct: int = 0,
    volume_pct: int = 0,
) -> dict[str, Any]:
    """Select active synthesis provider with privacy and availability fallback."""
    pref = preferred_provider.strip().lower()
    if pref not in ("cloud_edge", "local_gsv"):
        raise ValueError(f"Unknown preferred_provider '{pref}'. Valid: cloud_edge, local_gsv")

    fallback_used = False
    reason = "preferred_provider_selected"
    if offline_only:
        if not local_engine_ready:
            return {
                "ok": False,
                "error": "offline_only=True blocks cloud synthesis, and local_gsv engine is not ready.",
                "provider": None,
            }
        active_provider = "local_gsv"
        if pref != "local_gsv":
            fallback_used = True
            reason = "offline_only_enforced_local"
    elif pref == "local_gsv":
        if local_engine_ready:
            active_provider = "local_gsv"
        elif cloud_available:
            active_provider = "cloud_edge"
            fallback_used = True
            reason = "local_unavailable_fallback_to_cloud"
        else:
            return {"ok": False, "error": "Neither local_gsv nor cloud_edge is available.", "provider": None}
    else:
        if cloud_available:
            active_provider = "cloud_edge"
        elif local_engine_ready:
            active_provider = "local_gsv"
            fallback_used = True
            reason = "cloud_unavailable_fallback_to_local"
        else:
            return {"ok": False, "error": "Neither cloud_edge nor local_gsv is available.", "provider": None}

    chosen_voice = voice_id
    voice_obj = _get_voice(chosen_voice) if chosen_voice else None
    if voice_obj is None or voice_obj["provider"] != active_provider:
        defaults = list_voices(provider=active_provider)
        voice_obj = defaults[0]
        chosen_voice = voice_obj["id"]

    plan = build_prosody_plan(
        text,
        voice_id=chosen_voice,
        emotion=emotion,
        speed=speed,
        pitch_pct=pitch_pct,
        volume_pct=volume_pct,
    )
    digest = hashlib.sha256(f"{active_provider}:{chosen_voice}:{plan['cleaned_text']}".encode("utf-8")).hexdigest()[:12]
    ext = voice_obj["format"]
    audio_name = f"tts-{digest}.{ext}"

    return {
        "ok": True,
        "provider": active_provider,
        "fallback_used": fallback_used,
        "routing_reason": reason,
        "offline_only": offline_only,
        "voice": copy.deepcopy(voice_obj),
        "suggested_audio_file": audio_name,
        "suggested_audio_url": f"/audio/{audio_name}",
        "plan": plan,
    }


def should_auto_read(
    message: dict[str, Any],
    policy: dict[str, Any],
    currently_playing: bool = False,
) -> dict[str, Any]:
    """Evaluate auto-read and barge-in policy for an incoming assistant message."""
    if not policy.get("enabled", False):
        return {"read": False, "action": "skip", "reason": "auto_read_disabled"}
    if message.get("role") != "assistant":
        return {"read": False, "action": "skip", "reason": "non_assistant_role"}
    if message.get("is_reasoning", False) and not policy.get("read_reasoning", False):
        return {"read": False, "action": "skip", "reason": "reasoning_excluded"}

    cleaned = clean_tts_text(str(message.get("content", "")))
    min_chars = int(policy.get("min_chars", 2))
    max_chars = int(policy.get("max_chars", MAX_SEGMENTED_LENGTH))
    if len(cleaned) < min_chars:
        return {"read": False, "action": "skip", "reason": "below_min_chars"}
    if len(cleaned) > max_chars:
        return {"read": False, "action": "skip", "reason": "exceeds_max_chars"}

    if currently_playing:
        if policy.get("barge_in", True):
            return {"read": True, "action": "interrupt_and_read", "reason": "barge_in_enabled", "char_count": len(cleaned)}
        return {"read": True, "action": "enqueue", "reason": "barge_in_disabled", "char_count": len(cleaned)}
    return {"read": True, "action": "read_now", "reason": "idle", "char_count": len(cleaned)}


def resolve_initial_provider(existing_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Migration guard: keep local_gsv when custom voices exist; default fresh installs to cloud_edge."""
    cfg = existing_config or {}
    explicit = cfg.get("provider")
    if explicit in ("cloud_edge", "local_gsv"):
        return {"provider": explicit, "migrated": False, "reason": "existing_explicit_provider"}
    voices = cfg.get("voices")
    if isinstance(voices, list) and len(voices) > 0:
        return {"provider": "local_gsv", "migrated": True, "reason": "preserved_existing_local_voices"}
    return {"provider": "cloud_edge", "migrated": True, "reason": "fresh_install_default_quick_mode"}


class AudioCacheIndex:
    """LRU metadata index for synthesized audio artifacts (zero disk/network I/O)."""

    def __init__(self, max_files: int = 200, max_bytes: int = 64 * 1024 * 1024) -> None:
        self.max_files = max(1, int(max_files))
        self.max_bytes = max(1024, int(max_bytes))
        self._items: collections.OrderedDict[str, dict[str, Any]] = collections.OrderedDict()
        self._total_bytes = 0

    def _validate_filename(self, name: str) -> str:
        clean = str(name or "").strip()
        if not SAFE_AUDIO_FILE_RE.match(clean):
            raise ValueError(f"Unsafe audio filename '{clean}'. Allowed: [A-Za-z0-9._-]+.(wav|mp3|ogg|flac)")
        return clean

    def put(
        self,
        name: str,
        size_bytes: int,
        provider: str,
        voice_id: str,
        duration_sec: float = 0.0,
    ) -> dict[str, Any]:
        safe_name = self._validate_filename(name)
        sz = max(0, int(size_bytes))
        if safe_name in self._items:
            old = self._items.pop(safe_name)
            self._total_bytes -= old["size_bytes"]

        mime = "audio/mpeg" if safe_name.lower().endswith(".mp3") else "audio/wav"
        entry = {
            "name": safe_name,
            "url": f"/audio/{safe_name}",
            "mime": mime,
            "size_bytes": sz,
            "provider": provider,
            "voice_id": voice_id,
            "duration_sec": round(float(duration_sec), 2),
            "stored_at": int(time.time()),
        }
        self._items[safe_name] = entry
        self._total_bytes += sz
        evicted = self._evict()
        return {"stored": copy.deepcopy(entry), "evicted": evicted, "stats": self.stats()}

    def get(self, name: str) -> dict[str, Any] | None:
        safe_name = self._validate_filename(name)
        if safe_name not in self._items:
            return None
        self._items.move_to_end(safe_name)
        return copy.deepcopy(self._items[safe_name])

    def _evict(self) -> list[str]:
        evicted: list[str] = []
        while self._items and (len(self._items) > self.max_files or self._total_bytes > self.max_bytes):
            k, v = self._items.popitem(last=False)
            self._total_bytes -= v["size_bytes"]
            evicted.append(k)
        return evicted

    def list_items(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(v) for v in reversed(self._items.values())]

    def stats(self) -> dict[str, Any]:
        return {
            "file_count": len(self._items),
            "max_files": self.max_files,
            "total_bytes": self._total_bytes,
            "max_bytes": self.max_bytes,
        }


def get_setup_checklist(mode: str = "dual") -> dict[str, Any]:
    """Return structured setup & verification checklist for Cloud Quick and Local Pro modes."""
    cloud_steps = [
        {"id": "c1", "title": "Select Cloud Quick mode (cloud_edge)", "required": True},
        {"id": "c2", "title": "Pick a natural voice preset (e.g. zh-CN-XiaoxiaoNeural)", "required": True},
        {"id": "c3", "title": "Enable auto-read or barge-in preferences", "required": False},
    ]
    local_steps = [
        {"id": "l1", "title": "Verify local Python 3.10+ environment", "required": True},
        {"id": "l2", "title": "Install GSV-TTS-Lite compatible backend", "required": True},
        {"id": "l3", "title": "Prepare a clean mono WAV reference clip (3s-15s) + transcript", "required": True},
        {"id": "l4", "title": "Run reference-clip QA check before cloning", "required": True},
        {"id": "l5", "title": "Enable offline_only if strict data locality is required", "required": False},
    ]
    if mode == "cloud_edge":
        steps = cloud_steps
    elif mode == "local_gsv":
        steps = local_steps
    else:
        steps = cloud_steps + local_steps
    return {"mode": mode, "step_count": len(steps), "steps": steps}


_DEFAULT_CACHE = AudioCacheIndex()

TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "tts_list_voices",
        "description": "List curated cloud_edge and local_gsv voice presets with optional filtering.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["cloud_edge", "local_gsv"]},
                "language": {"type": "string"},
            },
        },
    },
    {
        "name": "tts_clean_and_segment",
        "description": "Clean markdown/links/code/emojis and split bilingual text into progressive TTS segments.",
        "inputSchema": {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "max_chars": {"type": "integer", "default": DEFAULT_SEGMENT_MAX_CHARS},
            },
        },
    },
    {
        "name": "tts_validate_reference_clip",
        "description": "Audit reference audio clip metadata for local GSV-Lite voice cloning readiness.",
        "inputSchema": {
            "type": "object",
            "required": ["meta"],
            "properties": {"meta": {"type": "object"}},
        },
    },
    {
        "name": "tts_plan_synthesis",
        "description": "Route dual-mode local/cloud TTS request, build prosody markup, and compute suggested cache link.",
        "inputSchema": {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "preferred_provider": {"type": "string", "enum": ["cloud_edge", "local_gsv"], "default": "cloud_edge"},
                "voice_id": {"type": "string"},
                "offline_only": {"type": "boolean", "default": False},
                "local_engine_ready": {"type": "boolean", "default": True},
                "cloud_available": {"type": "boolean", "default": True},
                "emotion": {"type": "string", "default": "neutral"},
                "speed": {"type": "number", "default": 1.0},
                "pitch_pct": {"type": "integer", "default": 0},
                "volume_pct": {"type": "integer", "default": 0},
            },
        },
    },
    {
        "name": "tts_manage_audio_cache",
        "description": "Put, get, or list LRU audio-store metadata entries with safe filename checks.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["put", "get", "list", "stats"]},
                "name": {"type": "string"},
                "size_bytes": {"type": "integer"},
                "provider": {"type": "string"},
                "voice_id": {"type": "string"},
                "duration_sec": {"type": "number"},
            },
        },
    },
    {
        "name": "tts_get_setup_checklist",
        "description": "Return setup checklist and migration guidance for Cloud Quick and Local Pro modes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["dual", "cloud_edge", "local_gsv"], "default": "dual"},
                "existing_config": {"type": "object"},
            },
        },
    },
]


def handle_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    cache: AudioCacheIndex | None = None,
) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments or {}
    store = cache or _DEFAULT_CACHE

    if name == "tts_list_voices":
        voices = list_voices(provider=args.get("provider"), language=args.get("language"))
        return {"count": len(voices), "voices": voices}

    if name == "tts_clean_and_segment":
        cleaned = clean_tts_text(str(args["text"]))
        segs = split_segments(cleaned, max_chars=int(args.get("max_chars", DEFAULT_SEGMENT_MAX_CHARS)))
        return {"cleaned_text": cleaned, "char_count": len(cleaned), "segment_count": len(segs), "segments": segs}

    if name == "tts_validate_reference_clip":
        return validate_reference_clip(dict(args["meta"]))

    if name == "tts_plan_synthesis":
        return route_synthesis(
            str(args["text"]),
            preferred_provider=str(args.get("preferred_provider", "cloud_edge")),
            voice_id=args.get("voice_id"),
            offline_only=bool(args.get("offline_only", False)),
            local_engine_ready=bool(args.get("local_engine_ready", True)),
            cloud_available=bool(args.get("cloud_available", True)),
            emotion=str(args.get("emotion", "neutral")),
            speed=float(args.get("speed", 1.0)),
            pitch_pct=int(args.get("pitch_pct", 0)),
            volume_pct=int(args.get("volume_pct", 0)),
        )

    if name == "tts_manage_audio_cache":
        action = str(args["action"]).strip().lower()
        if action == "put":
            return store.put(
                str(args["name"]),
                int(args.get("size_bytes", 0)),
                str(args.get("provider", "cloud_edge")),
                str(args.get("voice_id", "zh-CN-XiaoxiaoNeural")),
                float(args.get("duration_sec", 0.0)),
            )
        if action == "get":
            item = store.get(str(args["name"]))
            return {"found": item is not None, "item": item}
        if action == "list":
            return {"stats": store.stats(), "items": store.list_items()}
        if action == "stats":
            return store.stats()
        raise ValueError(f"Unsupported cache action: {action}")

    if name == "tts_get_setup_checklist":
        result = get_setup_checklist(str(args.get("mode", "dual")))
        if "existing_config" in args:
            result["migration"] = resolve_initial_provider(args.get("existing_config"))
        return result

    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(description="SuperAI Voice Clone TTS Studio CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Tool name to execute.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of arguments.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps(TOOL_SPEC, ensure_ascii=False, indent=2))
        return 0
    if ns.tool:
        try:
            payload = json.loads(ns.args)
            if not isinstance(payload, dict):
                raise ValueError("--args must decode to a JSON object")
            result = handle_tool(ns.tool, payload)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
