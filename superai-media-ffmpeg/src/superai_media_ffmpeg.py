"""Pure Python 3.12 stdlib FFmpeg-compatible media pipeline planner.

Zero external dependencies, zero subprocess execution, zero network access.
Builds validated, injection-safe argv arrays, filtergraphs, timecode conversions,
contact-sheet (storyboard) sampling plans, and dry-run multi-step job manifests.
"""

from __future__ import annotations

import argparse
import json
import math
import posixpath
import re
import sys
from typing import Any

PLUGIN_ID = "superai-media-ffmpeg"
PLUGIN_VERSION = "1.0.0"

MAX_DURATION_SECONDS = 86400.0
ALLOWED_EXECUTABLES = frozenset({"ffmpeg", "ffprobe"})
UNSAFE_PROTOCOL_PREFIXES = ("http:", "https:", "ftp:", "tcp:", "udp:", "rtmp:", "file:", "pipe:", "subfile:")
CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
SHELL_META_RE = re.compile(r"[;`$&|><]")
SCALE_SPEC_RE = re.compile(r"^(?:-?[1-9][0-9]*|iw\*[0-9.]+):(?:-?[1-9][0-9]*|ih\*[0-9.]+)$")
BITRATE_RE = re.compile(r"^[1-9][0-9]{0,6}[kKmM]?$")

ENCODE_PRESETS: dict[str, dict[str, Any]] = {
    "bilibili-1080p": {
        "description": "1080p H.264 balanced streaming preset",
        "crf": 20,
        "maxrate": "6000k",
        "bufsize": "12000k",
        "audio_bitrate": "192k",
    },
    "bilibili-4k": {
        "description": "4K H.264 high-bitrate preset",
        "crf": 18,
        "maxrate": "20000k",
        "bufsize": "40000k",
        "audio_bitrate": "256k",
    },
    "vertical-1080p": {
        "description": "9:16 portrait 1080x1920 letterboxed preset",
        "crf": 20,
        "maxrate": "6000k",
        "bufsize": "12000k",
        "audio_bitrate": "192k",
        "vf": "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1",
    },
    "web-720p": {
        "description": "Compact 720p progressive web delivery preset",
        "crf": 23,
        "maxrate": "2800k",
        "bufsize": "5600k",
        "audio_bitrate": "128k",
        "vf": "scale=-2:720",
    },
    "podcast-audio": {
        "description": "Audio-only AAC 128k mono/stereo speech preset",
        "audio_only": True,
        "audio_codec": "aac",
        "audio_bitrate": "128k",
        "sample_rate": 44100,
    },
    "archive-hevc": {
        "description": "High-efficiency archival HEVC preset",
        "video_codec": "libx265",
        "crf": 22,
        "maxrate": "8000k",
        "bufsize": "16000k",
        "audio_bitrate": "192k",
    },
}

SUPPORTED_OPERATIONS = (
    "probe",
    "trim",
    "concat",
    "transcode",
    "subtitle_burn",
    "extract",
    "gif",
    "adjust",
    "contact_sheet",
)


def _overwrite_flag(overwrite: bool) -> str:
    return "-y" if overwrite else "-n"


def format_seconds(seconds: float, decimals: int = 3) -> str:
    """Format non-negative seconds as fixed-decimal string."""
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"Seconds must be finite and >= 0, got {seconds!r}")
    return f"{seconds:.{decimals}f}"


def format_timecode(seconds: float) -> str:
    """Format non-negative seconds as HH:MM:SS.mmm."""
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"Seconds must be finite and >= 0, got {seconds!r}")
    total_ms = int(round(seconds * 1000.0))
    ms = total_ms % 1000
    total_sec = total_ms // 1000
    sec = total_sec % 60
    total_min = total_sec // 60
    minute = total_min % 60
    hour = total_min // 60
    return f"{hour:02d}:{minute:02d}:{sec:02d}.{ms:03d}"


def parse_timecode(value: str | int | float) -> float:
    """Parse non-negative seconds, MM:SS(.mmm), or HH:MM:SS(.mmm) into float seconds."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid timecode")
    if isinstance(value, (int, float)):
        num = float(value)
        if not math.isfinite(num) or num < 0 or num > MAX_DURATION_SECONDS:
            raise ValueError(f"Numeric timecode out of bounds: {value!r}")
        return num
    if not isinstance(value, str):
        raise ValueError(f"Unsupported timecode type: {type(value).__name__}")

    raw = value.strip()
    if not raw:
        raise ValueError("Timecode string cannot be empty")
    if raw.startswith("-"):
        raise ValueError(f"Negative timecode rejected: {raw!r}")

    if ":" not in raw:
        try:
            num = float(raw)
        except ValueError as exc:
            raise ValueError(f"Invalid numeric timecode: {raw!r}") from exc
        if not math.isfinite(num) or num < 0 or num > MAX_DURATION_SECONDS:
            raise ValueError(f"Numeric timecode out of bounds: {raw!r}")
        return num

    parts = raw.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"Timecode must be MM:SS(.mmm) or HH:MM:SS(.mmm), got {raw!r}")

    try:
        if len(parts) == 2:
            hours = 0
            minutes_s, sec_s = parts
        else:
            hours_s, minutes_s, sec_s = parts
            if not re.fullmatch(r"\d{1,3}", hours_s):
                raise ValueError(f"Invalid hours component in {raw!r}")
            hours = int(hours_s)
        if not re.fullmatch(r"\d{1,2}", minutes_s):
            raise ValueError(f"Invalid minutes component in {raw!r}")
        if not re.fullmatch(r"\d{1,2}(?:\.\d{1,6})?", sec_s):
            raise ValueError(f"Invalid seconds component in {raw!r}")
        minutes = int(minutes_s)
        secs = float(sec_s)
    except ValueError as exc:
        raise ValueError(f"Malformed timecode {raw!r}: {exc}") from exc

    if minutes >= 60 or secs >= 60.0:
        raise ValueError(f"Minutes and seconds must be < 60 in {raw!r}")
    total = hours * 3600.0 + minutes * 60.0 + secs
    if total > MAX_DURATION_SECONDS:
        raise ValueError(f"Timecode exceeds maximum supported duration ({MAX_DURATION_SECONDS}s): {raw!r}")
    return total


def sanitize_filename(name: str, max_len: int = 120) -> str:
    """Clean a base filename to remove unsafe or control characters."""
    if not isinstance(name, str):
        return "output"
    cleaned = CONTROL_CHAR_RE.sub("_", name.strip())
    cleaned = re.sub(r'[<>:"/\\|?*]', "_", cleaned)
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = cleaned.lstrip(".-")
    cleaned = cleaned[:max_len].rstrip(".")
    return cleaned if cleaned else "output"


def sanitize_media_path(path: str, *, allow_pattern: bool = False) -> str:
    """Validate and normalize a local media path against traversal and option injection."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("Media path must be a non-empty string")
    raw = path.strip()
    if CONTROL_CHAR_RE.search(raw):
        raise ValueError(f"Control characters rejected in media path: {raw!r}")
    if SHELL_META_RE.search(raw):
        raise ValueError(f"Unsafe shell metacharacters rejected in media path: {raw!r}")
    if raw.startswith("-"):
        raise ValueError(f"Option-like path starting with '-' rejected: {raw!r}")

    lower = raw.lower()
    if any(lower.startswith(prefix) for prefix in UNSAFE_PROTOCOL_PREFIXES):
        raise ValueError(f"Remote or stream protocol rejected; local paths only: {raw!r}")

    normalized = raw.replace("\\", "/")
    segments = [seg for seg in normalized.split("/") if seg]
    if ".." in segments:
        raise ValueError(f"Parent directory traversal ('..') rejected: {raw!r}")

    if not allow_pattern and "%" in raw:
        raise ValueError(f"Percent format placeholder not allowed for single-file path: {raw!r}")

    # Preserve simple relative paths cleanly without introducing traversal
    clean = posixpath.normpath(normalized)
    if clean in ("", ".", "..") or clean.startswith("../"):
        raise ValueError(f"Invalid normalized media path: {raw!r}")
    return clean


def escape_filter_path(path: str) -> str:
    """Escape a sanitized path for safe embedding inside filtergraph options."""
    safe = sanitize_media_path(path)
    return safe.replace("\\", "/").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")


def validate_option_value(value: str, label: str = "option") -> str:
    """Ensure a string option value cannot inject flags or control sequences."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    raw = value.strip()
    if CONTROL_CHAR_RE.search(raw) or SHELL_META_RE.search(raw):
        raise ValueError(f"Unsafe characters rejected in {label}: {raw!r}")
    if raw.startswith("-"):
        raise ValueError(f"Leading '-' rejected in {label}: {raw!r}")
    return raw


def _canonical_key(path: str) -> str:
    return posixpath.normpath(path.replace("\\", "/")).lower()


def validate_output_not_source(inputs: list[str], output: str) -> None:
    """Reject output paths that collide with any input source path."""
    out_key = _canonical_key(output)
    for src in inputs:
        if _canonical_key(src) == out_key:
            raise ValueError(f"Output path collides with input source ({src}); refusing to overwrite source.")


def validate_frame_pattern(pattern: str) -> dict[str, Any]:
    """Validate an image-sequence pattern containing exactly one %d or %0Nd marker."""
    safe = sanitize_media_path(pattern, allow_pattern=True)
    dirname, filename = posixpath.split(safe)
    if "%" in dirname:
        raise ValueError("Sequence placeholder (%) is only allowed in the filename, not directory segments.")

    count = 0
    pad_width = 1
    regex_parts = ["^"]
    idx = 0
    while idx < len(filename):
        ch = filename[idx]
        if ch != "%":
            regex_parts.append(re.escape(ch))
            idx += 1
            continue
        if idx + 1 < len(filename) and filename[idx + 1] == "%":
            regex_parts.append("%")
            idx += 2
            continue
        match = re.match(r"^%(?:0([1-9][0-9]?))?d", filename[idx:])
        if not match:
            raise ValueError("Frame pattern supports only %d or %0Nd (e.g. %03d); escape literal '%' as '%%'.")
        count += 1
        pad_width = int(match.group(1)) if match.group(1) else 1
        regex_parts.append(rf"[0-9]{{{pad_width},}}")
        idx += len(match.group(0))

    if count != 1:
        raise ValueError("Frame sequence filename must contain exactly one %d or %0Nd placeholder.")

    samples = []
    for num in (1, 2, 3):
        formatted_num = str(num).zfill(pad_width)
        sample_name = re.sub(r"%(?:0[1-9][0-9]?)?d", formatted_num, filename, count=1).replace("%%", "%")
        samples.append(posixpath.join(dirname, sample_name) if dirname else sample_name)

    return {
        "pattern": safe,
        "directory": dirname,
        "filename_regex": "".join(regex_parts) + "$",
        "pad_width": pad_width,
        "sample_outputs": samples,
    }


def _check_positive_int(value: Any, name: str, minimum: int, maximum: int, default: int | None = None) -> int:
    if value is None:
        if default is None:
            raise ValueError(f"{name} is required")
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or value > maximum:
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}, got {value!r}")
    return value


def _check_positive_float(value: Any, name: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {value!r}")
    num = float(value)
    if not math.isfinite(num) or num < minimum or num > maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}, got {value!r}")
    return num


def _check_bin(name: str, default: str) -> str:
    candidate = (name or default).strip()
    if candidate not in ALLOWED_EXECUTABLES:
        raise ValueError(f"Unsupported binary '{candidate}'. Allowed: {sorted(ALLOWED_EXECUTABLES)}")
    return candidate


def compile_atempo_chain(speed: float) -> str:
    """Build a valid cascaded atempo filter chain for any positive speed factor."""
    spd = _check_positive_float(speed, "speed", 0.0625, 1000.0)
    parts: list[str] = []
    remaining = spd
    while remaining < 0.5:
        parts.append("atempo=0.5")
        remaining /= 0.5
    while remaining > 100.0:
        parts.append("atempo=100")
        remaining /= 100.0
    final_val = round(remaining, 4)
    # Strip trailing zeros cleanly
    final_str = f"{final_val:g}"
    parts.append(f"atempo={final_str}")
    return ",".join(parts)


def compile_rotate_filter(degrees: int) -> str:
    """Convert clockwise rotation degrees (0, 90, 180, 270) into a filter expression."""
    if degrees not in (0, 90, 180, 270):
        raise ValueError(f"Rotation must be one of 0, 90, 180, 270; got {degrees!r}")
    if degrees == 90:
        return "transpose=1"
    if degrees == 270:
        return "transpose=2"
    if degrees == 180:
        return "hflip,vflip"
    return ""


def compile_filtergraph(operations: list[dict[str, Any]]) -> dict[str, Any]:
    """Compile structured video/audio operations into validated -vf and -af filter strings."""
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations must be a non-empty list of filter step objects")

    vf: list[str] = []
    af: list[str] = []
    applied: list[dict[str, Any]] = []

    for idx, step in enumerate(operations):
        if not isinstance(step, dict) or "type" not in step:
            raise ValueError(f"Filter step #{idx} must be an object containing 'type'")
        ftype = str(step["type"]).strip().lower()

        if ftype == "scale":
            width = _check_positive_int(step.get("width"), "scale.width", -2, 16384)
            height = _check_positive_int(step.get("height"), "scale.height", -2, 16384)
            if width == 0 or height == 0:
                raise ValueError("scale dimensions cannot be 0")
            expr = f"scale={width}:{height}"
            if step.get("keep_aspect"):
                expr += ":force_original_aspect_ratio=decrease"
            if step.get("divisible_by_2"):
                expr += ":force_divisible_by=2"
            vf.append(expr)
        elif ftype == "pad":
            width = _check_positive_int(step.get("width"), "pad.width", 2, 16384)
            height = _check_positive_int(step.get("height"), "pad.height", 2, 16384)
            color = validate_option_value(str(step.get("color", "black")), "pad.color")
            vf.append(f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={color}")
        elif ftype == "fps":
            fps_val = _check_positive_float(step.get("value"), "fps.value", 0.1, 240.0)
            vf.append(f"fps={fps_val:g}")
        elif ftype == "crop":
            w = _check_positive_int(step.get("width"), "crop.width", 2, 16384)
            h = _check_positive_int(step.get("height"), "crop.height", 2, 16384)
            x = _check_positive_int(step.get("x", 0), "crop.x", 0, 16384, default=0)
            y = _check_positive_int(step.get("y", 0), "crop.y", 0, 16384, default=0)
            vf.append(f"crop={w}:{h}:{x}:{y}")
        elif ftype == "rotate":
            deg = _check_positive_int(step.get("degrees"), "rotate.degrees", 0, 270)
            expr = compile_rotate_filter(deg)
            if expr:
                vf.append(expr)
        elif ftype == "speed":
            spd = _check_positive_float(step.get("factor"), "speed.factor", 0.0625, 1000.0)
            vf.append(f"setpts=PTS/{spd:g}")
            if step.get("include_audio", True):
                af.append(compile_atempo_chain(spd))
        elif ftype == "volume":
            gain = _check_positive_float(step.get("gain"), "volume.gain", 0.0, 20.0)
            af.append(f"volume={gain:g}")
        elif ftype == "setsar":
            sar = _check_positive_int(step.get("ratio", 1), "setsar.ratio", 1, 16, default=1)
            vf.append(f"setsar={sar}")
        elif ftype == "format":
            pix_fmt = validate_option_value(str(step.get("pix_fmt", "yuv420p")), "format.pix_fmt")
            if not re.fullmatch(r"[a-z0-9_]+", pix_fmt):
                raise ValueError(f"Invalid pixel format: {pix_fmt!r}")
            vf.append(f"format={pix_fmt}")
        elif ftype == "subtitles":
            escaped = escape_filter_path(str(step.get("path", "")))
            vf.append(f"subtitles='{escaped}'")
        elif ftype == "tile":
            cols = _check_positive_int(step.get("columns"), "tile.columns", 1, 12)
            rows = _check_positive_int(step.get("rows"), "tile.rows", 1, 12)
            padding = _check_positive_int(step.get("padding", 8), "tile.padding", 0, 64, default=8)
            margin = _check_positive_int(step.get("margin", 8), "tile.margin", 0, 64, default=8)
            vf.append(f"tile={cols}x{rows}:padding={padding}:margin={margin}:color=black")
        else:
            raise ValueError(f"Unsupported filter type: {ftype!r}")

        applied.append({"index": idx, "type": ftype})

    return {
        "video_filter": ",".join(vf),
        "audio_filter": ",".join(af),
        "video_steps": vf,
        "audio_steps": af,
        "applied_count": len(applied),
        "applied": applied,
    }


def _concat_list_content(inputs: list[str]) -> str:
    lines = []
    for path in inputs:
        safe = sanitize_media_path(path).replace("'", "'\\''")
        lines.append(f"file '{safe}'")
    return "\n".join(lines) + "\n"


def build_probe_argv(input_path: str, ffprobe_bin: str = "ffprobe") -> list[str]:
    """Build a safe read-only ffprobe inspection argv."""
    exe = _check_bin(ffprobe_bin, "ffprobe")
    inp = sanitize_media_path(input_path)
    return [exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", inp]


def plan_contact_sheet(spec: dict[str, Any], ffmpeg_bin: str = "ffmpeg") -> dict[str, Any]:
    """Plan a bounded timestamped storyboard contact sheet without executing binaries."""
    exe = _check_bin(ffmpeg_bin, "ffmpeg")
    inp = sanitize_media_path(str(spec.get("input", "")))
    duration = _check_positive_float(spec.get("duration"), "duration", 0.01, MAX_DURATION_SECONDS)
    count = _check_positive_int(spec.get("count", 12), "count", 2, 36, default=12)
    columns = min(count, _check_positive_int(spec.get("columns", 4), "columns", 1, 6, default=4))
    cell_width = _check_positive_int(spec.get("width", 320), "width", 160, 640, default=320)
    cell_height = int(round(cell_width * 9 / 16))
    rows = int(math.ceil(count / columns))
    padding = _check_positive_int(spec.get("padding", 8), "padding", 0, 32, default=8)
    margin = _check_positive_int(spec.get("margin", 8), "margin", 0, 32, default=8)
    overwrite = bool(spec.get("overwrite", False))

    base_name = sanitize_filename(posixpath.splitext(posixpath.basename(inp))[0])
    parent_dir = posixpath.dirname(inp)
    default_out = posixpath.join(parent_dir, f"{base_name}-storyboard.png") if parent_dir else f"{base_name}-storyboard.png"
    output = sanitize_media_path(str(spec.get("output") or default_out))
    if not output.lower().endswith(".png"):
        raise ValueError("Contact sheet output must use a .png extension.")
    validate_output_not_source([inp], output)

    start = parse_timecode(spec.get("start", 0))
    end = parse_timecode(spec.get("end", duration))
    if start >= end or end > duration:
        raise ValueError(f"Sampling window must satisfy 0 <= start < end <= duration ({duration}s).")

    fps_hint = spec.get("fps")
    if fps_hint is not None:
        fps_val = _check_positive_float(fps_hint, "fps", 0.1, 240.0)
        last_frame = max(0.0, duration - (1.0 / fps_val))
    else:
        last_frame = duration
    if start > last_frame:
        raise ValueError("Sampling start is too close to the end of the video to extract a frame.")

    frames: list[dict[str, Any]] = []
    cell_filter = (
        f"scale={cell_width}:{cell_height}:force_original_aspect_ratio=decrease,"
        f"pad={cell_width}:{cell_height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    )
    sample_steps: list[dict[str, Any]] = []
    for i in range(count):
        target_sec = min(last_frame, start + (end - start) * i / count)
        # Floor to microsecond precision to avoid overshooting short videos
        floored_sec = math.floor(target_sec * 1_000_000.0) / 1_000_000.0
        frame_out = f"scratch/frame-{i + 1:03d}.png"
        frames.append(
            {
                "index": i + 1,
                "row": (i // columns) + 1,
                "column": (i % columns) + 1,
                "seconds": floored_sec,
                "timecode": format_timecode(floored_sec),
                "scratch_file": frame_out,
            }
        )
        sample_steps.append(
            {
                "step": f"sample_{i + 1:03d}",
                "argv": [
                    exe,
                    "-nostdin",
                    "-v",
                    "error",
                    "-n",
                    "-ss",
                    f"{floored_sec:.6f}",
                    "-i",
                    inp,
                    "-map",
                    "0:v:0",
                    "-frames:v",
                    "1",
                    "-an",
                    "-vf",
                    cell_filter,
                    "-update",
                    "1",
                    frame_out,
                ],
            }
        )

    tile_filter = f"tile={columns}x{rows}:nb_frames={count}:padding={padding}:margin={margin}:color=black"
    assemble_argv = [
        exe,
        "-nostdin",
        "-v",
        "error",
        _overwrite_flag(overwrite),
        "-framerate",
        "1",
        "-start_number",
        "1",
        "-i",
        "scratch/frame-%03d.png",
        "-vf",
        tile_filter,
        "-frames:v",
        "1",
        "-update",
        "1",
        output,
    ]

    canvas_w = columns * cell_width + (columns - 1) * padding + 2 * margin
    canvas_h = rows * cell_height + (rows - 1) * padding + 2 * margin
    return {
        "operation": "contact_sheet",
        "dry_run": True,
        "input": inp,
        "output": output,
        "count": count,
        "columns": columns,
        "rows": rows,
        "cell_width": cell_width,
        "cell_height": cell_height,
        "canvas_width": canvas_w,
        "canvas_height": canvas_h,
        "start": start,
        "end": end,
        "duration_seconds": duration,
        "timestamp_kind": "requested-seek-time",
        "frames": frames,
        "sample_steps": sample_steps,
        "assemble_argv": assemble_argv,
        "audit": validate_argv(assemble_argv),
    }


def validate_argv(argv: list[str]) -> dict[str, Any]:
    """Audit an argv list for injection risks, option misuse, or unsafe protocols."""
    issues: list[dict[str, str]] = []
    if not isinstance(argv, list) or not argv:
        return {"safe": False, "issues": [{"code": "EMPTY_ARGV", "detail": "argv must be a non-empty list"}]}

    exe = str(argv[0])
    if exe not in ALLOWED_EXECUTABLES:
        issues.append({"code": "DISALLOWED_BIN", "detail": f"Executable '{exe}' is not in allowlist."})

    for idx, raw_token in enumerate(argv):
        if not isinstance(raw_token, str):
            issues.append({"code": "NON_STRING_TOKEN", "detail": f"Token #{idx} is not a string."})
            continue
        if CONTROL_CHAR_RE.search(raw_token):
            issues.append({"code": "CONTROL_CHAR", "detail": f"Token #{idx} contains control characters."})
        # Filter expressions legitimately use ';' inside -filter_complex
        is_filter_arg = idx > 0 and argv[idx - 1] in ("-filter_complex", "-vf", "-af")
        if not is_filter_arg and SHELL_META_RE.search(raw_token):
            issues.append({"code": "SHELL_META", "detail": f"Token #{idx} contains shell metacharacter."})
        if is_filter_arg and re.search(r"[`$|><]", raw_token):
            issues.append({"code": "FILTER_META", "detail": f"Filter token #{idx} contains unsafe shell char."})
        if idx > 0 and argv[idx - 1] == "-i":
            lower = raw_token.lower()
            if any(lower.startswith(p) for p in UNSAFE_PROTOCOL_PREFIXES):
                issues.append({"code": "UNSAFE_PROTOCOL", "detail": f"Input token #{idx} uses remote protocol."})
            if raw_token.startswith("-"):
                issues.append({"code": "OPTION_INJECTION", "detail": f"Input token #{idx} starts with '-'."})

    return {"safe": len(issues) == 0, "issues": issues}


def plan_media_job(operation: str, spec: dict[str, Any], dry_run: bool = True) -> dict[str, Any]:
    """Build a validated dry-run execution plan for any supported media operation."""
    op = (operation or "").strip().lower()
    if op not in SUPPORTED_OPERATIONS:
        raise ValueError(f"Unsupported operation '{op}'. Valid: {list(SUPPORTED_OPERATIONS)}")
    if not dry_run:
        raise ValueError("Execution is restricted to dry_run=True in this zero-trust stdlib planner.")

    overwrite = bool(spec.get("overwrite", False))
    warnings: list[str] = []

    if op == "probe":
        inp = sanitize_media_path(str(spec.get("input", "")))
        argv = build_probe_argv(inp)
        return {
            "operation": op,
            "dry_run": True,
            "inputs": [inp],
            "outputs": [],
            "argv": argv,
            "warnings": warnings,
            "audit": validate_argv(argv),
        }

    if op == "contact_sheet":
        sheet = plan_contact_sheet(spec)
        return {
            **sheet,
            "inputs": [sheet["input"]],
            "outputs": [sheet["output"]],
            "argv": sheet["assemble_argv"],
            "warnings": warnings,
        }

    if op == "trim":
        inp = sanitize_media_path(str(spec.get("input", "")))
        out = sanitize_media_path(str(spec.get("output", "")))
        validate_output_not_source([inp], out)
        start = parse_timecode(spec.get("start", 0))
        if "duration" in spec:
            duration = parse_timecode(spec["duration"])
        elif "end" in spec:
            end = parse_timecode(spec["end"])
            if end <= start:
                raise ValueError("end timecode must be greater than start timecode.")
            duration = end - start
        else:
            raise ValueError("trim requires either 'duration' or 'end'.")
        if duration <= 0:
            raise ValueError("trim duration must be > 0.")

        reencode = bool(spec.get("reencode", False))
        flag = _overwrite_flag(overwrite)
        if not reencode:
            argv = [
                "ffmpeg", flag, "-ss", format_seconds(start), "-i", inp,
                "-t", format_seconds(duration), "-c", "copy", "-avoid_negative_ts", "make_zero", out,
            ]
            warnings.append("Stream-copy trim snaps to nearest keyframe; set reencode=True for frame accuracy.")
        else:
            argv = [
                "ffmpeg", flag, "-i", inp, "-ss", format_seconds(start), "-t", format_seconds(duration),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", out,
            ]
        return {"operation": op, "dry_run": True, "inputs": [inp], "outputs": [out], "argv": argv, "warnings": warnings, "audit": validate_argv(argv)}

    if op == "concat":
        raw_inputs = spec.get("inputs")
        if not isinstance(raw_inputs, list) or len(raw_inputs) < 2:
            raise ValueError("concat requires at least 2 input files.")
        inputs = [sanitize_media_path(str(p)) for p in raw_inputs]
        out = sanitize_media_path(str(spec.get("output", "")))
        validate_output_not_source(inputs, out)
        reencode = bool(spec.get("reencode", False))
        flag = _overwrite_flag(overwrite)
        if not reencode:
            list_path = sanitize_media_path(str(spec.get("list_file", "scratch/concat-list.txt")))
            argv = ["ffmpeg", flag, "-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", out]
            return {
                "operation": op,
                "dry_run": True,
                "inputs": inputs,
                "outputs": [out],
                "list_file": list_path,
                "concat_list_content": _concat_list_content(inputs),
                "argv": argv,
                "warnings": warnings,
                "audit": validate_argv(argv),
            }

        has_audio = bool(spec.get("has_audio", True))
        audio_inputs = spec.get("audio_inputs")
        normalize = spec.get("normalize")
        argv = ["ffmpeg", flag]
        for path in inputs:
            argv.extend(["-i", path])
        filters: list[str] = []
        pads: list[str] = []
        for idx in range(len(inputs)):
            steps: list[str] = []
            if isinstance(normalize, dict):
                nw = _check_positive_int(normalize.get("width", 1920), "normalize.width", 2, 7680, default=1920)
                nh = _check_positive_int(normalize.get("height", 1080), "normalize.height", 2, 4320, default=1080)
                nfps = _check_positive_float(normalize.get("fps", 30), "normalize.fps", 1.0, 120.0)
                steps.extend(
                    [
                        "scale=trunc(iw*sar/2)*2:ih",
                        "setsar=1",
                        f"scale={nw}:{nh}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                        f"pad={nw}:{nh}:(ow-iw)/2:(oh-ih)/2",
                        f"fps={nfps:g}",
                    ]
                )
            steps.extend(["setsar=1", "format=yuv420p", "setpts=PTS-STARTPTS"])
            filters.append(f"[{idx}:v:0]{','.join(steps)}[v{idx}]")
            pads.append(f"[v{idx}]")
            if has_audio:
                a_info = audio_inputs[idx] if isinstance(audio_inputs, list) and idx < len(audio_inputs) else None
                if isinstance(a_info, dict) and a_info.get("present") is False:
                    dur = _check_positive_float(a_info.get("duration", 1.0), "audio_inputs.duration", 0.01, MAX_DURATION_SECONDS)
                    src = f"anullsrc=r=48000:cl=stereo,atrim=duration={format_seconds(dur)}"
                else:
                    src = f"[{idx}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
                filters.append(f"{src},asetpts=PTS-STARTPTS[a{idx}]")
                pads.append(f"[a{idx}]")

        a_out = "1[vout][aout]" if has_audio else "0[vout]"
        filters.append(f"{''.join(pads)}concat=n={len(inputs)}:v=1:a={a_out}")
        argv.extend(["-filter_complex", ";".join(filters), "-map", "[vout]"])
        if has_audio:
            argv.extend(["-map", "[aout]", "-c:a", "aac"])
        else:
            argv.append("-an")
        argv.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", out])
        return {"operation": op, "dry_run": True, "inputs": inputs, "outputs": [out], "argv": argv, "warnings": warnings, "audit": validate_argv(argv)}

    if op == "transcode":
        inp = sanitize_media_path(str(spec.get("input", "")))
        out = sanitize_media_path(str(spec.get("output", "")))
        validate_output_not_source([inp], out)
        preset_name = str(spec.get("preset", "bilibili-1080p"))
        if preset_name not in ENCODE_PRESETS:
            raise ValueError(f"Unknown preset '{preset_name}'. Valid: {sorted(ENCODE_PRESETS)}")
        preset = ENCODE_PRESETS[preset_name]
        argv = ["ffmpeg", _overwrite_flag(overwrite), "-i", inp]
        if preset.get("audio_only"):
            argv.extend(
                [
                    "-vn",
                    "-c:a", preset["audio_codec"],
                    "-b:a", preset["audio_bitrate"],
                    "-ar", str(preset["sample_rate"]),
                    out,
                ]
            )
            return {"operation": op, "dry_run": True, "preset": preset_name, "inputs": [inp], "outputs": [out], "argv": argv, "warnings": warnings, "audit": validate_argv(argv)}

        crf = _check_positive_int(spec.get("crf", preset["crf"]), "crf", 0, 51, default=preset["crf"])
        scale = spec.get("scale")
        vf = ""
        if scale:
            scale_s = validate_option_value(str(scale), "scale")
            if not SCALE_SPEC_RE.match(scale_s):
                raise ValueError(f"Invalid scale expression: {scale_s!r}")
            vf = f"scale={scale_s}"
        elif preset.get("vf"):
            vf = preset["vf"]
        if vf:
            argv.extend(["-vf", vf])
        if spec.get("fps") is not None:
            fps_v = _check_positive_float(spec["fps"], "fps", 1.0, 240.0)
            argv.extend(["-r", f"{fps_v:g}"])
        maxrate = str(spec.get("maxrate", preset["maxrate"]))
        bufsize = str(spec.get("bufsize", preset["bufsize"]))
        if not BITRATE_RE.match(maxrate) or not BITRATE_RE.match(bufsize):
            raise ValueError("Invalid bitrate format for maxrate/bufsize.")
        argv.extend(
            [
                "-c:v", preset.get("video_codec", "libx264"),
                "-preset", "medium",
                "-crf", str(crf),
                "-maxrate", maxrate,
                "-bufsize", bufsize,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", preset["audio_bitrate"],
                "-movflags", "+faststart",
                out,
            ]
        )
        return {"operation": op, "dry_run": True, "preset": preset_name, "inputs": [inp], "outputs": [out], "argv": argv, "warnings": warnings, "audit": validate_argv(argv)}

    if op == "subtitle_burn":
        inp = sanitize_media_path(str(spec.get("input", "")))
        sub = sanitize_media_path(str(spec.get("subtitle", "")))
        out = sanitize_media_path(str(spec.get("output", "")))
        validate_output_not_source([inp, sub], out)
        vf = f"subtitles='{escape_filter_path(sub)}'"
        argv = ["ffmpeg", _overwrite_flag(overwrite), "-i", inp, "-vf", vf, "-c:a", "copy", out]
        return {"operation": op, "dry_run": True, "inputs": [inp, sub], "outputs": [out], "argv": argv, "warnings": warnings, "audit": validate_argv(argv)}

    if op == "extract":
        inp = sanitize_media_path(str(spec.get("input", "")))
        what = str(spec.get("what", "audio")).strip().lower()
        flag = _overwrite_flag(overwrite)
        if what == "audio":
            out = sanitize_media_path(str(spec.get("output", "")))
            validate_output_not_source([inp], out)
            if spec.get("transcode_audio"):
                argv = ["ffmpeg", flag, "-i", inp, "-vn", "-c:a", "aac", out]
            else:
                argv = ["ffmpeg", flag, "-i", inp, "-vn", "-c", "copy", out]
            return {"operation": op, "what": what, "dry_run": True, "inputs": [inp], "outputs": [out], "argv": argv, "warnings": warnings, "audit": validate_argv(argv)}
        if what == "subtitle":
            out = sanitize_media_path(str(spec.get("output", "")))
            validate_output_not_source([inp], out)
            stream_idx = _check_positive_int(spec.get("stream_index", 0), "stream_index", 0, 32, default=0)
            argv = ["ffmpeg", flag, "-i", inp, "-map", f"0:s:{stream_idx}", "-c", "copy", out]
            return {"operation": op, "what": what, "dry_run": True, "inputs": [inp], "outputs": [out], "argv": argv, "warnings": warnings, "audit": validate_argv(argv)}
        if what == "frame":
            out = sanitize_media_path(str(spec.get("output", "")))
            validate_output_not_source([inp], out)
            argv = ["ffmpeg", flag]
            if spec.get("time") is not None:
                argv.extend(["-ss", format_seconds(parse_timecode(spec["time"]))])
            argv.extend(["-i", inp, "-frames:v", "1", out])
            return {"operation": op, "what": what, "dry_run": True, "inputs": [inp], "outputs": [out], "argv": argv, "warnings": warnings, "audit": validate_argv(argv)}
        if what == "frames":
            pat_info = validate_frame_pattern(str(spec.get("output", "frames/frame-%03d.png")))
            argv = ["ffmpeg", flag, "-i", inp]
            if spec.get("start") is not None:
                argv.extend(["-ss", format_seconds(parse_timecode(spec["start"]))])
            if spec.get("duration") is not None:
                argv.extend(["-t", format_seconds(parse_timecode(spec["duration"]))])
            if spec.get("max_frames") is not None:
                argv.extend(["-frames:v", str(_check_positive_int(spec["max_frames"], "max_frames", 1, 10000))])
            fps_v = _check_positive_float(spec.get("fps", 1.0), "fps", 0.05, 120.0)
            argv.extend(["-vf", f"fps={fps_v:g}", pat_info["pattern"]])
            return {
                "operation": op,
                "what": what,
                "dry_run": True,
                "inputs": [inp],
                "outputs": [pat_info["pattern"]],
                "pattern_info": pat_info,
                "argv": argv,
                "warnings": warnings,
                "audit": validate_argv(argv),
            }
        raise ValueError(f"Unsupported extract target '{what}'. Valid: audio, subtitle, frame, frames.")

    if op == "gif":
        inp = sanitize_media_path(str(spec.get("input", "")))
        out = sanitize_media_path(str(spec.get("output", "")))
        validate_output_not_source([inp], out)
        start = parse_timecode(spec.get("start", 0))
        duration = parse_timecode(spec.get("duration", 5))
        if duration <= 0 or duration > 120:
            raise ValueError("GIF duration must be > 0 and <= 120 seconds.")
        fps_v = _check_positive_float(spec.get("fps", 12), "fps", 1.0, 30.0)
        width = _check_positive_int(spec.get("width", 480), "width", 64, 1920, default=480)
        palette = sanitize_media_path(str(spec.get("palette_path", "scratch/palette.png")))
        pass1 = [
            "ffmpeg", "-y", "-ss", format_seconds(start), "-t", format_seconds(duration), "-i", inp,
            "-vf", f"fps={fps_v:g},scale={width}:-1:flags=lanczos,palettegen",
            "-frames:v", "1", "-update", "1", palette,
        ]
        pass2 = [
            "ffmpeg", _overwrite_flag(overwrite), "-ss", format_seconds(start), "-t", format_seconds(duration),
            "-i", inp, "-i", palette,
            "-filter_complex", f"fps={fps_v:g},scale={width}:-1:flags=lanczos[x];[x][1:v]paletteuse",
            out,
        ]
        return {
            "operation": op,
            "dry_run": True,
            "inputs": [inp],
            "outputs": [out],
            "passes": [
                {"step": "palettegen", "argv": pass1, "audit": validate_argv(pass1)},
                {"step": "paletteuse", "argv": pass2, "audit": validate_argv(pass2)},
            ],
            "argv": pass2,
            "warnings": warnings,
            "audit": validate_argv(pass2),
        }

    # op == "adjust"
    inp = sanitize_media_path(str(spec.get("input", "")))
    out = sanitize_media_path(str(spec.get("output", "")))
    validate_output_not_source([inp], out)
    has_audio = bool(spec.get("has_audio", True))
    mute = bool(spec.get("mute", False))
    audio_usable = has_audio and not mute
    vf: list[str] = []
    af: list[str] = []
    if spec.get("speed") is not None:
        spd = _check_positive_float(spec["speed"], "speed", 0.0625, 1000.0)
        vf.append(f"setpts=PTS/{spd:g}")
        if audio_usable:
            af.append(compile_atempo_chain(spd))
    if spec.get("volume") is not None and audio_usable:
        vol = _check_positive_float(spec["volume"], "volume", 0.0, 20.0)
        af.append(f"volume={vol:g}")
    if spec.get("rotate") is not None:
        rot = compile_rotate_filter(_check_positive_int(spec["rotate"], "rotate", 0, 270))
        if rot:
            vf.append(rot)

    argv = ["ffmpeg", _overwrite_flag(overwrite), "-i", inp]
    if vf:
        argv.extend(["-vf", ",".join(vf)])
    if af:
        argv.extend(["-af", ",".join(af)])
    if vf:
        argv.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"])
    else:
        argv.extend(["-c:v", "copy"])
    if mute or not has_audio:
        argv.append("-an")
    elif af:
        argv.extend(["-c:a", "aac", "-b:a", "192k"])
    else:
        argv.extend(["-c:a", "copy"])
    argv.extend(["-movflags", "+faststart", out])
    return {"operation": op, "dry_run": True, "inputs": [inp], "outputs": [out], "argv": argv, "warnings": warnings, "audit": validate_argv(argv)}


def plan_pipeline(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate and compile a multi-step dry-run media pipeline with artifact lineage."""
    if not isinstance(steps, list) or not steps:
        raise ValueError("steps must be a non-empty list")

    planned: list[dict[str, Any]] = []
    produced: set[str] = set()
    initial_sources: set[str] = set()
    all_safe = True

    for idx, step in enumerate(steps):
        if not isinstance(step, dict) or "operation" not in step or "spec" not in step:
            raise ValueError(f"Pipeline step #{idx} must contain 'operation' and 'spec'")
        job = plan_media_job(str(step["operation"]), dict(step["spec"]), dry_run=True)
        for inp in job.get("inputs", []):
            key = _canonical_key(inp)
            if key not in produced:
                initial_sources.add(key)
        for out in job.get("outputs", []):
            key = _canonical_key(out)
            if key in initial_sources:
                raise ValueError(f"Step #{idx} output '{out}' would overwrite an initial pipeline source file.")
            produced.add(key)
        if not job["audit"]["safe"]:
            all_safe = False
        planned.append({"step_index": idx, **job})

    return {
        "plugin_id": PLUGIN_ID,
        "dry_run": True,
        "step_count": len(planned),
        "all_safe": all_safe,
        "initial_sources": sorted(initial_sources),
        "produced_artifacts": sorted(produced),
        "steps": planned,
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "media_list_presets",
        "description": "List available encoding presets and supported FFmpeg-compatible operations.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "media_parse_timecode",
        "description": "Parse numeric seconds, MM:SS(.mmm), or HH:MM:SS(.mmm) into normalized seconds and timecode.",
        "inputSchema": {
            "type": "object",
            "required": ["value"],
            "properties": {"value": {"description": "Seconds number or clock timecode string."}},
        },
    },
    {
        "name": "media_compile_filtergraph",
        "description": "Compile structured video/audio steps into validated -vf and -af filter expressions.",
        "inputSchema": {
            "type": "object",
            "required": ["operations"],
            "properties": {"operations": {"type": "array", "items": {"type": "object"}}},
        },
    },
    {
        "name": "media_plan_operation",
        "description": "Build a safe dry-run argv list for probe/trim/concat/transcode/subtitle_burn/extract/gif/adjust/contact_sheet.",
        "inputSchema": {
            "type": "object",
            "required": ["operation", "spec"],
            "properties": {
                "operation": {"type": "string", "enum": list(SUPPORTED_OPERATIONS)},
                "spec": {"type": "object"},
            },
        },
    },
    {
        "name": "media_plan_contact_sheet",
        "description": "Plan bounded storyboard contact-sheet geometry, seek timestamps, and tile assembly argv.",
        "inputSchema": {
            "type": "object",
            "required": ["spec"],
            "properties": {"spec": {"type": "object"}},
        },
    },
    {
        "name": "media_validate_pipeline",
        "description": "Validate a multi-step dry-run media pipeline for source preservation and argv safety.",
        "inputSchema": {
            "type": "object",
            "required": ["steps"],
            "properties": {"steps": {"type": "array", "items": {"type": "object"}}},
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments or {}
    if name == "media_list_presets":
        return {"presets": ENCODE_PRESETS, "operations": list(SUPPORTED_OPERATIONS)}
    if name == "media_parse_timecode":
        sec = parse_timecode(args["value"])
        return {"seconds": sec, "formatted": format_seconds(sec), "timecode": format_timecode(sec)}
    if name == "media_compile_filtergraph":
        return compile_filtergraph(args["operations"])
    if name == "media_plan_operation":
        return plan_media_job(str(args["operation"]), dict(args["spec"]), dry_run=True)
    if name == "media_plan_contact_sheet":
        return plan_contact_sheet(dict(args["spec"]))
    if name == "media_validate_pipeline":
        return plan_pipeline(list(args["steps"]))
    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(description="SuperAI Media FFmpeg Planner CLI")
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
