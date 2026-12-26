"""Local AI TTS protocol builder, safe launcher validator, and queue scheduler.

Pure Python 3.12 standard library implementation with zero network clients,
zero subprocess execution, natural EN/ZH sentence chunking, IndexTTS 2.5 and
GPT-SoVITS launcher profile builders, universal HTTP/JSONL payload helpers,
and deduplicated playback queue management.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urlsplit

PLUGIN_ID = "superai-local-tts"
PLUGIN_VERSION = "1.0.0"

MAX_FRAME_BYTES = 65_536
DEFAULT_SOFT_LIMIT = 55
DEFAULT_HARD_LIMIT = 70
SUPPORTED_LANGUAGES = ("auto", "zh", "en", "ja", "ko")

_UNSAFE_SHELL_CHARS = frozenset({";", "|", "&", "$", "`", ">", "<", "\n", "\r", "\x00"})
_MD_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_MD_INLINE_RE = re.compile(r"[`*_~]+")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+", re.MULTILINE)
_SENTENCE_END_RE = re.compile(r"([。！？；.!?;]+)")
_CLAUSE_SPLIT_RE = re.compile(r"([，、,:：])")
_LOOPBACK_HOSTS = frozenset({"localhost", "ip6-localhost"})

ENGINE_PROFILES: dict[str, dict[str, Any]] = {
    "indextts": {
        "id": "indextts",
        "label": "IndexTTS 2.5",
        "protocol": "jsonl_worker",
        "speed_field": "duration_factor",
        "speed_min": 0.50,
        "speed_max": 2.00,
        "speed_default": 1.00,
        "speed_semantics": "lower_is_faster",
        "requires_ref_audio": True,
        "requires_ref_text": False,
        "default_port": 8765,
        "default_entry": "indextts_worker.py",
    },
    "gptsovits": {
        "id": "gptsovits",
        "label": "GPT-SoVITS",
        "protocol": "http_json",
        "speed_field": "speed_factor",
        "speed_min": 0.60,
        "speed_max": 1.65,
        "speed_default": 1.00,
        "speed_semantics": "higher_is_faster",
        "requires_ref_audio": True,
        "requires_ref_text": True,
        "default_port": 9880,
        "default_entry": "api_v2.py",
    },
    "universal_http": {
        "id": "universal_http",
        "label": "Universal HTTP TTS",
        "protocol": "http_json",
        "speed_field": "speed",
        "speed_min": 0.50,
        "speed_max": 2.00,
        "speed_default": 1.00,
        "speed_semantics": "higher_is_faster",
        "requires_ref_audio": False,
        "requires_ref_text": False,
        "default_port": 8880,
        "default_entry": "/v1/audio/speech",
    },
    "jsonl_worker": {
        "id": "jsonl_worker",
        "label": "Custom JSONL Worker",
        "protocol": "jsonl_worker",
        "speed_field": "speed",
        "speed_min": 0.50,
        "speed_max": 2.00,
        "speed_default": 1.00,
        "speed_semantics": "higher_is_faster",
        "requires_ref_audio": False,
        "requires_ref_text": False,
        "default_port": 0,
        "default_entry": "worker.py",
    },
}


@dataclass
class QueueItem:
    job_id: str
    session_id: str
    message_id: str
    seq: int
    engine: str
    text: str
    mode: str = "auto"  # "auto" | "manual"
    status: str = "queued"  # queued | synthesizing | ready | playing | done | cancelled | failed
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clean_markdown(text: str) -> str:
    stripped = _MD_CODE_FENCE_RE.sub(" ", text)
    stripped = _MD_HEADING_RE.sub("", stripped)
    stripped = _MD_LIST_RE.sub("", stripped)
    stripped = _MD_INLINE_RE.sub("", stripped)
    return re.sub(r"\s+", " ", stripped).strip()


def _split_long_clause(chunk: str, soft_limit: int, hard_limit: int) -> list[str]:
    pieces: list[str] = []
    remaining = chunk.strip()
    while len(remaining) > hard_limit:
        cut = -1
        for sep in ("，", "、", ",", "：", ":", " "):
            pos = remaining.rfind(sep, 0, hard_limit)
            if pos >= soft_limit // 2:
                cut = max(cut, pos + (0 if sep == " " else 1))
        if cut <= 0:
            cut = hard_limit
        head = remaining[:cut].strip()
        if head:
            pieces.append(head)
        remaining = remaining[cut:].strip()
    if remaining:
        pieces.append(remaining)
    return pieces


def split_sentences(
    text: str,
    *,
    soft_limit: int = DEFAULT_SOFT_LIMIT,
    hard_limit: int = DEFAULT_HARD_LIMIT,
    clean_markdown: bool = True,
) -> dict[str, Any]:
    """Split text into natural streaming TTS sentences without merging short ones."""
    soft = max(16, int(soft_limit))
    hard = max(soft + 5, int(hard_limit))
    raw = str(text or "")
    prepared = _clean_markdown(raw) if clean_markdown else raw.strip()
    if not prepared:
        return {"ok": True, "count": 0, "soft_limit": soft, "hard_limit": hard, "avg_length": 0.0, "sentences": []}

    raw_lines = [line.strip() for line in prepared.splitlines() if line.strip()]
    sentences: list[str] = []
    for line in raw_lines:
        tokens = _SENTENCE_END_RE.split(line)
        buf = ""
        for token in tokens:
            if not token:
                continue
            if _SENTENCE_END_RE.fullmatch(token):
                buf = (buf + token).strip()
                if buf:
                    sentences.extend(_split_long_clause(buf, soft, hard))
                buf = ""
            else:
                if buf:
                    sentences.extend(_split_long_clause(buf, soft, hard))
                buf = token.strip()
        if buf:
            sentences.extend(_split_long_clause(buf, soft, hard))

    avg_len = round(sum(len(s) for s in sentences) / len(sentences), 1) if sentences else 0.0
    return {
        "ok": True,
        "count": len(sentences),
        "soft_limit": soft,
        "hard_limit": hard,
        "avg_length": avg_len,
        "sentences": [
            {"index": i, "text": s, "length": len(s), "within_soft": len(s) <= soft}
            for i, s in enumerate(sentences)
        ],
    }


def _is_safe_path_token(value: str) -> bool:
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        return False
    if any(ch in _UNSAFE_SHELL_CHARS for ch in value):
        return False
    parts = value.replace("\\", "/").split("/")
    return ".." not in parts


def _validate_endpoint(endpoint: str, allow_lan: bool) -> tuple[bool, str]:
    parsed = urlsplit(endpoint.strip())
    if parsed.scheme not in {"http", "https"}:
        return False, "Endpoint scheme must be http or https."
    if parsed.username or parsed.password:
        return False, "Credentials in endpoint URL are forbidden."
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "Endpoint host is missing."
    if host in _LOOPBACK_HOSTS:
        return True, "loopback"
    if host.endswith(".local") and allow_lan:
        return True, "lan_consented"
    return False, "Only localhost endpoints are allowed by default (enable allow_lan for .local hosts)."


def _clamp_speed(profile: dict[str, Any], raw_speed: Any) -> float:
    default = float(profile["speed_default"])
    try:
        val = float(raw_speed) if raw_speed is not None else default
    except (TypeError, ValueError):
        return default
    return round(max(float(profile["speed_min"]), min(float(profile["speed_max"]), val)), 2)


def build_tts_payload(
    *,
    engine: str,
    text: str,
    language: str = "auto",
    speed: float | None = None,
    voice_id: str = "default",
    ref_audio: str = "",
    ref_text: str = "",
    request_id: str = "req-1",
    audio_format: str = "wav",
) -> dict[str, Any]:
    """Construct a validated HTTP or JSONL synthesis request payload."""
    eng_key = str(engine or "").strip().lower()
    profile = ENGINE_PROFILES.get(eng_key)
    if profile is None:
        return {"ok": False, "error": f"Unknown engine '{engine}'. Choose from {list(ENGINE_PROFILES)}."}

    cleaned_text = str(text or "").strip()
    if not cleaned_text:
        return {"ok": False, "error": "text must be non-empty."}
    if len(cleaned_text) > 500:
        return {"ok": False, "error": "text exceeds 500 characters; call tts_split_sentences first."}

    lang = str(language or "auto").strip().lower()
    if lang not in SUPPORTED_LANGUAGES:
        return {"ok": False, "error": f"Unsupported language '{language}'."}

    if profile["requires_ref_audio"] and ref_audio and not _is_safe_path_token(ref_audio):
        return {"ok": False, "error": "ref_audio path failed safety validation."}

    warnings: list[str] = []
    if profile["requires_ref_audio"] and not ref_audio:
        warnings.append("Reference audio path is recommended for voice cloning on this engine.")
    if profile["requires_ref_text"] and ref_audio and not ref_text.strip():
        warnings.append("Reference transcript is required by some GPT-SoVITS versions.")

    speed_val = _clamp_speed(profile, speed)
    speed_field = profile["speed_field"]

    if eng_key == "indextts":
        body = {
            "id": request_id,
            "op": "synthesize",
            "text": cleaned_text,
            "language": lang,
            "voice_id": voice_id,
            "ref_audio": ref_audio,
            speed_field: speed_val,
            "format": audio_format,
        }
    elif eng_key == "gptsovits":
        body = {
            "text": cleaned_text,
            "text_lang": lang,
            "ref_audio_path": ref_audio,
            "prompt_text": ref_text.strip(),
            "prompt_lang": lang,
            speed_field: speed_val,
            "media_type": audio_format,
            "streaming_mode": False,
        }
    elif eng_key == "universal_http":
        body = {
            "model": "local-tts",
            "input": cleaned_text,
            "voice": voice_id,
            "language": lang,
            "response_format": audio_format,
            speed_field: speed_val,
        }
    else:
        body = {
            "id": request_id,
            "op": "synthesize",
            "text": cleaned_text,
            "voice_id": voice_id,
            "language": lang,
            speed_field: speed_val,
            "format": audio_format,
        }

    return {
        "ok": True,
        "plugin": PLUGIN_ID,
        "engine": eng_key,
        "protocol": profile["protocol"],
        "speed_field": speed_field,
        "speed_value": speed_val,
        "warnings": warnings,
        "payload": body,
    }


def encode_jsonl_frame(payload: dict[str, Any]) -> dict[str, Any]:
    """Encode a dict into a bounded JSONL line frame."""
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    size = len(line.encode("utf-8"))
    if size > MAX_FRAME_BYTES:
        return {"ok": False, "error": f"JSONL frame exceeds {MAX_FRAME_BYTES} byte limit ({size} bytes)."}
    return {"ok": True, "bytes": size, "frame": line}


def decode_jsonl_frame(raw_line: str) -> dict[str, Any]:
    """Decode and validate a single bounded JSONL response frame."""
    if not isinstance(raw_line, str) or not raw_line.strip():
        return {"ok": False, "error": "Empty JSONL frame."}
    if len(raw_line.encode("utf-8")) > MAX_FRAME_BYTES:
        return {"ok": False, "error": f"JSONL frame exceeds {MAX_FRAME_BYTES} byte limit."}
    try:
        data = json.loads(raw_line)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"Invalid JSONL frame: {exc}"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "JSONL frame must decode to a JSON object."}
    return {"ok": True, "data": data}


def build_launcher_spec(
    *,
    engine: str,
    project_dir: str,
    python_bin: str = "python",
    ref_audio: str = "",
    ref_text: str = "",
    port: int | None = None,
    endpoint: str = "",
    allow_lan: bool = False,
) -> dict[str, Any]:
    """Validate local TTS launcher paths and construct a safe argv spec (no exec)."""
    eng_key = str(engine or "").strip().lower()
    profile = ENGINE_PROFILES.get(eng_key)
    if profile is None:
        return {"ok": False, "error": f"Unknown engine '{engine}'."}

    if not _is_safe_path_token(project_dir):
        return {"ok": False, "error": "project_dir failed path safety validation."}
    if not _is_safe_path_token(python_bin):
        return {"ok": False, "error": "python_bin failed safety validation."}
    if ref_audio and not _is_safe_path_token(ref_audio):
        return {"ok": False, "error": "ref_audio failed path safety validation."}

    resolved_port = int(port) if port is not None else int(profile["default_port"])
    if resolved_port != 0 and not (1024 <= resolved_port <= 65535):
        return {"ok": False, "error": "port must be 0 (stdio) or between 1024 and 65535."}

    endpoint_status = "stdio_only"
    if endpoint:
        valid_ep, ep_msg = _validate_endpoint(endpoint, allow_lan=allow_lan)
        if not valid_ep:
            return {"ok": False, "error": ep_msg}
        endpoint_status = ep_msg

    entry = profile["default_entry"]
    if eng_key == "indextts":
        argv = [python_bin, f"{project_dir.rstrip('/\\\\')}/{entry}", "--stdio"]
        if ref_audio:
            argv.extend(["--ref-audio", ref_audio])
    elif eng_key == "gptsovits":
        argv = [
            python_bin,
            f"{project_dir.rstrip('/\\\\')}/{entry}",
            "-a",
            "localhost",
            "-p",
            str(resolved_port),
        ]
        if ref_audio:
            argv.extend(["--ref-audio", ref_audio])
        if ref_text.strip():
            argv.extend(["--prompt-text", ref_text.strip()])
    elif eng_key == "universal_http":
        argv = []
        if not endpoint:
            endpoint = f"http://localhost:{resolved_port}{entry}"
            endpoint_status = "loopback"
    else:
        argv = [python_bin, f"{project_dir.rstrip('/\\\\')}/{entry}"]

    return {
        "ok": True,
        "plugin": PLUGIN_ID,
        "engine": eng_key,
        "protocol": profile["protocol"],
        "project_dir": project_dir,
        "port": resolved_port,
        "endpoint": endpoint,
        "endpoint_policy": endpoint_status,
        "argv": argv,
        "dry_run_only": True,
    }


class SynthesisQueue:
    """Deduplicated streaming synthesis queue with pause/resume and auto-cancel."""

    def __init__(self, state_path: Path | None = None) -> None:
        self.state_path = state_path
        self.paused = False
        self.items: list[QueueItem] = []
        self._seen_keys: set[str] = set()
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
        self.paused = bool(raw.get("paused", False))
        seen = raw.get("seen_keys", [])
        if isinstance(seen, list):
            self._seen_keys = {str(x) for x in seen if isinstance(x, str)}
        items = raw.get("items", [])
        if isinstance(items, list):
            self.items = [
                QueueItem(
                    job_id=str(it["job_id"]),
                    session_id=str(it["session_id"]),
                    message_id=str(it["message_id"]),
                    seq=int(it["seq"]),
                    engine=str(it["engine"]),
                    text=str(it["text"]),
                    mode=str(it.get("mode", "auto")),
                    status=str(it.get("status", "queued")),
                    error=str(it.get("error", "")),
                )
                for it in items
                if isinstance(it, dict) and "job_id" in it
            ]

    def _save(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "1.0",
            "updated_at": _utc_now_iso(),
            "paused": self.paused,
            "seen_keys": sorted(self._seen_keys),
            "items": [item.to_dict() for item in self.items],
        }
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)

    def enqueue(
        self,
        *,
        session_id: str,
        message_id: str,
        seq: int,
        engine: str,
        text: str,
        mode: str = "auto",
    ) -> dict[str, Any]:
        dedup_key = f"{session_id}:{message_id}:{seq}"
        if dedup_key in self._seen_keys:
            return {"ok": True, "deduplicated": True, "dedup_key": dedup_key, **self.snapshot()}
        job_id = f"job-{len(self.items) + 1:04d}"
        norm_mode = "manual" if str(mode).lower() == "manual" else "auto"
        item = QueueItem(
            job_id=job_id,
            session_id=session_id,
            message_id=message_id,
            seq=int(seq),
            engine=engine,
            text=text,
            mode=norm_mode,
        )
        self._seen_keys.add(dedup_key)
        self.items.append(item)
        self._save()
        return {"ok": True, "deduplicated": False, "job": item.to_dict(), **self.snapshot()}

    def advance(self) -> dict[str, Any]:
        if self.paused:
            return {"ok": True, "paused": True, "advanced": None, **self.snapshot()}
        for item in self.items:
            if item.status == "playing":
                item.status = "done"
                break
        next_job: QueueItem | None = None
        for item in self.items:
            if item.status in {"queued", "synthesizing", "ready"}:
                item.status = "playing"
                next_job = item
                break
        self._save()
        return {"ok": True, "advanced": next_job.to_dict() if next_job else None, **self.snapshot()}

    def cancel(self, *, auto_only: bool = False) -> dict[str, Any]:
        cancelled = 0
        for item in self.items:
            if item.status in {"queued", "synthesizing", "ready", "playing"}:
                if auto_only and item.mode == "manual":
                    continue
                item.status = "cancelled"
                cancelled += 1
        self._save()
        return {"ok": True, "cancelled_count": cancelled, **self.snapshot()}

    def set_paused(self, paused: bool) -> dict[str, Any]:
        self.paused = bool(paused)
        self._save()
        return {"ok": True, "paused": self.paused, **self.snapshot()}

    def snapshot(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for item in self.items:
            counts[item.status] = counts.get(item.status, 0) + 1
        return {
            "paused": self.paused,
            "total": len(self.items),
            "counts": counts,
            "items": [item.to_dict() for item in self.items],
        }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "tts_list_profiles",
        "description": "List built-in local TTS engine profiles, speed ranges, and protocol metadata.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tts_split_sentences",
        "description": "Split assistant reply text into natural streaming TTS sentences with soft/hard char limits.",
        "inputSchema": {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "soft_limit": {"type": "integer", "default": DEFAULT_SOFT_LIMIT},
                "hard_limit": {"type": "integer", "default": DEFAULT_HARD_LIMIT},
                "clean_markdown": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "tts_build_payload",
        "description": "Build a validated HTTP or JSONL synthesis request payload for a local TTS engine.",
        "inputSchema": {
            "type": "object",
            "required": ["engine", "text"],
            "properties": {
                "engine": {"type": "string", "enum": list(ENGINE_PROFILES)},
                "text": {"type": "string"},
                "language": {"type": "string", "default": "auto"},
                "speed": {"type": "number"},
                "voice_id": {"type": "string", "default": "default"},
                "ref_audio": {"type": "string", "default": ""},
                "ref_text": {"type": "string", "default": ""},
                "request_id": {"type": "string", "default": "req-1"},
                "audio_format": {"type": "string", "default": "wav"},
            },
        },
    },
    {
        "name": "tts_build_launcher_spec",
        "description": "Validate paths and endpoints and build a safe argv launcher profile without running binaries.",
        "inputSchema": {
            "type": "object",
            "required": ["engine", "project_dir"],
            "properties": {
                "engine": {"type": "string", "enum": list(ENGINE_PROFILES)},
                "project_dir": {"type": "string"},
                "python_bin": {"type": "string", "default": "python"},
                "ref_audio": {"type": "string", "default": ""},
                "ref_text": {"type": "string", "default": ""},
                "port": {"type": "integer"},
                "endpoint": {"type": "string", "default": ""},
                "allow_lan": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "tts_queue_manage",
        "description": "Enqueue, pause, resume, advance, cancel, or inspect the deduplicated synthesis playback queue.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["enqueue", "advance", "pause", "resume", "cancel", "cancel_auto", "status"],
                },
                "state_path": {"type": "string"},
                "session_id": {"type": "string", "default": "default"},
                "message_id": {"type": "string", "default": "msg-1"},
                "seq": {"type": "integer", "default": 0},
                "engine": {"type": "string", "default": "indextts"},
                "text": {"type": "string", "default": ""},
                "mode": {"type": "string", "enum": ["auto", "manual"], "default": "auto"},
            },
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "tts_list_profiles":
        return {"ok": True, "plugin": PLUGIN_ID, "profiles": list(ENGINE_PROFILES.values())}
    if name == "tts_split_sentences":
        return split_sentences(
            str(args.get("text", "")),
            soft_limit=int(args.get("soft_limit", DEFAULT_SOFT_LIMIT)),
            hard_limit=int(args.get("hard_limit", DEFAULT_HARD_LIMIT)),
            clean_markdown=bool(args.get("clean_markdown", True)),
        )
    if name == "tts_build_payload":
        return build_tts_payload(
            engine=str(args.get("engine", "")),
            text=str(args.get("text", "")),
            language=str(args.get("language", "auto")),
            speed=args.get("speed"),
            voice_id=str(args.get("voice_id", "default")),
            ref_audio=str(args.get("ref_audio", "")),
            ref_text=str(args.get("ref_text", "")),
            request_id=str(args.get("request_id", "req-1")),
            audio_format=str(args.get("audio_format", "wav")),
        )
    if name == "tts_build_launcher_spec":
        return build_launcher_spec(
            engine=str(args.get("engine", "")),
            project_dir=str(args.get("project_dir", "")),
            python_bin=str(args.get("python_bin", "python")),
            ref_audio=str(args.get("ref_audio", "")),
            ref_text=str(args.get("ref_text", "")),
            port=int(args["port"]) if args.get("port") is not None else None,
            endpoint=str(args.get("endpoint", "")),
            allow_lan=bool(args.get("allow_lan", False)),
        )
    if name == "tts_queue_manage":
        action = str(args.get("action", "")).lower()
        state_raw = args.get("state_path")
        queue = SynthesisQueue(Path(state_raw) if isinstance(state_raw, str) and state_raw else None)
        if action == "enqueue":
            return queue.enqueue(
                session_id=str(args.get("session_id", "default")),
                message_id=str(args.get("message_id", "msg-1")),
                seq=int(args.get("seq", 0)),
                engine=str(args.get("engine", "indextts")),
                text=str(args.get("text", "")),
                mode=str(args.get("mode", "auto")),
            )
        if action == "advance":
            return queue.advance()
        if action == "pause":
            return queue.set_paused(True)
        if action == "resume":
            return queue.set_paused(False)
        if action == "cancel":
            return queue.cancel(auto_only=False)
        if action == "cancel_auto":
            return queue.cancel(auto_only=True)
        if action == "status":
            return {"ok": True, **queue.snapshot()}
        return {"ok": False, "error": f"Unknown queue action: {action}"}
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Local TTS CLI")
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
