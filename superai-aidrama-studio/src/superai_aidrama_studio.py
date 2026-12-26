"""SuperAI Short-Drama Studio — pure stdlib 8-stage production pipeline engine.

Models structured short-drama production across eight deterministic stages:
concept -> bible -> assets -> episodes -> storyboards -> prompts -> ledger -> qa.
Includes asset identity locks with LOOK wardrobe variants, script splitting and
largest-remainder beat balancing, multi-dialect prompt compilation with staleness
hashing, deterministic QA rule checks (DR-001..DR-011), production ledger math,
and Markdown handoff export. Zero third-party dependencies and zero network calls.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

PLUGIN_ID = "superai-aidrama-studio"
PLUGIN_VERSION = "1.0.0"

STAGES: tuple[str, ...] = (
    "concept",
    "bible",
    "assets",
    "episodes",
    "storyboards",
    "prompts",
    "ledger",
    "qa",
)

PROMPT_DIALECTS: tuple[str, ...] = (
    "generic_zh",
    "generic_en",
    "cinematic_v2",
    "timeline_h3",
    "motion_kling",
    "scene_wan",
)

CAMERA_SIZES: dict[str, tuple[str, str]] = {
    "extreme-close": ("大特写", "extreme close-up"),
    "close": ("近景", "close-up"),
    "medium": ("中景", "medium shot"),
    "wide": ("全景", "wide shot"),
    "establishing": ("远景/建立镜头", "establishing shot"),
}

VIDEO_MODES: tuple[str, ...] = ("reference", "first_last_frame", "extend", "text_only")

STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "costume": {
        "medium": "Period-drama cinema realism with worn fabric and brushed metal textures",
        "palette": "Warm gilded banquet highlights contrasted with cool slate shadows",
        "lighting": "Side candlelight indoors; crisp cool overhead light in stone halls",
        "lens": "Vertical medium close-ups, over-the-shoulder tension, low-angle authority",
        "texture": "Natural skin grain, woven cloth, subtle film grain",
        "avoid": ["watermark", "logo", "subtitles", "modern props", "plastic skin"],
    },
    "xianxia": {
        "medium": "Mythic fantasy cinema realism with volumetric clouds and jade materials",
        "palette": "Celadon mountain base with pale gold energy accents",
        "lighting": "Backlit mist and soft atmospheric rim light",
        "lens": "Wide establishing pans followed by fluid character tracking",
        "texture": "Silk drape, translucent stone, layered atmospheric depth",
        "avoid": ["watermark", "logo", "subtitles", "overexposed bloom", "modern props"],
    },
    "urban": {
        "medium": "Contemporary urban cinema realism with natural city surfaces",
        "palette": "Neutral slate blue base with warm practical interior accents",
        "lighting": "Window daylight indoors; mixed sodium and neon evening bounce",
        "lens": "Medium close-up dialogue framing with subtle handheld energy",
        "texture": "Authentic skin pores, cotton, glass reflections, light grain",
        "avoid": ["watermark", "logo", "subtitles", "heavy filters", "ad gloss"],
    },
    "suspense": {
        "medium": "Low-key thriller realism with crisp shadow separation",
        "palette": "Muted teal-grey with restrained amber danger highlights",
        "lighting": "Single hard key source, wet floor reflections, long shadows",
        "lens": "Locked frames with slow deliberate push-ins",
        "texture": "Damp concrete, desaturated skin tones, fine grain",
        "avoid": ["watermark", "logo", "subtitles", "high saturation", "slapstick"],
    },
    "scifi": {
        "medium": "Near-future industrial sci-fi realism with clean functional hardware",
        "palette": "Cool white and deep steel grey with cyan and amber indicators",
        "lighting": "Diffused panel lighting with sharp rim contours",
        "lens": "Wide architectural establishes and compressed telephoto reactions",
        "texture": "Brushed alloy, matte polymer, subtle glass reflections",
        "avoid": ["watermark", "logo", "subtitles", "cluttered neon", "lens flare spam"],
    },
    "realism": {
        "medium": "Documentary-leaning realism using practical available light",
        "palette": "Restrained natural tones with accurate skin rendition",
        "lighting": "Soft window light and unforced practical fixtures",
        "lens": "Eye-level medium framing respecting natural sightlines",
        "texture": "Real fabric wear, ambient dust, gentle grain",
        "avoid": ["watermark", "logo", "subtitles", "beauty filter", "stagey lighting"],
    },
    "family": {
        "medium": "Warm domestic drama realism with tactile everyday materials",
        "palette": "Cream white, timber brown, and gentle amber tones",
        "lighting": "Soft afternoon window light and warm desk lamps",
        "lens": "Eye-level medium close-ups with calm dolly moves",
        "texture": "Linen weave, natural wood grain, soft film texture",
        "avoid": ["watermark", "logo", "subtitles", "harsh cold flash", "over-smoothing"],
    },
    "sweet": {
        "medium": "Bright contemporary romance realism with airy natural styling",
        "palette": "Ivory, muted blush, and soft sage highlights",
        "lighting": "Large soft key light with clear eye catchlights",
        "lens": "Gentle tracking medium close-ups and shallow depth of field",
        "texture": "Fresh natural skin, light knitwear, airy bokeh",
        "avoid": ["watermark", "logo", "subtitles", "oversaturated candy tint", "plastic skin"],
    },
    "comedy": {
        "medium": "Crisp light-comedy realism with clean staging and expressive framing",
        "palette": "Bright warm ochre paired with clean teal accents",
        "lighting": "Even diffused key light keeping reactions readable",
        "lens": "Locked wide staging punctuated by snappy reaction close-ups",
        "texture": "Clean natural textiles and crisp prop readability",
        "avoid": ["watermark", "logo", "subtitles", "gloomy shadows", "heavy blur"],
    },
}

_UNIT_COST_IMAGE = 0.04
_UNIT_COST_VIDEO_PER_SEC = 0.12
_UNIT_COST_AUDIO = 0.02

_ACTION_VERBS_ZH = ("走", "跑", "冲", "拿", "推", "拉", "转身", "坐下", "站起", "打", "踢", "抱", "哭", "笑", "看", "低头", "抬头", "举", "扔")
_ACTION_VERBS_EN = re.compile(
    r"\b(walk|run|sprint|grab|push|pull|turn|sit|stand|strike|kick|hug|cry|laugh|stare|raise|throw|leap|draw)\w*\b",
    re.IGNORECASE,
)

_CONTRADICTIONS: tuple[tuple[re.Pattern[str], re.Pattern[str], str], ...] = (
    (re.compile(r"8\s*mm|胶片感|film\s*grain", re.I), re.compile(r"\b4k\b|超清|ultra\s*sharp", re.I), "Film grain conflicts with ultra-sharp 4K."),
    (re.compile(r"慢动作|slow\s*motion", re.I), re.compile(r"高速|high\s*speed", re.I), "Slow motion conflicts with high-speed action."),
    (re.compile(r"电影感|locked\s*tripod", re.I), re.compile(r"纪实手持|documentary\s*handheld", re.I), "Locked cinematic style conflicts with documentary handheld."),
)

_EP_HEADER_RE = re.compile(r"^(?:第\s*(\d+)\s*集|EP\s*0*(\d+))\s*[:：\-—]?\s*(.*)$", re.IGNORECASE)
_SPEAKER_RE = re.compile(r"^([A-Za-z\u4e00-\u9fff][\w\u4e00-\u9fff]{0,14})\s*[:：]\s*(.+)$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_id(value: str, label: str = "id") -> str:
    cleaned = str(value or "").strip()
    if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned or not _ID_RE.match(cleaned):
        raise ValueError(f"Invalid {label}: {value!r}")
    return cleaned


def _dialogue_duration_estimate(text: str) -> float:
    cleaned = str(text or "").strip()
    if not cleaned:
        return 0.0
    cjk_chars = len(_CJK_RE.findall(cleaned))
    non_cjk = _CJK_RE.sub(" ", cleaned)
    words = len([w for w in non_cjk.split() if w.strip()])
    return round(cjk_chars / 4.5 + words / 2.8, 2)


def estimate_episode_seconds(episode: dict[str, Any]) -> int:
    """Estimate episode runtime from shots, script length, or beats."""
    shots = episode.get("shots") or []
    if shots:
        total = sum(max(1.0, float(s.get("duration", 4))) for s in shots)
        return max(15, round(total))
    script = re.sub(r"\s+", "", str(episode.get("script") or ""))
    if script:
        return max(15, min(1800, round(len(script) / 4.5 + 8)))
    beats = episode.get("beats") or []
    if beats:
        total = 0.0
        for beat in beats:
            chars = len(re.sub(r"\s+", "", str(beat.get("text") or "")))
            total += max(4.0, min(25.0, chars / 5.0 + 4.0))
        return max(15, round(total))
    return 0


def balance_beats(beats: list[dict[str, Any]], target_seconds: int) -> list[dict[str, Any]]:
    """Scale beat durations to sum exactly to target_seconds via largest-remainder."""
    if not beats or target_seconds <= 0:
        return beats
    goal = int(round(target_seconds))
    if goal < len(beats):
        for beat in beats:
            beat["seconds"] = 1
        return beats
    weights = [max(0.0, float(b.get("seconds", 0))) for b in beats]
    if sum(weights) <= 0:
        weights = [1.0 for _ in beats]
    weight_sum = sum(weights)
    remaining = goal - len(beats)
    raw = [w * remaining / weight_sum for w in weights]
    extra = [int(math.floor(v)) for v in raw]
    leftover = remaining - sum(extra)
    order = sorted(range(len(raw)), key=lambda i: raw[i] - extra[i], reverse=True)
    for idx in order[:leftover]:
        extra[idx] += 1
    for idx, beat in enumerate(beats):
        beat["seconds"] = 1 + extra[idx]
    return beats


def _shot_input_hash(project: dict[str, Any], shot: dict[str, Any], dialect: str) -> str:
    payload = {
        "dialect": dialect,
        "shot": {k: shot.get(k) for k in ("id", "scene_id", "characters", "wardrobe", "camera_size", "movement", "action", "dialogue", "duration", "video_mode", "reference_tags")},
        "style": project.get("styles", [{}])[0] if project.get("styles") else {},
        "characters": {c["id"]: c.get("identity_lock", "") for c in project.get("characters", []) if c["id"] in (shot.get("characters") or [])},
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _count_action_verbs(action_text: str) -> int:
    text = str(action_text or "")
    zh_hits = sum(1 for v in _ACTION_VERBS_ZH if v in text)
    en_hits = len(_ACTION_VERBS_EN.findall(text))
    return zh_hits + en_hits


def _resolve_look(character: dict[str, Any], shot: dict[str, Any], episode_id: str) -> dict[str, Any]:
    looks = character.get("looks") or []
    wardrobe = shot.get("wardrobe") or {}
    bound_id = wardrobe.get(character["id"])
    if bound_id:
        for look in looks:
            if look.get("id") == bound_id:
                return look
    for look in looks:
        if episode_id in (look.get("episodes") or []):
            return look
    if looks:
        return looks[0]
    return {"id": "LOOK-01", "text": character.get("default_outfit", "standard attire")}


def compile_shot_prompt(project: dict[str, Any], episode: dict[str, Any], shot: dict[str, Any], dialect: str = "generic_en") -> dict[str, Any]:
    """Compile a structured shot into a target prompt dialect with literal asset locks."""
    if dialect not in PROMPT_DIALECTS:
        raise ValueError(f"Unsupported dialect: {dialect!r}. Expected one of {PROMPT_DIALECTS}.")
    warnings: list[str] = []
    style = project.get("styles", [{}])[0] if project.get("styles") else {}
    char_map = {c["id"]: c for c in project.get("characters", [])}
    scene_map = {s["id"]: s for s in project.get("scenes", [])}
    scene = scene_map.get(shot.get("scene_id", ""), {})
    cam_key = str(shot.get("camera_size", "medium"))
    cam_zh, cam_en = CAMERA_SIZES.get(cam_key, ("中景", "medium shot"))
    dur = max(1, int(round(float(shot.get("duration", 4)))))
    video_mode = str(shot.get("video_mode", "reference"))
    refs = list(shot.get("reference_tags") or [])

    if dialect == "timeline_h3" and video_mode == "first_last_frame" and refs:
        warnings.append("DR-009: timeline_h3 forbids mixing first_last_frame mode with reference_tags.")

    char_blocks: list[str] = []
    for cid in shot.get("characters") or []:
        c = char_map.get(cid)
        if not c:
            warnings.append(f"Missing character reference: {cid}")
            continue
        look = _resolve_look(c, shot, episode.get("id", ""))
        lock_txt = str(c.get("identity_lock") or c.get("name") or cid).strip()
        look_txt = str(look.get("text") or "").strip()
        if dialect == "generic_zh":
            char_blocks.append(f"[{cid} {c.get('name', cid)}] 身份锁：{lock_txt}；造型({look.get('id', 'LOOK-01')})：{look_txt}")
        else:
            char_blocks.append(f"[{cid} {c.get('name', cid)}] identity={lock_txt}; look({look.get('id', 'LOOK-01')})={look_txt}")

    scene_label = f"{scene.get('id', shot.get('scene_id', 'SCN'))} {scene.get('name', '')}".strip()
    scene_desc = str(scene.get("description") or "").strip()
    movement = str(shot.get("movement") or "static").strip()
    action = str(shot.get("action") or "").strip()
    dialogue = str(shot.get("dialogue") or "").strip()
    avoid = ", ".join(style.get("avoid") or [])

    if dialect == "generic_zh":
        lines = [
            f"镜头 {shot['id']} | {cam_zh} | {movement} | {dur}s | 模式：{video_mode}",
            f"场景：{scene_label} — {scene_desc}" if scene_desc else f"场景：{scene_label}",
            *char_blocks,
            f"动作：{action}",
        ]
        if dialogue:
            lines.append(f"对白：{dialogue}")
        if style.get("medium"):
            lines.append(f"风格锚：{style['medium']}；色调：{style.get('palette', '')}")
        if avoid:
            lines.append(f"规避：{avoid}")
        text = "\n".join(lines)
    elif dialect == "cinematic_v2":
        mid = max(1, dur // 2)
        lines = [
            f"[SHOT {shot['id']}] {cam_en}, {movement}, {dur}s ({video_mode})",
            f"SETTING: {scene_label}. {scene_desc}".strip(),
            f"SUBJECTS: {' | '.join(char_blocks)}" if char_blocks else "SUBJECTS: environment only",
            f"BEAT [0s-{mid}s]: Establish framing and posture.",
            f"BEAT [{mid}s-{dur}s]: {action}",
        ]
        if dialogue:
            lines.append(f'AUDIO/DIALOGUE: "{dialogue}"')
        if style.get("lighting") or style.get("palette"):
            lines.append(f"LIGHT/COLOR: {style.get('lighting', '')} / {style.get('palette', '')}")
        if avoid:
            lines.append(f"NEGATIVE: {avoid}")
        text = "\n".join(lines)
    elif dialect == "timeline_h3":
        music = str(shot.get("music") or "N/A")
        lines = [
            f"H3_MODE={video_mode} | DURATION=00:00-00:{dur:02d} | CAMERA={cam_en} ({movement})",
            f"SCENE: {scene_label} {scene_desc}".strip(),
            f"LOCKS: {' ; '.join(char_blocks)}" if char_blocks else "LOCKS: none",
            f"ACTION_00_TO_{dur:02d}: {action}",
            f"DIALOGUE: {dialogue or 'N/A'} | MUSIC: {music}",
        ]
        if avoid:
            lines.append(f"AVOID: {avoid}")
        text = "\n".join(lines)
    elif dialect == "motion_kling":
        lines = [
            f"{cam_en} with {movement} camera motion, {dur}s clip.",
            f"Location: {scene_label}. {scene_desc}".strip(),
            "Characters: " + ("; ".join(char_blocks) if char_blocks else "none"),
            f"Primary motion: {action}",
        ]
        if dialogue:
            lines.append(f"Lip-sync dialogue: {dialogue}")
        if avoid:
            lines.append(f"Exclude: {avoid}")
        text = " ".join(lines)
    elif dialect == "scene_wan":
        lines = [
            f"[{scene_label}] {cam_en}, {movement}, duration={dur}s.",
            f"Visual base: {style.get('medium', 'realistic cinema')}.",
            f"Cast: {' | '.join(char_blocks)}" if char_blocks else "Cast: empty frame",
            f"Motion cue: {action}",
        ]
        if avoid:
            lines.append(f"Avoid: {avoid}")
        text = "\n".join(lines)
    else:  # generic_en
        lines = [
            f"Shot {shot['id']} | {cam_en} | {movement} | {dur}s | mode={video_mode}",
            f"Scene: {scene_label} — {scene_desc}" if scene_desc else f"Scene: {scene_label}",
            *char_blocks,
            f"Action: {action}",
        ]
        if dialogue:
            lines.append(f'Dialogue: "{dialogue}"')
        if style.get("medium"):
            lines.append(f"Style anchor: {style['medium']}; Palette: {style.get('palette', '')}")
        if avoid:
            lines.append(f"Avoid: {avoid}")
        text = "\n".join(lines)

    input_hash = _shot_input_hash(project, shot, dialect)
    return {"shot_id": shot["id"], "dialect": dialect, "text": text, "input_hash": input_hash, "warnings": warnings}


def missing_prerequisites(project: dict[str, Any], stage: str, episode_id: str = "") -> list[str]:
    """Return missing prerequisite descriptions required before advancing a stage."""
    missing: list[str] = []
    meta = project.get("meta") or {}
    bible = project.get("bible") or {}
    if stage == "bible":
        if not str(meta.get("logline") or "").strip() and not str(meta.get("theme") or "").strip():
            missing.append("concept.logline or concept.theme")
    elif stage == "assets":
        if not str(bible.get("premise") or "").strip():
            missing.append("bible.premise")
    elif stage == "episodes":
        if not str(bible.get("premise") or "").strip():
            missing.append("bible.premise")
        if not str(meta.get("logline") or "").strip():
            missing.append("concept.logline")
        if not project.get("characters"):
            missing.append("at least 1 character")
        if not project.get("scenes"):
            missing.append("at least 1 scene")
    elif stage == "storyboards":
        eps = project.get("episodes") or []
        ep = next((e for e in eps if e.get("id") == episode_id), eps[0] if eps else None)
        if not ep:
            missing.append("at least 1 episode")
        elif not str(ep.get("script") or "").strip() and not ep.get("beats"):
            missing.append("episode script or beats")
        if not project.get("characters"):
            missing.append("at least 1 character")
        if not project.get("scenes"):
            missing.append("at least 1 scene")
    return missing


def validate_project(project: dict[str, Any], only_episode: str | None = None) -> dict[str, Any]:
    """Run deterministic hard QA checks (DR-001..DR-011) over a drama project."""
    findings: list[dict[str, Any]] = []

    def add(rule_id: str, level: str, message: str, episode_id: str = "", shot_id: str = "", field: str = "") -> None:
        findings.append(
            {
                "rule_id": rule_id,
                "level": level,
                "message": message,
                "episode_id": episode_id or None,
                "shot_id": shot_id or None,
                "field": field or None,
            }
        )

    styles = project.get("styles") or []
    if not styles or not str(styles[0].get("medium") or "").strip():
        add("DR-007", "warn", "Global style anchor is missing.", field="styles")
    elif styles[0].get("status") != "accepted":
        add("DR-007", "warn", "Style anchor is still proposed; lock it (accepted) before final render.", field="styles")

    char_ids: set[str] = set()
    scene_ids: set[str] = set()
    seen: set[str] = set()
    for kind, key in (("character", "characters"), ("scene", "scenes"), ("prop", "props")):
        for item in project.get(key) or []:
            iid = str(item.get("id") or "").strip()
            if not iid:
                add("DR-001", "error", f"{kind} has empty ID.", field="id")
                continue
            tag = f"{kind}:{iid}"
            if tag in seen:
                add("DR-001", "error", f"Duplicate {kind} ID: {iid}", field="id")
            seen.add(tag)
            if kind == "character":
                char_ids.add(iid)
            elif kind == "scene":
                scene_ids.add(iid)

    char_looks = {c["id"]: {lk.get("id") for lk in (c.get("looks") or [])} for c in (project.get("characters") or []) if c.get("id")}
    for prop in project.get("props") or []:
        owner = str(prop.get("owner") or "").strip()
        if owner and owner not in char_ids:
            add("DR-002", "error", f"Prop {prop.get('id')} references unknown owner {owner}.", field="owner")

    episodes = [e for e in (project.get("episodes") or []) if only_episode is None or e.get("id") == only_episode]
    if not episodes:
        add("DR-008", "info", "No episodes created yet.", field="episodes")

    ep_seen: set[str] = set()
    shot_seen: dict[str, str] = {}
    max_budget = float((project.get("meta") or {}).get("budget_usd", 50.0))
    total_cost = 0.0
    dialect = str((project.get("meta") or {}).get("dialect") or "generic_en")

    for ep in episodes:
        eid = str(ep.get("id") or "").strip()
        if not eid:
            add("DR-001", "error", "Episode has empty ID.", field="episodes")
            continue
        if eid in ep_seen:
            add("DR-001", "error", f"Duplicate episode ID: {eid}", episode_id=eid, field="episodes")
        ep_seen.add(eid)

        target_sec = int(ep.get("target_seconds") or (project.get("meta") or {}).get("target_seconds") or 90)
        beats = ep.get("beats") or []
        if beats:
            beat_sum = sum(float(b.get("seconds", 0)) for b in beats)
            if abs(beat_sum - target_sec) > max(3.0, target_sec * 0.1):
                add("DR-003", "warn", f"Beat sum ({beat_sum:.0f}s) diverges from episode target ({target_sec}s).", episode_id=eid, field="beats")

        shots = ep.get("shots") or []
        shot_sum = 0.0
        for shot in shots:
            sid = str(shot.get("id") or "").strip()
            if not sid:
                add("DR-001", "error", "Shot has empty ID.", episode_id=eid, field="shots")
                continue
            if sid in shot_seen:
                add("DR-001", "error", f"Duplicate shot ID {sid} across {shot_seen[sid]} / {eid}.", episode_id=eid, shot_id=sid, field="id")
            else:
                shot_seen[sid] = eid

            dur = float(shot.get("duration", 0))
            shot_sum += dur
            total_cost += dur * _UNIT_COST_VIDEO_PER_SEC + _UNIT_COST_IMAGE + (_UNIT_COST_AUDIO if shot.get("dialogue") else 0.0)

            scn = str(shot.get("scene_id") or "").strip()
            if not scn or scn not in scene_ids:
                add("DR-002", "error", f"Shot {sid} references unknown scene {scn!r}.", episode_id=eid, shot_id=sid, field="scene_id")
            for cid in shot.get("characters") or []:
                if cid not in char_ids:
                    add("DR-002", "error", f"Shot {sid} references unknown character {cid!r}.", episode_id=eid, shot_id=sid, field="characters")
                else:
                    bound_look = (shot.get("wardrobe") or {}).get(cid)
                    if bound_look and bound_look not in char_looks.get(cid, set()):
                        add("DR-002", "error", f"Shot {sid} binds unknown LOOK {bound_look!r} for {cid}.", episode_id=eid, shot_id=sid, field="wardrobe")

            dlg = str(shot.get("dialogue") or "").strip()
            if dlg:
                needed = _dialogue_duration_estimate(dlg)
                if needed > max(1.0, dur) * 1.15:
                    add("DR-004", "warn", f"Dialogue needs ~{needed:.1f}s but shot duration is {dur:.1f}s.", episode_id=eid, shot_id=sid, field="dialogue")

            verbs = _count_action_verbs(shot.get("action", ""))
            if verbs > 2 and dur <= 5:
                add("DR-005", "warn", f"Shot {sid} packs {verbs} action verbs in {dur:.0f}s (prefer one shot, one action).", episode_id=eid, shot_id=sid, field="action")

            combined_text = " ".join(
                [
                    str(shot.get("action") or ""),
                    str(shot.get("movement") or ""),
                    str((styles[0] if styles else {}).get("medium") or ""),
                    str((styles[0] if styles else {}).get("texture") or ""),
                ]
            )
            for pat_a, pat_b, msg in _CONTRADICTIONS:
                if pat_a.search(combined_text) and pat_b.search(combined_text):
                    add("DR-006", "warn", msg, episode_id=eid, shot_id=sid, field="constraints")

            if dialect == "timeline_h3" and shot.get("video_mode") == "first_last_frame" and (shot.get("reference_tags") or []):
                add("DR-009", "error", "timeline_h3 prohibits mixing first_last_frame with reference_tags.", episode_id=eid, shot_id=sid, field="video_mode")

            compiled_hash = (ep.get("compiled_prompts") or {}).get(sid, {}).get("input_hash")
            if compiled_hash:
                current_hash = _shot_input_hash(project, shot, dialect)
                if compiled_hash != current_hash:
                    add("DR-010", "warn", f"Compiled prompt for {sid} is stale after shot/asset edits.", episode_id=eid, shot_id=sid, field="prompts")

        if shots and abs(shot_sum - target_sec) > max(5.0, target_sec * 0.2):
            add("DR-003", "info", f"Total shot duration ({shot_sum:.0f}s) differs from target ({target_sec}s).", episode_id=eid, field="shots")

    total_cost += (len(project.get("characters") or []) * 3 + len(project.get("scenes") or [])) * _UNIT_COST_IMAGE
    if max_budget > 0 and total_cost > max_budget:
        add("DR-011", "warn", f"Estimated production cost (${total_cost:.2f}) exceeds budget (${max_budget:.2f}).", field="ledger")

    errors = sum(1 for f in findings if f["level"] == "error")
    warns = sum(1 for f in findings if f["level"] == "warn")
    infos = sum(1 for f in findings if f["level"] == "info")
    return {
        "passed": errors == 0,
        "errors": errors,
        "warnings": warns,
        "infos": infos,
        "estimated_cost_usd": round(total_cost, 2),
        "findings": findings,
    }


def compute_ledger(project: dict[str, Any]) -> dict[str, Any]:
    """Compute production ledger metrics across all 8 stages."""
    episodes = project.get("episodes") or []
    total_shots = sum(len(e.get("shots") or []) for e in episodes)
    total_duration = sum(float(s.get("duration", 0)) for e in episodes for s in (e.get("shots") or []))
    compiled_count = sum(len(e.get("compiled_prompts") or {}) for e in episodes)
    dialogue_shots = sum(1 for e in episodes for s in (e.get("shots") or []) if str(s.get("dialogue") or "").strip())
    asset_images = len(project.get("characters") or []) * 3 + len(project.get("scenes") or []) + len(project.get("props") or [])
    image_cost = round((asset_images + total_shots) * _UNIT_COST_IMAGE, 2)
    video_cost = round(total_duration * _UNIT_COST_VIDEO_PER_SEC, 2)
    audio_cost = round(dialogue_shots * _UNIT_COST_AUDIO, 2)
    total_cost = round(image_cost + video_cost + audio_cost, 2)

    qa = validate_project(project)
    stage_status = {
        "concept": bool((project.get("meta") or {}).get("logline")),
        "bible": bool((project.get("bible") or {}).get("premise")) and bool(project.get("styles")),
        "assets": bool(project.get("characters")) and bool(project.get("scenes")),
        "episodes": bool(episodes),
        "storyboards": total_shots > 0,
        "prompts": compiled_count > 0 and compiled_count >= total_shots and total_shots > 0,
        "ledger": total_shots > 0 or asset_images > 0,
        "qa": qa["passed"],
    }
    completed = sum(1 for ok in stage_status.values() if ok)
    return {
        "total_episodes": len(episodes),
        "total_shots": total_shots,
        "total_duration_seconds": round(total_duration, 1),
        "compiled_prompts": compiled_count,
        "asset_reference_frames": asset_images,
        "cost_breakdown_usd": {
            "images": image_cost,
            "video": video_cost,
            "audio": audio_cost,
            "total": total_cost,
            "budget": float((project.get("meta") or {}).get("budget_usd", 50.0)),
        },
        "stage_status": stage_status,
        "stage_completion_pct": round((completed / len(STAGES)) * 100),
    }


def export_markdown(project: dict[str, Any]) -> str:
    """Export project state as clean Markdown handoff document."""
    meta = project.get("meta") or {}
    bible = project.get("bible") or {}
    style = (project.get("styles") or [{}])[0]
    lines = [
        f"# {meta.get('title', project['id'])}",
        "",
        f"- **Project ID**: `{project['id']}`",
        f"- **Genre**: `{meta.get('genre', 'urban')}` | **Dialect**: `{meta.get('dialect', 'generic_en')}` | **Aspect**: `{meta.get('aspect_ratio', '9:16')}`",
        f"- **Logline**: {meta.get('logline', '')}",
        "",
        "## Story Bible",
        bible.get("premise", "(pending)"),
        "",
        f"### Style Anchor (`{style.get('status', 'proposed')}`)",
        f"- Medium: {style.get('medium', '')}",
        f"- Palette: {style.get('palette', '')}",
        f"- Lighting: {style.get('lighting', '')}",
        "",
        "## Assets",
    ]
    for c in project.get("characters") or []:
        lines.append(f"- **Character `{c['id']}` ({c['name']})**: {c.get('identity_lock', '')} | LOOKs: {len(c.get('looks') or [])}")
    for s in project.get("scenes") or []:
        lines.append(f"- **Scene `{s['id']}` ({s['name']})**: {s.get('description', '')}")
    for p in project.get("props") or []:
        lines.append(f"- **Prop `{p['id']}` ({p['name']})**: owner=`{p.get('owner', '')}`")
    lines.append("")
    for ep in project.get("episodes") or []:
        lines.append(f"## Episode `{ep['id']}` — {ep.get('title', '')} ({ep.get('target_seconds', 90)}s)")
        for shot in ep.get("shots") or []:
            lines.append(f"- `{shot['id']}` ({shot.get('duration', 4)}s, {shot.get('camera_size', 'medium')}): {shot.get('action', '')}")
        lines.append("")
    return "\n".join(lines)


class DramaStudio:
    """In-memory or directory-backed 8-stage short-drama project studio."""

    def __init__(self, store_dir: str | Path | None = None) -> None:
        self.projects: dict[str, dict[str, Any]] = {}
        self.store_dir: Path | None = Path(store_dir).resolve() if store_dir else None
        if self.store_dir:
            self.store_dir.mkdir(parents=True, exist_ok=True)
            self._load_all()

    def _project_file(self, project_id: str) -> Path:
        if not self.store_dir:
            raise RuntimeError("store_dir is not configured.")
        pid = _validate_id(project_id, "project_id")
        target = (self.store_dir / pid / "project.json").resolve()
        if self.store_dir not in target.parents:
            raise ValueError(f"Path traversal blocked: {project_id!r}")
        return target

    def _load_all(self) -> None:
        if not self.store_dir:
            return
        for pfile in sorted(self.store_dir.glob("*/project.json")):
            try:
                data = json.loads(pfile.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("id"):
                    self.projects[data["id"]] = data
            except (OSError, json.JSONDecodeError):
                continue

    def _save(self, project: dict[str, Any]) -> None:
        project["updated_at"] = _utc_now()
        self.projects[project["id"]] = project
        if self.store_dir:
            pfile = self._project_file(project["id"])
            pfile.parent.mkdir(parents=True, exist_ok=True)
            pfile.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")

    def _require(self, project_id: str) -> dict[str, Any]:
        pid = _validate_id(project_id, "project_id")
        proj = self.projects.get(pid)
        if not proj:
            raise KeyError(f"Project not found: {pid!r}")
        return proj

    def create_project(
        self,
        project_id: str,
        title: str,
        genre: str = "urban",
        logline: str = "",
        theme: str = "",
        aspect_ratio: str = "9:16",
        duration_mode: str = "auto",
        target_seconds: int = 90,
        dialect: str = "generic_en",
        budget_usd: float = 50.0,
    ) -> dict[str, Any]:
        pid = _validate_id(project_id, "project_id")
        genre_key = genre if genre in STYLE_PRESETS else "urban"
        preset = STYLE_PRESETS[genre_key]
        dialect_key = dialect if dialect in PROMPT_DIALECTS else "generic_en"
        project: dict[str, Any] = {
            "id": pid,
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "meta": {
                "title": str(title or pid).strip(),
                "genre": genre_key,
                "logline": str(logline or "").strip(),
                "theme": str(theme or "").strip(),
                "aspect_ratio": aspect_ratio,
                "duration_mode": "auto" if duration_mode == "auto" else "fixed",
                "target_seconds": max(15, int(target_seconds)),
                "dialect": dialect_key,
                "budget_usd": max(1.0, float(budget_usd)),
            },
            "bible": {"premise": "", "worldbuilding": "", "arc": "", "visual_direction": ""},
            "styles": [{"id": "STYLE_A", "status": "proposed", **preset}],
            "characters": [],
            "scenes": [],
            "props": [],
            "episodes": [],
        }
        self._save(project)
        return {"ok": True, "project": project}

    def update_bible(self, project_id: str, premise: str = "", worldbuilding: str = "", arc: str = "", visual_direction: str = "", lock_style: bool | None = None) -> dict[str, Any]:
        proj = self._require(project_id)
        if premise:
            proj["bible"]["premise"] = str(premise).strip()
        if worldbuilding:
            proj["bible"]["worldbuilding"] = str(worldbuilding).strip()
        if arc:
            proj["bible"]["arc"] = str(arc).strip()
        if visual_direction:
            proj["bible"]["visual_direction"] = str(visual_direction).strip()
        if lock_style is not None and proj.get("styles"):
            proj["styles"][0]["status"] = "accepted" if lock_style else "proposed"
        self._save(proj)
        return {"ok": True, "bible": proj["bible"], "style": proj["styles"][0]}

    def upsert_asset(self, project_id: str, kind: str, asset: dict[str, Any]) -> dict[str, Any]:
        proj = self._require(project_id)
        kind_norm = str(kind or "").strip().lower()
        mapping = {"character": "characters", "scene": "scenes", "prop": "props"}
        if kind_norm not in mapping:
            return {"ok": False, "code": "E_INVALID_ASSET_KIND", "error": f"Unknown asset kind: {kind!r}"}
        aid = _validate_id(asset.get("id", ""), f"{kind_norm}_id")
        bucket = proj[mapping[kind_norm]]
        record = dict(asset)
        record["id"] = aid
        record["name"] = str(asset.get("name") or aid).strip()
        if kind_norm == "character":
            record.setdefault("identity_lock", "")
            record.setdefault("looks", [{"id": "LOOK-01", "text": str(asset.get("default_outfit") or "standard attire"), "episodes": []}])
        for idx, existing in enumerate(bucket):
            if existing.get("id") == aid:
                bucket[idx] = record
                self._save(proj)
                return {"ok": True, "updated": True, "asset": record}
        bucket.append(record)
        self._save(proj)
        return {"ok": True, "updated": False, "asset": record}

    def import_script(self, project_id: str, script_text: str, default_target: int = 90) -> dict[str, Any]:
        proj = self._require(project_id)
        lines = str(script_text or "").replace("\r\n", "\n").splitlines()
        episodes: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        speakers: set[str] = set()

        for raw in lines:
            stripped = raw.strip()
            if not stripped:
                continue
            m_ep = _EP_HEADER_RE.match(stripped)
            if m_ep:
                num = m_ep.group(1) or m_ep.group(2)
                ep_title = (m_ep.group(3) or f"Episode {num}").strip()
                current = {"id": f"EP{int(num):02d}", "title": ep_title, "script": "", "beats": [], "shots": [], "compiled_prompts": {}, "target_seconds": default_target}
                episodes.append(current)
                continue
            if current is None:
                current = {"id": "EP01", "title": "Episode 1", "script": "", "beats": [], "shots": [], "compiled_prompts": {}, "target_seconds": default_target}
                episodes.append(current)
            current["script"] = (current["script"] + "\n" + stripped).strip()
            m_spk = _SPEAKER_RE.match(stripped)
            if m_spk:
                speakers.add(m_spk.group(1))
            current["beats"].append({"id": f"{current['id']}-B{len(current['beats']) + 1:02d}", "text": stripped, "seconds": 0})

        for ep in episodes:
            if proj["meta"]["duration_mode"] == "auto":
                ep["target_seconds"] = estimate_episode_seconds(ep)
            balance_beats(ep["beats"], ep["target_seconds"])
            existing_idx = next((i for i, e in enumerate(proj["episodes"]) if e["id"] == ep["id"]), None)
            if existing_idx is not None:
                proj["episodes"][existing_idx] = ep
            else:
                proj["episodes"].append(ep)

        self._save(proj)
        return {"ok": True, "imported_episodes": len(episodes), "detected_speakers": sorted(speakers), "episodes": episodes}

    def add_shot(self, project_id: str, episode_id: str, shot: dict[str, Any], enforce_prereqs: bool = True) -> dict[str, Any]:
        proj = self._require(project_id)
        if enforce_prereqs:
            missing = missing_prerequisites(proj, "storyboards", episode_id)
            if missing:
                return {"ok": False, "code": "E_MISSING_PREREQS", "missing": missing, "error": f"Missing prerequisites: {', '.join(missing)}"}
        ep = next((e for e in proj["episodes"] if e["id"] == episode_id), None)
        if not ep:
            return {"ok": False, "code": "E_EPISODE_NOT_FOUND", "error": f"Episode not found: {episode_id!r}"}
        sid = _validate_id(shot.get("id", ""), "shot_id")
        record = {
            "id": sid,
            "scene_id": str(shot.get("scene_id") or ""),
            "characters": list(shot.get("characters") or []),
            "wardrobe": dict(shot.get("wardrobe") or {}),
            "camera_size": str(shot.get("camera_size") or "medium"),
            "movement": str(shot.get("movement") or "static"),
            "action": str(shot.get("action") or "").strip(),
            "dialogue": str(shot.get("dialogue") or "").strip(),
            "duration": max(1, int(round(float(shot.get("duration", 4))))),
            "video_mode": str(shot.get("video_mode") or "reference"),
            "reference_tags": list(shot.get("reference_tags") or []),
        }
        shots = ep.setdefault("shots", [])
        for idx, existing in enumerate(shots):
            if existing.get("id") == sid:
                shots[idx] = record
                self._save(proj)
                return {"ok": True, "updated": True, "shot": record}
        shots.append(record)
        if proj["meta"]["duration_mode"] == "auto":
            ep["target_seconds"] = estimate_episode_seconds(ep)
        self._save(proj)
        return {"ok": True, "updated": False, "shot": record}

    def compile_episode(self, project_id: str, episode_id: str, dialect: str | None = None) -> dict[str, Any]:
        proj = self._require(project_id)
        ep = next((e for e in proj["episodes"] if e["id"] == episode_id), None)
        if not ep:
            return {"ok": False, "code": "E_EPISODE_NOT_FOUND", "error": f"Episode not found: {episode_id!r}"}
        use_dialect = dialect or proj["meta"].get("dialect", "generic_en")
        proj["meta"]["dialect"] = use_dialect
        compiled: dict[str, Any] = {}
        all_warnings: list[str] = []
        for shot in ep.get("shots") or []:
            out = compile_shot_prompt(proj, ep, shot, dialect=use_dialect)
            compiled[shot["id"]] = out
            all_warnings.extend(out["warnings"])
        ep["compiled_prompts"] = compiled
        self._save(proj)
        return {"ok": True, "episode_id": episode_id, "dialect": use_dialect, "compiled_count": len(compiled), "warnings": all_warnings, "prompts": compiled}


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "studio_project",
        "description": "Create, inspect, list, update bible/style lock, or export Markdown handoff for a short-drama project.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["create", "get", "list", "update_bible", "export_markdown"], "default": "list"},
                "project_id": {"type": "string"},
                "title": {"type": "string"},
                "genre": {"type": "string", "enum": list(STYLE_PRESETS.keys())},
                "logline": {"type": "string"},
                "theme": {"type": "string"},
                "aspect_ratio": {"type": "string"},
                "duration_mode": {"type": "string", "enum": ["auto", "fixed"]},
                "target_seconds": {"type": "integer"},
                "dialect": {"type": "string", "enum": list(PROMPT_DIALECTS)},
                "budget_usd": {"type": "number"},
                "premise": {"type": "string"},
                "worldbuilding": {"type": "string"},
                "arc": {"type": "string"},
                "visual_direction": {"type": "string"},
                "lock_style": {"type": "boolean"},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "studio_asset",
        "description": "Add or update a locked character (with LOOK variants), scene, or prop asset.",
        "inputSchema": {
            "type": "object",
            "required": ["project_id", "kind", "asset"],
            "properties": {
                "project_id": {"type": "string"},
                "kind": {"type": "string", "enum": ["character", "scene", "prop"]},
                "asset": {"type": "object"},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "studio_episode",
        "description": "Import a multi-episode script with automatic duration estimation and proportional beat balancing.",
        "inputSchema": {
            "type": "object",
            "required": ["project_id", "script_text"],
            "properties": {
                "project_id": {"type": "string"},
                "script_text": {"type": "string"},
                "default_target": {"type": "integer", "default": 90},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "studio_storyboard",
        "description": "Add or update a storyboard shot in an episode with prerequisite validation.",
        "inputSchema": {
            "type": "object",
            "required": ["project_id", "episode_id", "shot"],
            "properties": {
                "project_id": {"type": "string"},
                "episode_id": {"type": "string"},
                "shot": {"type": "object"},
                "enforce_prereqs": {"type": "boolean", "default": True},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "studio_compile",
        "description": "Compile episode shots into target prompt dialect with literal identity locks and staleness hashes.",
        "inputSchema": {
            "type": "object",
            "required": ["project_id", "episode_id"],
            "properties": {
                "project_id": {"type": "string"},
                "episode_id": {"type": "string"},
                "dialect": {"type": "string", "enum": list(PROMPT_DIALECTS)},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "studio_qa_ledger",
        "description": "Run deterministic QA rules (DR-001..DR-011) and compute the 8-stage production ledger.",
        "inputSchema": {
            "type": "object",
            "required": ["project_id"],
            "properties": {
                "project_id": {"type": "string"},
                "only_episode": {"type": "string"},
                "store_dir": {"type": "string"},
            },
        },
    },
]

_DEFAULT_STUDIO = DramaStudio()


def _resolve_studio(args: dict[str, Any]) -> DramaStudio:
    store_dir = args.get("store_dir")
    return DramaStudio(store_dir=str(store_dir)) if store_dir else _DEFAULT_STUDIO


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the short-drama studio engine."""
    args = dict(arguments or {})
    try:
        studio = _resolve_studio(args)
        if name == "studio_project":
            op = str(args.get("op", "list")).strip().lower()
            if op == "list":
                return {"ok": True, "projects": [{"id": p["id"], "title": p["meta"]["title"], "genre": p["meta"]["genre"]} for p in studio.projects.values()]}
            if op == "create":
                return studio.create_project(
                    project_id=args.get("project_id", ""),
                    title=args.get("title", ""),
                    genre=args.get("genre", "urban"),
                    logline=args.get("logline", ""),
                    theme=args.get("theme", ""),
                    aspect_ratio=args.get("aspect_ratio", "9:16"),
                    duration_mode=args.get("duration_mode", "auto"),
                    target_seconds=int(args.get("target_seconds", 90)),
                    dialect=args.get("dialect", "generic_en"),
                    budget_usd=float(args.get("budget_usd", 50.0)),
                )
            if op == "get":
                return {"ok": True, "project": studio._require(args.get("project_id", ""))}
            if op == "update_bible":
                return studio.update_bible(
                    project_id=args.get("project_id", ""),
                    premise=args.get("premise", ""),
                    worldbuilding=args.get("worldbuilding", ""),
                    arc=args.get("arc", ""),
                    visual_direction=args.get("visual_direction", ""),
                    lock_style=args.get("lock_style"),
                )
            if op == "export_markdown":
                proj = studio._require(args.get("project_id", ""))
                return {"ok": True, "project_id": proj["id"], "markdown": export_markdown(proj)}
            return {"ok": False, "code": "E_UNKNOWN_OP", "error": f"Unknown op: {op!r}"}
        if name == "studio_asset":
            return studio.upsert_asset(args.get("project_id", ""), args.get("kind", ""), args.get("asset") or {})
        if name == "studio_episode":
            return studio.import_script(args.get("project_id", ""), args.get("script_text", ""), int(args.get("default_target", 90)))
        if name == "studio_storyboard":
            return studio.add_shot(args.get("project_id", ""), args.get("episode_id", ""), args.get("shot") or {}, bool(args.get("enforce_prereqs", True)))
        if name == "studio_compile":
            return studio.compile_episode(args.get("project_id", ""), args.get("episode_id", ""), args.get("dialect"))
        if name == "studio_qa_ledger":
            proj = studio._require(args.get("project_id", ""))
            return {"ok": True, "project_id": proj["id"], "qa": validate_project(proj, args.get("only_episode")), "ledger": compute_ledger(proj)}
        return {"ok": False, "code": "E_UNKNOWN_TOOL", "error": f"Unknown tool: {name!r}"}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return {"ok": False, "code": "E_INVALID_INPUT", "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Short-Drama Studio CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments.")
    parser.add_argument("--store-dir", type=str, default="", help="Optional project storage directory.")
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
