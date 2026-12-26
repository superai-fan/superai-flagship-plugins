"""Pure-stdlib SuperAI Voice Suite engine (TTS planner, ASR envelopes, SRT & path guard).

Clean-room Python 3.12 implementation with zero network or binary dependencies:
- Multilingual voice catalog with locale, gender, and style filtering.
- Deterministic TTS synthesis planner with CJK/Latin sentence chunking & duration estimation.
- Compatible ASR transcription envelope builder with 25 MB size enforcement & segmentation.
- SRT, WebVTT, and plain-text subtitle exporters.
- Workspace-bounded file-protection and path-traversal guard (symlink & collision safe).
- Thread-safe output slot lock and concurrency queue.
- MCP-style TOOL_SPEC, handle_tool(name, arguments), and CLI main(argv).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLUGIN_ID = "superai-voice-suite"
PLUGIN_VERSION = "1.0.0"
MAX_AUDIO_BYTES = 25 * 1024 * 1024
ALLOWED_AUDIO_EXTS: tuple[str, ...] = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".webm")
ALLOWED_SUBTITLE_FORMATS: tuple[str, ...] = ("srt", "vtt", "txt")

_VOICE_ID_RE = re.compile(r"^[a-z]{2,8}(?:-[a-z0-9]{2,12}){1,5}$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；!?;.\n])\s*")

VOICE_CATALOG: tuple[dict[str, str], ...] = (
    {"id": "zh-cn-warm-f", "label": "Warm Mandarin Female", "locale": "zh-CN", "gender": "Female", "style": "narration"},
    {"id": "zh-cn-calm-m", "label": "Calm Mandarin Male", "locale": "zh-CN", "gender": "Male", "style": "documentary"},
    {"id": "zh-cn-crisp-f", "label": "Crisp Mandarin Female", "locale": "zh-CN", "gender": "Female", "style": "assistant"},
    {"id": "zh-tw-gentle-f", "label": "Gentle Taiwan Mandarin Female", "locale": "zh-TW", "gender": "Female", "style": "narration"},
    {"id": "en-us-clear-f", "label": "Clear US English Female", "locale": "en-US", "gender": "Female", "style": "assistant"},
    {"id": "en-us-studio-m", "label": "Studio US English Male", "locale": "en-US", "gender": "Male", "style": "podcast"},
    {"id": "en-gb-calm-f", "label": "Calm UK English Female", "locale": "en-GB", "gender": "Female", "style": "narration"},
    {"id": "ja-jp-bright-f", "label": "Bright Japanese Female", "locale": "ja-JP", "gender": "Female", "style": "assistant"},
    {"id": "ko-kr-even-m", "label": "Even Korean Male", "locale": "ko-KR", "gender": "Male", "style": "narration"},
    {"id": "fr-fr-soft-f", "label": "Soft French Female", "locale": "fr-FR", "gender": "Female", "style": "narration"},
    {"id": "de-de-steady-m", "label": "Steady German Male", "locale": "de-DE", "gender": "Male", "style": "documentary"},
    {"id": "es-es-warm-f", "label": "Warm Spanish Female", "locale": "es-ES", "gender": "Female", "style": "podcast"},
)

_VOICE_BY_ID: dict[str, dict[str, str]] = {v["id"]: v for v in VOICE_CATALOG}


def is_valid_voice_id(voice_id: str) -> bool:
    """Return True if voice_id is in the catalog or matches the safe naming syntax."""
    clean = (voice_id or "").strip().lower()
    return clean in _VOICE_BY_ID or bool(_VOICE_ID_RE.match(clean))


def list_voices(*, locale: str = "", gender: str = "") -> dict[str, Any]:
    """Filter the curated multilingual voice catalog."""
    loc_q = locale.strip().lower()
    gen_q = gender.strip().lower()
    items = [
        dict(v)
        for v in VOICE_CATALOG
        if (not loc_q or v["locale"].lower().startswith(loc_q))
        and (not gen_q or v["gender"].lower() == gen_q)
    ]
    return {"total": len(items), "voices": items}


def split_sentences(text: str, *, max_chunk_chars: int = 220) -> list[str]:
    """Split CJK and Latin text on natural sentence boundaries within max_chunk_chars."""
    if max_chunk_chars < 10:
        raise ValueError("max_chunk_chars must be >= 10.")
    clean = (text or "").strip()
    if not clean:
        return []
    raw_parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(clean) if p.strip()]
    chunks: list[str] = []
    current = ""
    for part in raw_parts:
        while len(part) > max_chunk_chars:
            if current:
                chunks.append(current)
                current = ""
            cut = part.rfind(" ", 0, max_chunk_chars)
            if cut < max_chunk_chars // 2:
                cut = max_chunk_chars
            chunks.append(part[:cut].strip())
            part = part[cut:].strip()
        if not current:
            current = part
        elif len(current) + 1 + len(part) <= max_chunk_chars:
            joiner = "" if any("\u4e00" <= ch <= "\u9fff" for ch in current[-1:] + part[:1]) else " "
            current = f"{current}{joiner}{part}"
        else:
            chunks.append(current)
            current = part
    if current:
        chunks.append(current)
    return chunks


def _estimate_duration_ms(text: str, speed: float) -> int:
    """Estimate speech duration in milliseconds for CJK + Latin mixed text."""
    cjk_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af")
    non_cjk_words = len(re.findall(r"[A-Za-z0-9]+", text))
    base_sec = (cjk_chars / 4.2) + (non_cjk_words / 2.6)
    adjusted = max(0.35, base_sec / max(0.25, speed))
    return int(round(adjusted * 1000))


def plan_tts_synthesis(
    text: str,
    *,
    voice_id: str = "zh-cn-warm-f",
    speed: float = 1.0,
    pitch_semitones: float = 0.0,
    volume_pct: int = 100,
    output_format: str = "mp3",
    max_chunk_chars: int = 220,
) -> dict[str, Any]:
    """Create a deterministic TTS synthesis plan with chunk timings and validation."""
    if not (text or "").strip():
        raise ValueError("text cannot be empty.")
    vid = voice_id.strip().lower()
    if not is_valid_voice_id(vid):
        raise ValueError(f"Invalid voice_id '{voice_id}'.")
    if not (0.5 <= speed <= 2.0):
        raise ValueError("speed must be between 0.5 and 2.0.")
    if not (-12.0 <= pitch_semitones <= 12.0):
        raise ValueError("pitch_semitones must be between -12 and 12.")
    if not (10 <= volume_pct <= 200):
        raise ValueError("volume_pct must be between 10 and 200.")
    fmt = output_format.strip().lower().lstrip(".")
    if fmt not in ("mp3", "wav", "ogg", "flac"):
        raise ValueError(f"Unsupported output_format '{output_format}'.")

    raw_chunks = split_sentences(text, max_chunk_chars=max_chunk_chars)
    planned_chunks: list[dict[str, Any]] = []
    cursor_ms = 0
    pause_ms = 180
    for idx, chunk in enumerate(raw_chunks, start=1):
        dur_ms = _estimate_duration_ms(chunk, speed)
        planned_chunks.append({
            "index": idx,
            "text": chunk,
            "chars": len(chunk),
            "start_ms": cursor_ms,
            "end_ms": cursor_ms + dur_ms,
            "duration_ms": dur_ms,
        })
        cursor_ms += dur_ms + (pause_ms if idx < len(raw_chunks) else 0)

    voice_info = _VOICE_BY_ID.get(vid, {"id": vid, "label": vid, "locale": "custom", "gender": "Unknown", "style": "default"})
    return {
        "ok": True,
        "voice": voice_info,
        "output_format": fmt,
        "speed": speed,
        "pitch_semitones": pitch_semitones,
        "volume_pct": volume_pct,
        "chunk_count": len(planned_chunks),
        "estimated_duration_ms": cursor_ms,
        "estimated_bytes": int(round((cursor_ms / 1000.0) * (16000 if fmt == "mp3" else 32000))),
        "chunks": planned_chunks,
    }


def format_timestamp(ms: int, *, style: str = "srt") -> str:
    """Format milliseconds into SRT (comma) or WebVTT (dot) timestamp."""
    safe_ms = max(0, int(ms))
    hours, rem = divmod(safe_ms, 3600000)
    minutes, rem = divmod(rem, 60000)
    seconds, millis = divmod(rem, 1000)
    sep = "," if style == "srt" else "."
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{sep}{millis:03d}"


def build_asr_envelope(
    *,
    filename: str,
    byte_size: int,
    transcript: str = "",
    segments: list[dict[str, Any]] | None = None,
    language: str = "zh",
    model: str = "asr-standard-v1",
) -> dict[str, Any]:
    """Validate audio metadata (25 MB limit) and build a normalized ASR envelope."""
    clean_name = (filename or "").strip()
    if not clean_name:
        raise ValueError("filename is required.")
    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        raise ValueError(f"Unsupported audio extension '{ext}'. Allowed: {', '.join(ALLOWED_AUDIO_EXTS)}")
    if byte_size < 0:
        raise ValueError("byte_size must be >= 0.")
    if byte_size > MAX_AUDIO_BYTES:
        raise ValueError(f"Audio size {byte_size} exceeds 25 MB limit ({MAX_AUDIO_BYTES} bytes).")

    norm_segments: list[dict[str, Any]] = []
    if segments:
        for idx, seg in enumerate(segments, start=1):
            start_ms = max(0, int(seg.get("start_ms", 0)))
            end_ms = max(start_ms + 100, int(seg.get("end_ms", start_ms + 1000)))
            seg_text = str(seg.get("text", "")).strip()
            if not seg_text:
                continue
            norm_segments.append({
                "index": idx,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "speaker": str(seg.get("speaker", "S1")).strip() or "S1",
                "text": seg_text,
                "confidence": round(float(seg.get("confidence", 0.95)), 4),
            })
    elif transcript.strip():
        cursor = 0
        raw_sents = [p.strip() for p in _SENTENCE_SPLIT_RE.split(transcript.strip()) if p.strip()]
        for idx, sent in enumerate(raw_sents, start=1):
            dur = _estimate_duration_ms(sent, 1.0)
            norm_segments.append({
                "index": idx,
                "start_ms": cursor,
                "end_ms": cursor + dur,
                "speaker": "S1",
                "text": sent,
                "confidence": 0.92,
            })
            cursor += dur + 150

    full_text = transcript.strip() or " ".join(s["text"] for s in norm_segments)
    total_ms = norm_segments[-1]["end_ms"] if norm_segments else 0
    return {
        "ok": True,
        "filename": clean_name,
        "byte_size": byte_size,
        "language": language,
        "model": model,
        "text": full_text,
        "duration_ms": total_ms,
        "segment_count": len(norm_segments),
        "segments": norm_segments,
    }


def export_subtitles(segments: list[dict[str, Any]], *, fmt: str = "srt", include_speaker: bool = False) -> dict[str, Any]:
    """Export timestamped ASR segments into SRT, WebVTT, or plain text."""
    clean_fmt = fmt.strip().lower()
    if clean_fmt not in ALLOWED_SUBTITLE_FORMATS:
        raise ValueError(f"Unsupported subtitle format '{fmt}'. Allowed: {', '.join(ALLOWED_SUBTITLE_FORMATS)}")

    blocks: list[str] = []
    if clean_fmt == "vtt":
        blocks.append("WEBVTT")

    for idx, seg in enumerate(segments, start=1):
        start_ms = max(0, int(seg.get("start_ms", 0)))
        end_ms = max(start_ms + 100, int(seg.get("end_ms", start_ms + 1000)))
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        speaker = str(seg.get("speaker", "")).strip()
        line = f"[{speaker}] {text}" if include_speaker and speaker else text
        if clean_fmt == "srt":
            blocks.append(f"{idx}\n{format_timestamp(start_ms, style='srt')} --> {format_timestamp(end_ms, style='srt')}\n{line}")
        elif clean_fmt == "vtt":
            blocks.append(f"{format_timestamp(start_ms, style='vtt')} --> {format_timestamp(end_ms, style='vtt')}\n{line}")
        else:
            blocks.append(line)

    joiner = "\n\n" if clean_fmt in ("srt", "vtt") else "\n"
    return {
        "ok": True,
        "format": clean_fmt,
        "segment_count": len([s for s in segments if str(s.get("text", "")).strip()]),
        "content": joiner.join(blocks),
    }


def resolve_safe_workspace_path(
    target: str,
    workspace_root: Path | str,
    *,
    overwrite: bool = False,
    allowed_exts: tuple[str, ...] = ALLOWED_AUDIO_EXTS,
) -> dict[str, Any]:
    """Validate and resolve a workspace-bounded audio path (blocks traversal & symlinks)."""
    raw = (target or "").strip()
    if not raw or "\x00" in raw:
        return {"ok": False, "error": "invalid_empty_or_null_path"}
    if ".." in Path(raw).parts:
        return {"ok": False, "error": "path_traversal_blocked"}

    root = Path(workspace_root).resolve()
    candidate_input = Path(raw)
    joined = candidate_input if candidate_input.is_absolute() else (root / candidate_input)

    if joined.exists() and joined.is_symlink():
        return {"ok": False, "error": "symlink_target_blocked"}

    resolved = joined.resolve()
    try:
        rel = resolved.relative_to(root)
    except ValueError:
        return {"ok": False, "error": "outside_workspace_boundary"}

    if allowed_exts and resolved.suffix.lower() not in allowed_exts:
        return {"ok": False, "error": f"disallowed_extension:{resolved.suffix.lower()}"}

    final_path = resolved
    if not overwrite and final_path.exists():
        stem = final_path.stem
        suffix = final_path.suffix
        counter = 1
        while counter <= 999:
            alt = final_path.with_name(f"{stem}_{counter}{suffix}")
            if not alt.exists() and not alt.is_symlink():
                final_path = alt
                rel = final_path.relative_to(root)
                break
            counter += 1
        else:
            return {"ok": False, "error": "collision_limit_exceeded"}

    return {
        "ok": True,
        "workspace_root": str(root),
        "relative_path": rel.as_posix(),
        "resolved_path": str(final_path),
        "collision_renamed": final_path != resolved,
    }


class VoiceSlotQueue:
    """Thread-safe concurrency queue preventing duplicate concurrent writes to one path."""

    def __init__(self, max_concurrency: int = 3) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1.")
        self._lock = threading.Lock()
        self._max_concurrency = max_concurrency
        self._seq = 0
        self._active: dict[str, dict[str, Any]] = {}
        self._reserved_paths: set[str] = set()
        self._completed: list[dict[str, Any]] = []

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def acquire(self, output_key: str, *, kind: str = "tts") -> dict[str, Any]:
        """Acquire a concurrency slot and reserve output_key exclusively."""
        key = (output_key or "").strip()
        if not key:
            raise ValueError("output_key is required.")
        with self._lock:
            if key in self._reserved_paths:
                return {"ok": False, "error": "output_slot_busy", "output_key": key}
            if len(self._active) >= self._max_concurrency:
                return {"ok": False, "error": "queue_full", "active_slots": len(self._active), "max_concurrency": self._max_concurrency}
            self._seq += 1
            job_id = f"job-{self._seq:04d}"
            entry = {"job_id": job_id, "output_key": key, "kind": kind, "status": "running", "started_at": self._now_iso()}
            self._active[job_id] = entry
            self._reserved_paths.add(key)
            return {"ok": True, "job": dict(entry), "active_slots": len(self._active)}

    def release(self, job_id: str, *, status: str = "completed") -> dict[str, Any]:
        """Release a running job slot and free its reserved output path."""
        with self._lock:
            entry = self._active.pop(job_id, None)
            if entry is None:
                return {"ok": False, "error": "job_not_found"}
            self._reserved_paths.discard(entry["output_key"])
            entry["status"] = status
            entry["finished_at"] = self._now_iso()
            self._completed.append(entry)
            return {"ok": True, "job": dict(entry), "active_slots": len(self._active)}

    def status(self) -> dict[str, Any]:
        """Return current slot occupancy and recent completed count."""
        with self._lock:
            return {
                "ok": True,
                "max_concurrency": self._max_concurrency,
                "active_slots": len(self._active),
                "available_slots": self._max_concurrency - len(self._active),
                "active_jobs": [dict(v) for v in self._active.values()],
                "completed_count": len(self._completed),
            }


class VoiceSuiteEngine:
    """High-level facade combining voice catalog, TTS planner, ASR, subtitles & queue."""

    def __init__(self, *, max_concurrency: int = 3) -> None:
        self.queue = VoiceSlotQueue(max_concurrency=max_concurrency)

    def handle_queue(self, action: str, *, output_key: str = "", job_id: str = "", kind: str = "tts", status: str = "completed") -> dict[str, Any]:
        if action == "status":
            return self.queue.status()
        if action == "acquire":
            return self.queue.acquire(output_key, kind=kind)
        if action == "release":
            return self.queue.release(job_id, status=status)
        raise ValueError(f"Unsupported queue action '{action}'.")


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "voice_list_voices",
        "description": "List or filter the curated multilingual voice catalog by locale prefix or gender.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "locale": {"type": "string", "default": ""},
                "gender": {"type": "string", "default": ""},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "voice_plan_tts",
        "description": "Plan TTS synthesis with CJK/Latin sentence chunking, prosody bounds, and duration estimates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "voice_id": {"type": "string", "default": "zh-cn-warm-f"},
                "speed": {"type": "number", "minimum": 0.5, "maximum": 2.0, "default": 1.0},
                "pitch_semitones": {"type": "number", "minimum": -12, "maximum": 12, "default": 0.0},
                "volume_pct": {"type": "integer", "minimum": 10, "maximum": 200, "default": 100},
                "output_format": {"type": "string", "enum": ["mp3", "wav", "ogg", "flac"], "default": "mp3"},
                "max_chunk_chars": {"type": "integer", "minimum": 10, "maximum": 1000, "default": 220},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "voice_build_asr_envelope",
        "description": "Validate audio metadata (25 MB cap) and construct a normalized ASR transcription envelope.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string"},
                "byte_size": {"type": "integer", "minimum": 0},
                "transcript": {"type": "string", "default": ""},
                "segments": {"type": "array", "items": {"type": "object"}},
                "language": {"type": "string", "default": "zh"},
                "model": {"type": "string", "default": "asr-standard-v1"},
            },
            "required": ["filename", "byte_size"],
            "additionalProperties": False,
        },
    },
    {
        "name": "voice_export_subtitles",
        "description": "Export timestamped transcript segments to SRT, WebVTT, or plain text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "segments": {"type": "array", "items": {"type": "object"}},
                "format": {"type": "string", "enum": list(ALLOWED_SUBTITLE_FORMATS), "default": "srt"},
                "include_speaker": {"type": "boolean", "default": False},
            },
            "required": ["segments"],
            "additionalProperties": False,
        },
    },
    {
        "name": "voice_guard_path",
        "description": "Validate a workspace-bounded audio path against traversal, symlinks, and disallowed extensions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "workspace_root": {"type": "string", "default": "."},
                "overwrite": {"type": "boolean", "default": False},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "voice_manage_queue",
        "description": "Acquire, release, or inspect concurrency-safe voice synthesis/transcription output slots.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "acquire", "release"]},
                "output_key": {"type": "string", "default": ""},
                "job_id": {"type": "string", "default": ""},
                "kind": {"type": "string", "default": "tts"},
                "status": {"type": "string", "default": "completed"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
]

_DEFAULT_ENGINE = VoiceSuiteEngine()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the voice suite engine."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "voice_list_voices":
        return list_voices(locale=str(args.get("locale", "")), gender=str(args.get("gender", "")))
    if name == "voice_plan_tts":
        return plan_tts_synthesis(
            text=str(args.get("text", "")),
            voice_id=str(args.get("voice_id", "zh-cn-warm-f")),
            speed=float(args.get("speed", 1.0)),
            pitch_semitones=float(args.get("pitch_semitones", 0.0)),
            volume_pct=int(args.get("volume_pct", 100)),
            output_format=str(args.get("output_format", "mp3")),
            max_chunk_chars=int(args.get("max_chunk_chars", 220)),
        )
    if name == "voice_build_asr_envelope":
        segs = args.get("segments")
        return build_asr_envelope(
            filename=str(args.get("filename", "")),
            byte_size=int(args.get("byte_size", 0)),
            transcript=str(args.get("transcript", "")),
            segments=list(segs) if isinstance(segs, list) else None,
            language=str(args.get("language", "zh")),
            model=str(args.get("model", "asr-standard-v1")),
        )
    if name == "voice_export_subtitles":
        segs = args.get("segments")
        if not isinstance(segs, list):
            raise ValueError("segments must be a list.")
        return export_subtitles(
            segs,
            fmt=str(args.get("format", "srt")),
            include_speaker=bool(args.get("include_speaker", False)),
        )
    if name == "voice_guard_path":
        return resolve_safe_workspace_path(
            target=str(args.get("target", "")),
            workspace_root=str(args.get("workspace_root", ".")),
            overwrite=bool(args.get("overwrite", False)),
        )
    if name == "voice_manage_queue":
        return _DEFAULT_ENGINE.handle_queue(
            action=str(args.get("action", "status")),
            output_key=str(args.get("output_key", "")),
            job_id=str(args.get("job_id", "")),
            kind=str(args.get("kind", "tts")),
            status=str(args.get("status", "completed")),
        )
    raise ValueError(f"Unknown tool '{name}'.")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Voice Suite CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON")
    parser.add_argument("--tool", type=str, default="", help="Tool name to invoke")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0
    if not parsed.tool:
        parser.print_help(sys.stderr)
        return 2
    try:
        args_obj = json.loads(parsed.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"invalid_json_args: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2
    if not isinstance(args_obj, dict):
        print(json.dumps({"error": "args_must_be_json_object"}, ensure_ascii=False), file=sys.stderr)
        return 2
    try:
        result = handle_tool(parsed.tool, args_obj)
    except (KeyError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
