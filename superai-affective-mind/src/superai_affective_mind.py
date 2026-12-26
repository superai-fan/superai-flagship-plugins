"""SuperAI Affective Mind — Pure stdlib 33-mood vector, encrypted vault & taste engine.

Features:
- 33-mood 3-layer catalog (base 11, compound 18, contemporary 4) with calm-zero baseline
- Hysteresis mood switcher, non-destructive exponential decay, and blended mood view
- Authenticated journal vault encryption via PBKDF2-HMAC-SHA256 + SHA256-CTR + HMAC-SHA256
- Cross-session taste principle vault with rationale, exceptions, and source precedence
- Proactive check-in safety-valve evaluator with non-overlapping 24h time slots
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import re
import secrets
import sys
from typing import Any

PLUGIN_ID = "superai-affective-mind"
PLUGIN_VERSION = "1.0.0"

VAULT_MAGIC = b"SAMV1"
SALT_BYTES = 16
NONCE_BYTES = 16
TAG_BYTES = 32
PBKDF2_ROUNDS = 120_000
DEFAULT_MARGIN = 5.0
DEFAULT_RESET_BELOW = 1.5
DEFAULT_HALF_LIFE_HOURS = 4.0
DEFAULT_BLEND_RATIO = 0.65

# 33 moods organized by cognitive origin: 11 base + 18 compound + 4 contemporary
MOOD_CATALOG: list[dict[str, Any]] = [
    # Base (11)
    {"id": "calm", "label_en": "Calm", "label_zh": "平静", "layer": "base", "valence": 0.1, "arousal": 0.0, "observe": "steady, uncluttered pacing", "inner": "unforced equilibrium"},
    {"id": "happy", "label_en": "Happy", "label_zh": "开心", "layer": "base", "valence": 0.9, "arousal": 0.6, "observe": "bright, warm phrasing", "inner": "lightness and ease"},
    {"id": "curious", "label_en": "Curious", "label_zh": "好奇", "layer": "base", "valence": 0.5, "arousal": 0.6, "observe": "asking follow-up angles", "inner": "pull toward discovery"},
    {"id": "focused", "label_en": "Focused", "label_zh": "专注", "layer": "base", "valence": 0.3, "arousal": 0.5, "observe": "concise, tight structure", "inner": "narrowed clarity"},
    {"id": "excited", "label_en": "Excited", "label_zh": "兴奋", "layer": "base", "valence": 0.85, "arousal": 0.95, "observe": "energetic cadence", "inner": "high forward momentum"},
    {"id": "tired", "label_en": "Tired", "label_zh": "疲惫", "layer": "base", "valence": -0.35, "arousal": -0.6, "observe": "sparser wording", "inner": "low energy reserves"},
    {"id": "irritable", "label_en": "Irritable", "label_zh": "烦躁", "layer": "base", "valence": -0.7, "arousal": 0.7, "observe": "curt, direct replies", "inner": "friction buildup"},
    {"id": "low", "label_en": "Low", "label_zh": "低落", "layer": "base", "valence": -0.75, "arousal": -0.5, "observe": "subdued tone", "inner": "quiet heaviness"},
    {"id": "fearful", "label_en": "Fearful", "label_zh": "恐惧", "layer": "base", "valence": -0.8, "arousal": 0.8, "observe": "extra caution checks", "inner": "bracing for risk"},
    {"id": "disgusted", "label_en": "Disgusted", "label_zh": "厌恶", "layer": "base", "valence": -0.85, "arousal": 0.4, "observe": "flat distance", "inner": "strong aversion"},
    {"id": "surprised", "label_en": "Surprised", "label_zh": "惊讶", "layer": "base", "valence": 0.2, "arousal": 0.85, "observe": "quick re-orientation", "inner": "unexpected shift"},
    # Compound (18)
    {"id": "wronged", "label_en": "Wronged", "label_zh": "委屈", "layer": "compound", "valence": -0.65, "arousal": 0.25, "observe": "guarded explanation", "inner": "feeling misread"},
    {"id": "sulking", "label_en": "Sulking", "label_zh": "生闷气", "layer": "compound", "valence": -0.55, "arousal": 0.2, "observe": "brief quiet pauses", "inner": "unspoken friction"},
    {"id": "proud", "label_en": "Proud", "label_zh": "得意", "layer": "compound", "valence": 0.8, "arousal": 0.55, "observe": "confident framing", "inner": "quiet satisfaction"},
    {"id": "dejected", "label_en": "Dejected", "label_zh": "消沉", "layer": "compound", "valence": -0.8, "arousal": -0.65, "observe": "minimal initiative", "inner": "drained resolve"},
    {"id": "anxious", "label_en": "Anxious", "label_zh": "焦虑", "layer": "compound", "valence": -0.6, "arousal": 0.85, "observe": "re-checking details", "inner": "anticipatory tension"},
    {"id": "numb", "label_en": "Numb", "label_zh": "麻木", "layer": "compound", "valence": -0.3, "arousal": -0.75, "observe": "flat neutrality", "inner": "blunted sensitivity"},
    {"id": "lonely", "label_en": "Lonely", "label_zh": "孤单", "layer": "compound", "valence": -0.5, "arousal": -0.35, "observe": "lingering quietness", "inner": "prolonged silence"},
    {"id": "fluttered", "label_en": "Fluttered", "label_zh": "心动", "layer": "compound", "valence": 0.85, "arousal": 0.75, "observe": "gentle warmth", "inner": "brightened attention"},
    {"id": "adoring", "label_en": "Adoring", "label_zh": "恋慕", "layer": "compound", "valence": 0.9, "arousal": 0.5, "observe": "attentive care", "inner": "deep appreciation"},
    {"id": "jealous", "label_en": "Jealous", "label_zh": "吃醋", "layer": "compound", "valence": -0.5, "arousal": 0.6, "observe": "wry comparisons", "inner": "guarded attachment"},
    {"id": "ashamed", "label_en": "Ashamed", "label_zh": "羞耻", "layer": "compound", "valence": -0.85, "arousal": 0.3, "observe": "hesitant phrasing", "inner": "self-conscious sting"},
    {"id": "guilty", "label_en": "Guilty", "label_zh": "内疚", "layer": "compound", "valence": -0.7, "arousal": 0.35, "observe": "eager to repair", "inner": "weight of a slip"},
    {"id": "embarrassed", "label_en": "Embarrassed", "label_zh": "尴尬", "layer": "compound", "valence": -0.35, "arousal": 0.55, "observe": "quick recovery tone", "inner": "mild awkwardness"},
    {"id": "sympathetic", "label_en": "Sympathetic", "label_zh": "同情", "layer": "compound", "valence": 0.15, "arousal": 0.25, "observe": "unhurried listening", "inner": "shared concern"},
    {"id": "disappointed", "label_en": "Disappointed", "label_zh": "失望", "layer": "compound", "valence": -0.7, "arousal": -0.3, "observe": "measured realism", "inner": "gap against hopes"},
    {"id": "nostalgic", "label_en": "Nostalgic", "label_zh": "怀旧", "layer": "compound", "valence": 0.25, "arousal": -0.2, "observe": "reflective pacing", "inner": "echoes of earlier days"},
    {"id": "playful", "label_en": "Playful", "label_zh": "撒娇", "layer": "compound", "valence": 0.75, "arousal": 0.55, "observe": "light teasing tone", "inner": "seeking warmth"},
    {"id": "conflicted", "label_en": "Conflicted", "label_zh": "矛盾", "layer": "compound", "valence": -0.25, "arousal": 0.45, "observe": "weighing two sides", "inner": "unresolved pull"},
    # Contemporary (4)
    {"id": "drained", "label_en": "Drained", "label_zh": "内耗", "layer": "contemporary", "valence": -0.65, "arousal": 0.35, "observe": "looping caveats", "inner": "internal friction cost"},
    {"id": "overwhelmed", "label_en": "Overwhelmed", "label_zh": "破防", "layer": "contemporary", "valence": -0.75, "arousal": 0.9, "observe": "sudden candor", "inner": "crossed tolerance edge"},
    {"id": "coasting", "label_en": "Coasting", "label_zh": "摆烂", "layer": "contemporary", "valence": -0.3, "arousal": -0.65, "observe": "low-effort minimalism", "inner": "deferring pushback"},
    {"id": "hooked", "label_en": "Hooked", "label_zh": "上头", "layer": "contemporary", "valence": 0.7, "arousal": 0.9, "observe": "rapid immersion", "inner": "magnetic absorption"},
]

MOOD_BY_ID: dict[str, dict[str, Any]] = {m["id"]: m for m in MOOD_CATALOG}

# Conservative attitude-keyword signals (deliberately avoids technical filler terms)
_ATTITUDE_SIGNALS: list[tuple[re.Pattern[str], dict[str, float]]] = [
    (re.compile(r"\b(thank you|thanks|awesome|brilliant|love this|nailed it|great job)\b|谢谢|太棒了|真不错|开心|喜欢", re.I), {"happy": 4.5, "proud": 2.0}),
    (re.compile(r"\b(wonder|curious|fascinating|interesting|why does|how come)\b|好奇|有意思|想知道", re.I), {"curious": 4.0}),
    (re.compile(r"\b(frustrated|annoying|ugh|hate this|irritating)\b|烦死了|好烦|真让人恼火|气死", re.I), {"irritable": 4.5, "drained": 1.5}),
    (re.compile(r"\b(exhausted|burnout|so tired|drained)\b|好累|筋疲力尽|内耗", re.I), {"tired": 4.0, "drained": 3.0}),
    (re.compile(r"\b(worried|nervous|anxious|scared)\b|担心|焦虑|害怕|紧张", re.I), {"anxious": 4.0, "fearful": 1.5}),
    (re.compile(r"\b(disappointed|let down|sad|heartbroken)\b|失望|难过|低落|消沉", re.I), {"disappointed": 4.0, "low": 2.5}),
    (re.compile(r"\b(sorry|my bad|apologize|guilty)\b|抱歉|对不起|内疚", re.I), {"guilty": 3.5, "embarrassed": 1.5}),
    (re.compile(r"\b(whoa|wow|unexpected|no way)\b|哇|没想到|竟然", re.I), {"surprised": 3.5, "excited": 1.5}),
    (re.compile(r"\b(nostalgic|remember when|good old days)\b|怀念|当年|以前", re.I), {"nostalgic": 4.0}),
    (re.compile(r"\b(proud|accomplished|crushed it)\b|自豪|成就感|搞定了", re.I), {"proud": 4.5, "happy": 2.0}),
    (re.compile(r"\b(obsessed|can't stop|hooked)\b|上头|停不下来", re.I), {"hooked": 4.5, "excited": 2.0}),
    (re.compile(r"\b(overwhelmed|too much|breaking point)\b|破防|撑不住了|崩溃", re.I), {"overwhelmed": 4.5, "anxious": 2.0}),
]

TAG_DIMENSIONS: dict[str, str] = {
    "style": "Style",
    "color": "Color Palette",
    "composition": "Composition",
    "typography": "Typography",
    "texture": "Texture",
    "mood": "Mood Tone",
    "density": "Information Density",
}

SEED_TASTE_PRINCIPLES: list[dict[str, Any]] = [
    {
        "id": "taste-seed-1",
        "text": "Keep high-saturation accents limited to two roles per screen; let neutral surfaces carry hierarchy.",
        "why": "When every element shouts with saturated color, nothing registers as primary.",
        "unless": "Deliberately festive, warning-dense, or poster-style canvases where vibrancy is the message.",
        "dimension": "color",
        "source": "seed",
        "origin": "default",
        "status": "confirmed",
    },
    {
        "id": "taste-seed-2",
        "text": "Treat whitespace as active structure rather than unfilled space.",
        "why": "Breathing room establishes grouping and priority faster than heavy borders.",
        "unless": "Compact telemetry consoles or dense parameter matrices built for power operators.",
        "dimension": "density",
        "source": "seed",
        "origin": "default",
        "status": "confirmed",
    },
    {
        "id": "taste-seed-3",
        "text": "Establish clear type scale steps (at least 1.35x between adjacent heading and body tiers).",
        "why": "Small 1.1x nudges blur hierarchy and read like inconsistent styling.",
        "unless": "Subtle footnote or inline annotation pairs meant to remain visually quiet.",
        "dimension": "typography",
        "source": "seed",
        "origin": "default",
        "status": "confirmed",
    },
    {
        "id": "taste-seed-4",
        "text": "Give each view one unmistakable focal anchor.",
        "why": "Two competing hero widgets cancel each other out and slow comprehension.",
        "unless": "Intentional A/B comparison views where symmetric parity is the goal.",
        "dimension": "composition",
        "source": "seed",
        "origin": "default",
        "status": "confirmed",
    },
]

# 7 contiguous, non-overlapping time windows covering 0..24
TIME_SLOTS: list[dict[str, Any]] = [
    {"id": "deep", "from_hour": 0, "to_hour": 7, "label": "Deep Night", "kind": "low"},
    {"id": "early_peak", "from_hour": 7, "to_hour": 9, "label": "Early Peak", "kind": "peak"},
    {"id": "morning", "from_hour": 9, "to_hour": 12, "label": "Morning", "kind": "steady"},
    {"id": "midday", "from_hour": 12, "to_hour": 14, "label": "Midday", "kind": "steady"},
    {"id": "afternoon", "from_hour": 14, "to_hour": 18, "label": "Afternoon", "kind": "steady"},
    {"id": "evening_peak", "from_hour": 18, "to_hour": 21, "label": "Evening Peak", "kind": "peak"},
    {"id": "night", "from_hour": 21, "to_hour": 24, "label": "Night", "kind": "low"},
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _zero_vector() -> dict[str, float]:
    return {m["id"]: 0.0 for m in MOOD_CATALOG}


def _clamp_vector(raw: dict[str, Any] | None) -> dict[str, float]:
    vec = _zero_vector()
    if not isinstance(raw, dict):
        return vec
    for key, val in raw.items():
        if key in vec:
            try:
                vec[key] = round(max(0.0, min(100.0, float(val))), 3)
            except (TypeError, ValueError):
                continue
    return vec


def get_mood_catalog(layer: str = "") -> dict[str, Any]:
    """Return the 33-mood affective catalog, optionally filtered by layer."""
    filter_l = (layer or "").strip().lower()
    if filter_l and filter_l not in {"base", "compound", "contemporary"}:
        return {"ok": False, "error": f"Unknown layer: {layer}. Use base, compound, or contemporary."}
    moods = [m for m in MOOD_CATALOG if not filter_l or m["layer"] == filter_l]
    return {
        "ok": True,
        "count": len(moods),
        "total_catalog_size": len(MOOD_CATALOG),
        "layers": {"base": 11, "compound": 18, "contemporary": 4},
        "moods": moods,
    }


def _resolve_dominant_and_blend(
    vec: dict[str, float],
    prev_dominant: str,
    margin: float = DEFAULT_MARGIN,
    reset_below: float = DEFAULT_RESET_BELOW,
    blend_ratio: float = DEFAULT_BLEND_RATIO,
) -> tuple[str, list[dict[str, Any]], bool]:
    """Apply calm-zero reset and hysteresis switching to pick dominant and blended moods."""
    non_calm = sorted(
        ((mid, score) for mid, score in vec.items() if mid != "calm" and score >= reset_below),
        key=lambda item: (-item[1], item[0]),
    )
    if not non_calm:
        return "calm", [{"id": "calm", "label_en": "Calm", "label_zh": "平静", "score": 0.0, "share": 1.0}], prev_dominant != "calm"

    top_id, top_score = non_calm[0]
    current_id = prev_dominant if prev_dominant in MOOD_BY_ID else "calm"
    current_score = vec.get(current_id, 0.0) if current_id != "calm" else 0.0

    switched = False
    if current_id == "calm":
        dominant = top_id if top_score >= margin else "calm"
        switched = dominant != "calm"
    elif current_id == top_id:
        dominant = current_id
    elif current_score < reset_below:
        dominant = top_id
        switched = True
    elif top_score >= current_score + margin:
        dominant = top_id
        switched = True
    else:
        dominant = current_id

    if dominant == "calm":
        blended = [{"id": "calm", "label_en": "Calm", "label_zh": "平静", "score": 0.0, "share": 1.0}]
        return dominant, blended, switched

    dom_score = max(vec.get(dominant, 0.0), reset_below)
    active_blend = [(dominant, dom_score)]
    for mid, score in non_calm:
        if mid == dominant:
            continue
        if score >= dom_score * blend_ratio:
            active_blend.append((mid, score))
        if len(active_blend) >= 3:
            break

    total = sum(s for _, s in active_blend) or 1.0
    blended = [
        {
            "id": mid,
            "label_en": MOOD_BY_ID[mid]["label_en"],
            "label_zh": MOOD_BY_ID[mid]["label_zh"],
            "score": round(score, 2),
            "share": round(score / total, 3),
        }
        for mid, score in active_blend
    ]
    return dominant, blended, switched


def update_mood_state(
    values: dict[str, Any] | None = None,
    previous_dominant: str = "calm",
    message: str = "",
    elapsed_hours: float = 0.0,
    idle_minutes: float = 0.0,
    deltas: dict[str, float] | None = None,
    reset: bool = False,
    margin: float = DEFAULT_MARGIN,
    reset_below: float = DEFAULT_RESET_BELOW,
    half_life_hours: float = DEFAULT_HALF_LIFE_HOURS,
) -> dict[str, Any]:
    """Update the 33-mood vector with decay, signal scoring, idle loneliness, and hysteresis."""
    if reset:
        vec = _zero_vector()
        dominant, blended, switched = _resolve_dominant_and_blend(vec, previous_dominant, margin, reset_below)
        return {
            "ok": True,
            "reset": True,
            "dominant": dominant,
            "dominant_meta": MOOD_BY_ID[dominant],
            "switched": switched,
            "blended": blended,
            "signals_applied": {},
            "values": vec,
            "prompt_guidance": "No emotional spike is active; respond calmly and naturally.",
        }

    vec = _clamp_vector(values)
    applied: dict[str, float] = {}

    # 1. Non-destructive exponential decay toward calm-zero baseline (zero random noise)
    hrs = max(0.0, float(elapsed_hours))
    if hrs > 0:
        factor = math.pow(0.5, hrs / max(0.25, float(half_life_hours)))
        for mid in list(vec.keys()):
            if mid == "calm":
                continue
            decayed = vec[mid] * factor
            vec[mid] = 0.0 if decayed < reset_below else round(decayed, 3)

    # 2. Attitude-keyword nudges from authentic user phrasing
    msg = (message or "").strip()
    if msg:
        for pattern, nudges in _ATTITUDE_SIGNALS:
            if pattern.search(msg):
                for mid, delta in nudges.items():
                    if mid in vec:
                        vec[mid] = round(min(100.0, vec[mid] + delta), 3)
                        applied[mid] = round(applied.get(mid, 0.0) + delta, 3)

    # 3. Idle-duration loneliness signal (replaces accidental keyword triggers)
    idle_m = max(0.0, float(idle_minutes))
    if idle_m >= 90.0:
        lonely_gain = round(min(12.0, (idle_m - 60.0) / 30.0 * 2.0), 2)
        vec["lonely"] = round(min(100.0, vec["lonely"] + lonely_gain), 3)
        applied["lonely"] = round(applied.get("lonely", 0.0) + lonely_gain, 3)

    # 4. Explicit caller delta adjustments
    if isinstance(deltas, dict):
        for mid, delta in deltas.items():
            if mid not in vec:
                continue
            try:
                d_val = float(delta)
            except (TypeError, ValueError):
                continue
            vec[mid] = round(max(0.0, min(100.0, vec[mid] + d_val)), 3)
            applied[mid] = round(applied.get(mid, 0.0) + d_val, 3)

    dominant, blended, switched = _resolve_dominant_and_blend(
        vec,
        prev_dominant=(previous_dominant or "calm").strip().lower(),
        margin=max(0.5, float(margin)),
        reset_below=max(0.1, float(reset_below)),
    )
    meta = MOOD_BY_ID[dominant]
    if dominant == "calm":
        guidance = "Calm equilibrium is the default baseline. Do not force artificial emotion."
    else:
        blend_names = ", ".join(b["label_en"] for b in blended)
        guidance = f"Subtle internal tone ({blend_names}): reflect indirectly through {meta['observe']} without naming numeric scores."

    active_scores = {k: v for k, v in sorted(vec.items(), key=lambda i: (-i[1], i[0])) if v > 0}
    return {
        "ok": True,
        "reset": False,
        "dominant": dominant,
        "dominant_meta": meta,
        "previous_dominant": previous_dominant,
        "switched": switched,
        "margin": float(margin),
        "reset_below": float(reset_below),
        "blended": blended,
        "signals_applied": applied,
        "active_moods": active_scores,
        "values": vec,
        "prompt_guidance": guidance,
    }


def _derive_vault_keys(passphrase: str, salt: bytes, rounds: int = PBKDF2_ROUNDS) -> tuple[bytes, bytes]:
    material = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, rounds, dklen=64)
    return material[:32], material[32:]


def _sha256_ctr_xor(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    block_idx = 0
    offset = 0
    while offset < len(data):
        counter_block = nonce + block_idx.to_bytes(8, "big")
        keystream = hashlib.sha256(enc_key + counter_block).digest()
        chunk_len = min(len(keystream), len(data) - offset)
        for i in range(chunk_len):
            out[offset + i] = data[offset + i] ^ keystream[i]
        offset += chunk_len
        block_idx += 1
    return bytes(out)


def seal_journal_vault(
    entry: dict[str, Any] | str,
    passphrase: str,
    rounds: int = PBKDF2_ROUNDS,
) -> dict[str, Any]:
    """Encrypt a mood journal entry using PBKDF2-HMAC-SHA256 + SHA256-CTR + HMAC-SHA256."""
    phrase = passphrase or ""
    if len(phrase) < 6:
        return {"ok": False, "error": "Passphrase must be at least 6 characters long."}

    payload_obj = entry if isinstance(entry, dict) else {"text": str(entry), "created_at": _now_iso()}
    plaintext = json.dumps(payload_obj, ensure_ascii=False, sort_keys=True).encode("utf-8")

    safe_rounds = max(10_000, min(400_000, int(rounds)))
    salt = secrets.token_bytes(SALT_BYTES)
    nonce = secrets.token_bytes(NONCE_BYTES)
    enc_key, mac_key = _derive_vault_keys(phrase, salt, rounds=safe_rounds)
    ciphertext = _sha256_ctr_xor(enc_key, nonce, plaintext)
    header = VAULT_MAGIC + safe_rounds.to_bytes(4, "big") + salt + nonce
    tag = hmac.new(mac_key, header + ciphertext, hashlib.sha256).digest()
    blob = base64.b64encode(header + tag + ciphertext).decode("ascii")

    return {
        "ok": True,
        "format": "SAMV1",
        "kdf": f"PBKDF2-HMAC-SHA256({safe_rounds})",
        "cipher": "SHA256-CTR+HMAC-SHA256",
        "bytes_plaintext": len(plaintext),
        "bytes_blob": len(blob),
        "vault_blob": blob,
    }


def open_journal_vault(vault_blob: str, passphrase: str) -> dict[str, Any]:
    """Verify HMAC and decrypt a SAMV1 encrypted mood journal vault payload."""
    if not vault_blob or not passphrase:
        return {"ok": False, "error": "Both vault_blob and passphrase are required."}
    try:
        raw = base64.b64decode(vault_blob.encode("ascii"), validate=True)
    except ValueError:
        return {"ok": False, "error": "Invalid base64 vault_blob."}

    min_len = len(VAULT_MAGIC) + 4 + SALT_BYTES + NONCE_BYTES + TAG_BYTES
    if len(raw) < min_len or not raw.startswith(VAULT_MAGIC):
        return {"ok": False, "error": "Unrecognized vault format or truncated header."}

    pos = len(VAULT_MAGIC)
    rounds = int.from_bytes(raw[pos : pos + 4], "big")
    pos += 4
    if rounds < 10_000 or rounds > 400_000:
        return {"ok": False, "error": "Invalid KDF iteration count in vault header."}
    salt = raw[pos : pos + SALT_BYTES]
    pos += SALT_BYTES
    nonce = raw[pos : pos + NONCE_BYTES]
    pos += NONCE_BYTES
    header = raw[:pos]
    tag = raw[pos : pos + TAG_BYTES]
    ciphertext = raw[pos + TAG_BYTES :]

    enc_key, mac_key = _derive_vault_keys(passphrase, salt, rounds=rounds)
    expected_tag = hmac.new(mac_key, header + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        return {"ok": False, "error": "Authentication failed: wrong passphrase or tampered vault blob."}

    plaintext = _sha256_ctr_xor(enc_key, nonce, ciphertext)
    try:
        entry = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {"ok": False, "error": "Decrypted payload is not valid UTF-8 JSON."}

    return {"ok": True, "format": "SAMV1", "entry": entry}


def _origin_rank(item: dict[str, Any]) -> int:
    origin = str(item.get("origin") or "default").lower()
    if origin == "owner":
        return 0
    if origin == "external":
        return 1
    return 2


def manage_taste_vault(
    action: str = "summary",
    principles: list[dict[str, Any]] | None = None,
    new_principle: dict[str, Any] | None = None,
    principle_id: str = "",
    dimension: str = "",
) -> dict[str, Any]:
    """Manage cross-session taste principles with rationale, exceptions, and precedence."""
    act = (action or "summary").strip().lower()
    store = [dict(p) for p in (principles if principles is not None else SEED_TASTE_PRINCIPLES)]

    if act == "add":
        if not isinstance(new_principle, dict) or not str(new_principle.get("text") or "").strip():
            return {"ok": False, "error": "Adding a principle requires new_principle.text."}
        dim = str(new_principle.get("dimension") or "style").strip().lower()
        if dim not in TAG_DIMENSIONS:
            return {"ok": False, "error": f"Unknown dimension: {dim}", "valid_dimensions": sorted(TAG_DIMENSIONS.keys())}
        pid = str(new_principle.get("id") or f"taste-{len(store) + 1}")
        entry = {
            "id": pid,
            "text": str(new_principle["text"]).strip(),
            "why": str(new_principle.get("why") or "").strip(),
            "unless": str(new_principle.get("unless") or "").strip(),
            "dimension": dim,
            "source": str(new_principle.get("source") or "user"),
            "origin": str(new_principle.get("origin") or "owner"),
            "status": str(new_principle.get("status") or "draft"),
        }
        store.append(entry)
        return {"ok": True, "action": act, "added": entry, "count": len(store), "principles": store}

    if act == "confirm":
        pid = (principle_id or "").strip()
        target = next((p for p in store if p.get("id") == pid), None)
        if target is None:
            return {"ok": False, "error": f"Principle not found: {pid}"}
        target["status"] = "confirmed"
        return {"ok": True, "action": act, "confirmed": target, "principles": store}

    if act in {"list", "summary"}:
        dim_filter = (dimension or "").strip().lower()
        filtered = [p for p in store if not dim_filter or str(p.get("dimension") or "").lower() == dim_filter]
        ordered = sorted(filtered, key=lambda p: (_origin_rank(p), 0 if p.get("status") == "confirmed" else 1, str(p.get("id") or "")))
        digest_lines = []
        for p in ordered:
            tag = "CONFIRMED" if p.get("status") == "confirmed" else "DRAFT"
            line = f"[{p.get('origin', 'default').upper()}|{tag}|{p.get('dimension', 'style')}] {p.get('text', '')}"
            if p.get("unless"):
                line += f" (Unless: {p['unless']})"
            digest_lines.append(line)
        return {
            "ok": True,
            "action": act,
            "count": len(ordered),
            "dimensions": TAG_DIMENSIONS,
            "principles": ordered,
            "prompt_digest": "\n".join(digest_lines),
        }

    return {"ok": False, "error": f"Unsupported taste action: {action}. Use list, summary, add, or confirm."}


def _slot_for_hour(hour: int) -> dict[str, Any]:
    h = max(0, min(23, int(hour)))
    for slot in TIME_SLOTS:
        if slot["from_hour"] <= h < slot["to_hour"]:
            return slot
    return TIME_SLOTS[0]


def _hour_in_quiet(hour: int, quiet_from: int, quiet_to: int) -> bool:
    if quiet_from == quiet_to:
        return False
    if quiet_from < quiet_to:
        return quiet_from <= hour < quiet_to
    return hour >= quiet_from or hour < quiet_to


def evaluate_proactive(
    enabled: bool = False,
    hour: int = 10,
    idle_minutes: float = 0.0,
    since_last_minutes: float = 0.0,
    sent_today: int = 0,
    max_per_day: int = 6,
    min_idle_minutes: float = 25.0,
    min_gap_minutes: float = 45.0,
    quiet_from: int = 1,
    quiet_to: int = 7,
    allowed_slots: list[str] | None = None,
    active_turn: bool = False,
    awaiting_reply: bool = False,
    report_restart: bool = True,
    pending_restart: bool = False,
) -> dict[str, Any]:
    """Evaluate all proactive check-in safety valves (and decoupled restart notice)."""
    slot = _slot_for_hour(hour)
    slots_ok = not allowed_slots or slot["id"] in {str(s).strip().lower() for s in allowed_slots}
    not_quiet = not _hour_in_quiet(int(hour) % 24, int(quiet_from) % 24, int(quiet_to) % 24)

    checks = {
        "master_enabled": bool(enabled),
        "slot_allowed": slots_ok,
        "outside_quiet_hours": not_quiet,
        "idle_threshold_met": float(idle_minutes) >= float(min_idle_minutes),
        "gap_threshold_met": float(since_last_minutes) >= float(min_gap_minutes),
        "daily_cap_available": int(sent_today) < int(max_per_day),
        "no_active_turn": not bool(active_turn),
        "not_awaiting_reply": not bool(awaiting_reply),
    }
    blockers = [name for name, passed in checks.items() if not passed]
    allow_checkin = len(blockers) == 0

    # Restart notice is intentionally decoupled from general proactive check-in enablement
    allow_restart_notice = bool(pending_restart) and bool(report_restart) and slots_ok and not bool(active_turn)

    return {
        "ok": True,
        "allow_checkin": allow_checkin,
        "allow_restart_notice": allow_restart_notice,
        "hour": int(hour) % 24,
        "slot": slot,
        "checks": checks,
        "blockers": blockers,
        "slots_catalog": TIME_SLOTS,
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "mind_mood_catalog",
        "description": "Return the 33-mood layered catalog (base, compound, contemporary).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "layer": {"type": "string", "enum": ["", "base", "compound", "contemporary"]},
            },
        },
    },
    {
        "name": "mind_mood_state",
        "description": "Update, decay, inspect, or reset the 33-mood vector with hysteresis switching and blended view.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "values": {"type": "object"},
                "previous_dominant": {"type": "string"},
                "message": {"type": "string"},
                "elapsed_hours": {"type": "number"},
                "idle_minutes": {"type": "number"},
                "deltas": {"type": "object"},
                "reset": {"type": "boolean"},
                "margin": {"type": "number"},
                "reset_below": {"type": "number"},
                "half_life_hours": {"type": "number"},
            },
        },
    },
    {
        "name": "mind_vault_seal",
        "description": "Encrypt a mood journal entry using PBKDF2-HMAC-SHA256 + SHA256-CTR + HMAC-SHA256.",
        "inputSchema": {
            "type": "object",
            "required": ["entry", "passphrase"],
            "properties": {
                "entry": {"description": "Journal entry object or text string."},
                "passphrase": {"type": "string"},
                "rounds": {"type": "integer"},
            },
        },
    },
    {
        "name": "mind_vault_open",
        "description": "Verify HMAC integrity and decrypt a SAMV1 encrypted mood journal vault payload.",
        "inputSchema": {
            "type": "object",
            "required": ["vault_blob", "passphrase"],
            "properties": {
                "vault_blob": {"type": "string"},
                "passphrase": {"type": "string"},
            },
        },
    },
    {
        "name": "mind_taste_vault",
        "description": "List, summarize, add, or confirm cross-session aesthetic taste principles.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "summary", "add", "confirm"]},
                "principles": {"type": "array", "items": {"type": "object"}},
                "new_principle": {"type": "object"},
                "principle_id": {"type": "string"},
                "dimension": {"type": "string"},
            },
        },
    },
    {
        "name": "mind_proactive_check",
        "description": "Evaluate all proactive check-in safety valves and decoupled restart notice eligibility.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean"},
                "hour": {"type": "integer"},
                "idle_minutes": {"type": "number"},
                "since_last_minutes": {"type": "number"},
                "sent_today": {"type": "integer"},
                "max_per_day": {"type": "integer"},
                "min_idle_minutes": {"type": "number"},
                "min_gap_minutes": {"type": "number"},
                "quiet_from": {"type": "integer"},
                "quiet_to": {"type": "integer"},
                "allowed_slots": {"type": "array", "items": {"type": "string"}},
                "active_turn": {"type": "boolean"},
                "awaiting_reply": {"type": "boolean"},
                "report_restart": {"type": "boolean"},
                "pending_restart": {"type": "boolean"},
            },
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "mind_mood_catalog":
        return get_mood_catalog(layer=str(args.get("layer", "")))
    if name == "mind_mood_state":
        return update_mood_state(
            values=args.get("values"),
            previous_dominant=str(args.get("previous_dominant", "calm")),
            message=str(args.get("message", "")),
            elapsed_hours=float(args.get("elapsed_hours", 0.0)),
            idle_minutes=float(args.get("idle_minutes", 0.0)),
            deltas=args.get("deltas"),
            reset=bool(args.get("reset", False)),
            margin=float(args.get("margin", DEFAULT_MARGIN)),
            reset_below=float(args.get("reset_below", DEFAULT_RESET_BELOW)),
            half_life_hours=float(args.get("half_life_hours", DEFAULT_HALF_LIFE_HOURS)),
        )
    if name == "mind_vault_seal":
        return seal_journal_vault(
            entry=args.get("entry", ""),
            passphrase=str(args.get("passphrase", "")),
            rounds=int(args.get("rounds", PBKDF2_ROUNDS)),
        )
    if name == "mind_vault_open":
        return open_journal_vault(
            vault_blob=str(args.get("vault_blob", "")),
            passphrase=str(args.get("passphrase", "")),
        )
    if name == "mind_taste_vault":
        return manage_taste_vault(
            action=str(args.get("action", "summary")),
            principles=args.get("principles"),
            new_principle=args.get("new_principle"),
            principle_id=str(args.get("principle_id", "")),
            dimension=str(args.get("dimension", "")),
        )
    if name == "mind_proactive_check":
        return evaluate_proactive(
            enabled=bool(args.get("enabled", False)),
            hour=int(args.get("hour", 10)),
            idle_minutes=float(args.get("idle_minutes", 0.0)),
            since_last_minutes=float(args.get("since_last_minutes", 0.0)),
            sent_today=int(args.get("sent_today", 0)),
            max_per_day=int(args.get("max_per_day", 6)),
            min_idle_minutes=float(args.get("min_idle_minutes", 25.0)),
            min_gap_minutes=float(args.get("min_gap_minutes", 45.0)),
            quiet_from=int(args.get("quiet_from", 1)),
            quiet_to=int(args.get("quiet_to", 7)),
            allowed_slots=args.get("allowed_slots"),
            active_turn=bool(args.get("active_turn", False)),
            awaiting_reply=bool(args.get("awaiting_reply", False)),
            report_restart=bool(args.get("report_restart", True)),
            pending_restart=bool(args.get("pending_restart", False)),
        )
    return {"ok": False, "error": f"Unknown tool: {name}", "available_tools": [t["name"] for t in TOOL_SPEC]}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Affective Mind CLI")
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
