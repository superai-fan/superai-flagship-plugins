"""SuperAI Live Screen — pure stdlib frame-delta scoring, keyframe gating, and contact-sheet packing.

Provides zero-dependency visual change detection algorithms for live screen/camera streams:
- HSV weighted difference, luminance MAD, and SSIM-style structural similarity scoring
- Dark-scene brightness normalization with noise-floor clamping and letterbox compensation
- Causal density-based tier assignment (tiers 1..8) with EMA smoothing and hysteresis
- Keyframe gating, signature deduplication, and heartbeat keepalive rules
- Region rectangle parsing, optimal aspect-matched grid packing, and variable-tier shelf packing
- Threshold sweep calibration, MCP TOOL_SPEC dispatch, and CLI entrypoint
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from typing import Any

PLUGIN_ID = "superai-live-screen"
PLUGIN_VERSION = "1.0.0"

PACK_UNIT = 840  # lcm(1..8) for exact fractional grid coordinates
MIN_CELL_PX = 16
REF_LUMA = 96.0
GAIN_MAX = 1.85
LUMA_FLOOR = 40.0
DEFAULT_NOISE_FLOOR = 2.0
BAR_MEAN_THRESHOLD = 16.0
BAR_MAX_THRESHOLD = 24.0
BAR_FRAC_CAP = 0.35

DEFAULT_TIER_THRESHOLDS: tuple[float, ...] = (0.26, 0.60, 0.90, 1.20, 1.80, 2.40, 3.00)
PERCEPTUAL_TIER_THRESHOLDS: tuple[float, ...] = (0.333, 0.489, 0.718, 1.054, 1.547, 2.271, 3.333)

QUALITY_EDGES: dict[str, int] = {
    "low": 800,
    "standard": 1066,
    "high": 1280,
    "ultra": 1600,
}

_REGION_SPLIT_RE = re.compile(r"[,;\sxX]+")


def _as_non_neg_float(value: Any, name: str, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"Field '{name}' must be numeric, not bool")
    if isinstance(value, (int, float)):
        fv = float(value)
        if not math.isfinite(fv) or fv < 0.0:
            raise ValueError(f"Field '{name}' must be a finite non-negative number")
        return fv
    raise ValueError(f"Field '{name}' must be numeric")


def _as_pos_int(value: Any, name: str, default: int = 1) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"Field '{name}' must be an integer, not bool")
    if isinstance(value, (int, float)):
        iv = int(value)
        if iv <= 0:
            raise ValueError(f"Field '{name}' must be a positive integer")
        return iv
    raise ValueError(f"Field '{name}' must be an integer")


def _clamp_byte(v: float) -> float:
    return 0.0 if v < 0.0 else (255.0 if v > 255.0 else v)


def _normalize_frame_grid(frame: Any, label: str) -> tuple[list[tuple[float, float, float]], int, int]:
    """Normalize a frame descriptor into a list of (R, G, B) pixels plus (width, height)."""
    if not isinstance(frame, dict):
        raise ValueError(f"'{label}' must be an object containing pixel/grid data")

    if isinstance(frame.get("rgb"), list):
        raw_rgb = frame["rgb"]
        if len(raw_rgb) == 0:
            raise ValueError(f"'{label}.rgb' must not be empty")
        if isinstance(raw_rgb[0], (list, tuple)):
            pixels: list[tuple[float, float, float]] = []
            for p in raw_rgb:
                if not isinstance(p, (list, tuple)) or len(p) < 3:
                    raise ValueError(f"Each pixel in '{label}.rgb' must have 3 channels")
                pixels.append((_clamp_byte(float(p[0])), _clamp_byte(float(p[1])), _clamp_byte(float(p[2]))))
            total = len(pixels)
        else:
            if len(raw_rgb) % 3 != 0:
                raise ValueError(f"Flat '{label}.rgb' length must be divisible by 3")
            pixels = [
                (
                    _clamp_byte(float(raw_rgb[i])),
                    _clamp_byte(float(raw_rgb[i + 1])),
                    _clamp_byte(float(raw_rgb[i + 2])),
                )
                for i in range(0, len(raw_rgb), 3)
            ]
            total = len(pixels)
    elif isinstance(frame.get("luma"), list):
        raw_luma = frame["luma"]
        if len(raw_luma) == 0:
            raise ValueError(f"'{label}.luma' must not be empty")
        if isinstance(raw_luma[0], list):
            h = len(raw_luma)
            w = len(raw_luma[0])
            if w == 0 or any(len(row) != w for row in raw_luma):
                raise ValueError(f"'{label}.luma' 2D grid rows must share the same non-zero width")
            pixels = []
            for row in raw_luma:
                for val in row:
                    g = _clamp_byte(float(val))
                    pixels.append((g, g, g))
            return pixels, w, h
        pixels = [(_clamp_byte(float(v)), _clamp_byte(float(v)), _clamp_byte(float(v))) for v in raw_luma]
        total = len(pixels)
    else:
        raise ValueError(f"'{label}' must include either 'rgb' or 'luma' list")

    width = frame.get("width")
    height = frame.get("height")
    if width is not None and height is not None:
        w = _as_pos_int(width, f"{label}.width")
        h = _as_pos_int(height, f"{label}.height")
        if w * h != total:
            raise ValueError(f"'{label}' dimensions {w}x{h} do not match pixel count {total}")
        return pixels, w, h

    side = int(math.isqrt(total))
    if side * side == total:
        return pixels, side, side
    return pixels, total, 1


def _rgb_to_hsv(r: float, g: float, b: float) -> tuple[float, float, float]:
    """Convert RGB (0..255) into HSV scaled to 0..255."""
    rn, gn, bn = r / 255.0, g / 255.0, b / 255.0
    mx = max(rn, gn, bn)
    mn = min(rn, gn, bn)
    delta = mx - mn
    if delta == 0.0:
        hue = 0.0
    elif mx == rn:
        hue = ((gn - bn) / delta) % 6.0
    elif mx == gn:
        hue = ((bn - rn) / delta) + 2.0
    else:
        hue = ((rn - gn) / delta) + 4.0
    h_byte = (hue * 60.0 / 360.0) * 255.0
    s_byte = 0.0 if mx == 0.0 else (delta / mx) * 255.0
    v_byte = mx * 255.0
    return h_byte, s_byte, v_byte


def _pixel_luma(r: float, g: float, b: float) -> float:
    return 0.299 * r + 0.587 * g + 0.114 * b


def _compute_signature(lumas: list[float]) -> str:
    """Compute a compact 64-bit mean-threshold perceptual signature hex string."""
    if not lumas:
        return "0" * 16
    avg = sum(lumas) / len(lumas)
    bits = 0
    step = max(1, len(lumas) // 64)
    sampled = [lumas[min(len(lumas) - 1, i * step)] for i in range(64)]
    for val in sampled:
        bits = (bits << 1) | (1 if val >= avg else 0)
    return f"{bits:016x}"


def _hamming_distance_hex(sig_a: str, sig_b: str) -> int:
    try:
        return (int(sig_a, 16) ^ int(sig_b, 16)).bit_count()
    except ValueError:
        return 64


def _brightness_gain(mean_v: float) -> float:
    if not math.isfinite(mean_v) or mean_v <= 0.0:
        return 1.0
    return min(GAIN_MAX, max(1.0, REF_LUMA / max(LUMA_FLOOR, mean_v)))


def _detect_letterbox_frac(lumas: list[float], width: int, height: int) -> float:
    if height < 4 or width <= 0:
        return 0.0
    row_means = [sum(lumas[y * width : (y + 1) * width]) / width for y in range(height)]
    row_maxes = [max(lumas[y * width : (y + 1) * width]) for y in range(height)]
    top = 0
    while top < height and row_means[top] < BAR_MEAN_THRESHOLD and row_maxes[top] < BAR_MAX_THRESHOLD:
        top += 1
    bottom = 0
    while (
        bottom < height - top
        and row_means[height - 1 - bottom] < BAR_MEAN_THRESHOLD
        and row_maxes[height - 1 - bottom] < BAR_MAX_THRESHOLD
    ):
        bottom += 1
    frac = (top + bottom) / height
    if frac >= BAR_FRAC_CAP or frac >= 0.999:
        return 0.0
    return round(frac, 4)


def _compute_ssim(luma_a: list[float], luma_b: list[float]) -> float:
    n = len(luma_a)
    if n == 0:
        return 1.0
    mean_a = sum(luma_a) / n
    mean_b = sum(luma_b) / n
    var_a = sum((x - mean_a) ** 2 for x in luma_a) / n
    var_b = sum((y - mean_b) ** 2 for y in luma_b) / n
    cov = sum((luma_a[i] - mean_a) * (luma_b[i] - mean_b) for i in range(n)) / n
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    num = (2.0 * mean_a * mean_b + c1) * (2.0 * cov + c2)
    den = (mean_a ** 2 + mean_b ** 2 + c1) * (var_a + var_b + c2)
    return max(-1.0, min(1.0, num / den)) if den > 0 else 1.0


def score_frame_pair(arguments: dict[str, Any]) -> dict[str, Any]:
    """Compute HSV weighted diff, MAD, SSIM, normalized score, and cut status between two frames."""
    prev_pixels, pw, ph = _normalize_frame_grid(arguments.get("prev_frame"), "prev_frame")
    cur_pixels, cw, ch = _normalize_frame_grid(arguments.get("cur_frame"), "cur_frame")
    if pw != cw or ph != ch:
        raise ValueError(f"Frame dimensions must match: got {pw}x{ph} vs {cw}x{ch}")

    cut_threshold = _as_non_neg_float(arguments.get("cut_threshold"), "cut_threshold", 12.0)
    noise_floor = _as_non_neg_float(arguments.get("noise_floor"), "noise_floor", DEFAULT_NOISE_FLOOR)
    cell_delta_tau = _as_non_neg_float(arguments.get("cell_delta_tau"), "cell_delta_tau", 10.0)
    apply_norm = bool(arguments.get("normalize", True))

    hsv_sum = 0.0
    mad_sum = 0.0
    changed_cells = 0
    luma_prev: list[float] = []
    luma_cur: list[float] = []
    v_cur_sum = 0.0

    for (r0, g0, b0), (r1, g1, b1) in zip(prev_pixels, cur_pixels):
        h0, s0, v0 = _rgb_to_hsv(r0, g0, b0)
        h1, s1, v1 = _rgb_to_hsv(r1, g1, b1)
        dh = abs(h1 - h0)
        hue_diff = min(dh, 255.0 - dh)
        hue_weight = min(s1, s0) / 255.0
        cell_hsv = (hue_diff * hue_weight + abs(s1 - s0) + abs(v1 - v0)) / 3.0
        hsv_sum += cell_hsv
        if cell_hsv >= cell_delta_tau:
            changed_cells += 1

        lp = _pixel_luma(r0, g0, b0)
        lc = _pixel_luma(r1, g1, b1)
        luma_prev.append(lp)
        luma_cur.append(lc)
        mad_sum += abs(lc - lp)
        v_cur_sum += v1

    count = len(cur_pixels)
    raw_score = hsv_sum / count
    mad = mad_sum / count
    ssim = _compute_ssim(luma_prev, luma_cur)
    mean_v = v_cur_sum / count
    bar_frac = _detect_letterbox_frac(luma_cur, cw, ch) if apply_norm else 0.0

    gain = 1.0
    norm_score = raw_score
    if apply_norm and raw_score >= noise_floor:
        gain = _brightness_gain(mean_v)
        norm_score = (raw_score * gain) / max(0.05, 1.0 - min(bar_frac, BAR_FRAC_CAP))

    sig_prev = _compute_signature(luma_prev)
    sig_cur = _compute_signature(luma_cur)
    hamming = _hamming_distance_hex(sig_prev, sig_cur)

    return {
        "plugin_id": PLUGIN_ID,
        "width": cw,
        "height": ch,
        "raw_score": round(raw_score, 4),
        "normalized_score": round(norm_score, 4),
        "mad": round(mad, 4),
        "ssim": round(ssim, 4),
        "changed_cell_ratio": round(changed_cells / count, 4),
        "mean_brightness": round(mean_v, 2),
        "brightness_gain": round(gain, 4),
        "letterbox_fraction": bar_frac,
        "signature_prev": sig_prev,
        "signature_cur": sig_cur,
        "signature_distance": hamming,
        "is_cut": norm_score >= cut_threshold,
        "is_noise": raw_score < noise_floor,
    }


def _estimate_frame_tokens(cell_w: int, cell_h: int) -> int:
    tiles_x = max(1, math.ceil(cell_w / 512))
    tiles_y = max(1, math.ceil(cell_h / 512))
    return 85 + tiles_x * tiles_y * 170


def gate_keyframes(arguments: dict[str, Any]) -> dict[str, Any]:
    """Run causal frame-delta gating, deduplication, and density-based tier assignment (1..8)."""
    frames = arguments.get("frames")
    if not isinstance(frames, list):
        raise ValueError("Field 'frames' must be a list of frame objects")

    cut_threshold = _as_non_neg_float(arguments.get("cut_threshold"), "cut_threshold", 12.0)
    noise_floor = _as_non_neg_float(arguments.get("noise_floor"), "noise_floor", DEFAULT_NOISE_FLOOR)
    min_gap_sec = _as_non_neg_float(arguments.get("min_gap_sec"), "min_gap_sec", 0.5)
    heartbeat_sec = _as_non_neg_float(arguments.get("heartbeat_sec"), "heartbeat_sec", 5.0)
    dedup_distance = _as_non_neg_float(arguments.get("dedup_hamming"), "dedup_hamming", 3.0)
    fps = max(0.1, _as_non_neg_float(arguments.get("fps"), "fps", 2.0))
    window_sec = max(0.5, _as_non_neg_float(arguments.get("density_window_sec"), "density_window_sec", 2.0))
    curve_name = str(arguments.get("tier_curve") or "standard").lower()
    thresholds = PERCEPTUAL_TIER_THRESHOLDS if curve_name == "perceptual" else DEFAULT_TIER_THRESHOLDS
    hysteresis = _as_non_neg_float(arguments.get("hysteresis"), "hysteresis", 0.05)

    alpha = 1.0 / max(1.0, fps * 0.5)
    up_bounds = [t * (1.0 + hysteresis) for t in thresholds]
    down_bounds = [t * (1.0 - hysteresis) for t in thresholds]

    kept: list[dict[str, Any]] = []
    timeline: list[dict[str, Any]] = []
    kept_times: list[float] = []
    prev_frame: dict[str, Any] | None = None
    last_kept_ts = -1e9
    last_kept_sig = ""
    smoothed_density = 0.0
    current_tier = 1
    dropped_dups = 0
    dropped_cooldown = 0
    dropped_static = 0

    for idx, entry in enumerate(frames):
        if not isinstance(entry, dict):
            raise ValueError(f"Frame entry at index {idx} must be an object")
        ts = _as_non_neg_float(entry.get("timestamp"), f"frames[{idx}].timestamp", idx / fps)
        label = str(entry.get("label") or f"F{idx + 1}")
        pinned = bool(entry.get("pinned", False))
        has_pixels = isinstance(entry.get("rgb"), list) or isinstance(entry.get("luma"), list)

        raw_score = 0.0
        norm_score = 0.0
        ssim = 1.0
        mad = 0.0
        sig = str(entry.get("signature") or "")

        if entry.get("score") is not None:
            norm_score = _as_non_neg_float(entry["score"], f"frames[{idx}].score")
            raw_score = _as_non_neg_float(entry.get("raw_score"), f"frames[{idx}].raw_score", norm_score)
            ssim = float(entry.get("ssim", max(0.0, 1.0 - norm_score / 100.0)))
            mad = float(entry.get("mad", norm_score))
            if not sig:
                sig = hashlib.sha256(f"{label}:{round(norm_score, 2)}:{idx}".encode("utf-8")).hexdigest()[:16]
        elif has_pixels:
            if prev_frame is not None:
                diff = score_frame_pair(
                    {
                        "prev_frame": prev_frame,
                        "cur_frame": entry,
                        "cut_threshold": cut_threshold,
                        "noise_floor": noise_floor,
                    }
                )
                raw_score = diff["raw_score"]
                norm_score = diff["normalized_score"]
                ssim = diff["ssim"]
                mad = diff["mad"]
                sig = diff["signature_cur"]
            else:
                pix, _, _ = _normalize_frame_grid(entry, f"frames[{idx}]")
                lumas = [_pixel_luma(r, g, b) for r, g, b in pix]
                sig = _compute_signature(lumas)
            prev_frame = entry
        else:
            if not sig:
                sig = hashlib.sha256(f"{label}:0".encode("utf-8")).hexdigest()[:16]

        elapsed = ts - last_kept_ts
        hamming = _hamming_distance_hex(last_kept_sig, sig) if last_kept_sig else 64
        reason: str | None = None

        if idx == 0:
            reason = "initial"
        elif pinned:
            reason = "pinned"
        elif elapsed < min_gap_sec:
            if norm_score >= cut_threshold * 1.65:
                reason = "major_cut"
            else:
                dropped_cooldown += 1
        elif norm_score >= cut_threshold:
            if raw_score < noise_floor:
                dropped_static += 1
            else:
                reason = "cut"
        elif heartbeat_sec > 0 and elapsed >= heartbeat_sec:
            reason = "heartbeat"
        elif raw_score >= noise_floor and hamming <= dedup_distance and has_pixels:
            dropped_dups += 1
        else:
            dropped_static += 1

        # Update causal sliding density window and hysteresis tier
        while kept_times and (ts - kept_times[0]) > window_sec:
            kept_times.pop(0)
        if reason is not None:
            kept_times.append(ts)
            last_kept_ts = ts
            last_kept_sig = sig

        instant_density = len(kept_times) / window_sec
        smoothed_density += alpha * (instant_density - smoothed_density)
        # Apply hysteresis thresholds for tiers 1..8
        target_up = 1 + sum(1 for thr in up_bounds if smoothed_density >= thr)
        target_down = 1 + sum(1 for thr in down_bounds if smoothed_density >= thr)
        if target_up > current_tier:
            current_tier = min(8, target_up)
        elif target_down < current_tier:
            current_tier = max(1, target_down)

        record = {
            "index": idx,
            "label": label,
            "timestamp": round(ts, 3),
            "raw_score": round(raw_score, 4),
            "score": round(norm_score, 4),
            "ssim": round(ssim, 4),
            "mad": round(mad, 4),
            "tier": current_tier,
            "density_fps": round(smoothed_density, 3),
            "kept": reason is not None,
            "reason": reason,
            "signature": sig,
        }
        timeline.append(record)
        if reason is not None:
            kept.append(record)

    total_frames = len(frames)
    kept_count = len(kept)
    reduction_pct = round(((total_frames - kept_count) / total_frames) * 100.0, 2) if total_frames > 0 else 0.0

    return {
        "plugin_id": PLUGIN_ID,
        "total_frames": total_frames,
        "kept_count": kept_count,
        "dropped_count": total_frames - kept_count,
        "dropped_breakdown": {
            "static": dropped_static,
            "duplicate": dropped_dups,
            "cooldown": dropped_cooldown,
        },
        "reduction_pct": reduction_pct,
        "cut_threshold": cut_threshold,
        "kept": kept,
        "timeline": timeline,
    }


def parse_region(arguments: dict[str, Any]) -> dict[str, Any]:
    """Strictly parse 'x,y,w,h' region string and compute quality-preset cell dimensions."""
    raw = arguments.get("region")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Field 'region' must be a non-empty string formatted as 'x,y,w,h'")
    parts = [p for p in _REGION_SPLIT_RE.split(raw.strip()) if p]
    if len(parts) != 4:
        raise ValueError(f"Invalid region '{raw}': expected 4 integer values 'x,y,w,h'")
    try:
        x, y, w, h = (int(p) for p in parts)
    except ValueError as exc:
        raise ValueError(f"Invalid region '{raw}': all values must be integers") from exc
    if x < 0 or y < 0 or w <= 0 or h <= 0:
        raise ValueError(f"Invalid region '{raw}': x/y must be >= 0 and w/h must be > 0")

    quality = str(arguments.get("quality") or "standard").lower()
    if quality not in QUALITY_EDGES:
        raise ValueError(f"Unknown quality '{quality}'. Choose from: {', '.join(QUALITY_EDGES)}")
    long_edge = QUALITY_EDGES[quality]
    aspect = w / h
    if aspect >= 1.0:
        cell_w = long_edge
        cell_h = max(MIN_CELL_PX, round(long_edge / aspect))
    else:
        cell_h = long_edge
        cell_w = max(MIN_CELL_PX, round(long_edge * aspect))

    return {
        "plugin_id": PLUGIN_ID,
        "region": {"x": x, "y": y, "w": w, "h": h},
        "aspect_ratio": round(aspect, 4),
        "orientation": "landscape" if aspect > 1.02 else ("portrait" if aspect < 0.98 else "square"),
        "quality": quality,
        "cell_width": cell_w,
        "cell_height": cell_h,
        "single_frame_token_est": _estimate_frame_tokens(cell_w, cell_h),
    }


def _grid_plan(count: int, aspect_cell: float) -> dict[str, Any]:
    """Select (cols, rows) closest to 1:1 while penalizing trailing empty holes."""
    n = max(1, count)
    aspect = aspect_cell if aspect_cell > 0 else 1.0
    squarish = abs(aspect - 1.0) < 1e-9
    best: dict[str, Any] | None = None
    for cols in range(1, n + 1):
        rows = math.ceil(n / cols)
        ratio = (cols * aspect) / rows
        holes = cols * rows - n
        score = abs(math.log(ratio)) + (holes / n)
        cand = {"cols": cols, "rows": rows, "ratio": ratio, "holes": holes, "score": score}
        if best is None:
            best = cand
            continue
        if abs(cand["score"] - best["score"]) > 1e-12:
            if cand["score"] < best["score"]:
                best = cand
        elif not squarish:
            cand_same = (cand["ratio"] >= 1.0) == (aspect >= 1.0)
            best_same = (best["ratio"] >= 1.0) == (aspect >= 1.0)
            if cand_same and not best_same:
                best = cand
        elif cand["cols"] > best["cols"]:
            best = cand
    assert best is not None
    return best


def _pack_shelf_pages(items: list[dict[str, Any]], canvas_w: int, canvas_h: int) -> list[dict[str, Any]]:
    """Pack variable-tier items (tiers 1..8) into normalized UNIT x UNIT contact-sheet pages."""
    pages: list[dict[str, Any]] = []
    cur_rects: list[dict[str, Any]] = []
    cursor_x = 0.0
    cursor_y = 0.0
    row_h = 0.0
    used_area = 0.0

    def flush_page() -> None:
        nonlocal cur_rects, cursor_x, cursor_y, row_h, used_area
        if not cur_rects:
            return
        fill_ratio = round((used_area / (PACK_UNIT * PACK_UNIT)) * 100.0, 2)
        pages.append(
            {
                "page": len(pages) + 1,
                "width": canvas_w,
                "height": canvas_h,
                "tile_count": len(cur_rects),
                "fill_pct": min(100.0, fill_ratio),
                "waste_pct": max(0.0, round(100.0 - min(100.0, fill_ratio), 2)),
                "token_estimate": _estimate_frame_tokens(canvas_w, canvas_h),
                "rects": cur_rects,
            }
        )
        cur_rects = []
        cursor_x = 0.0
        cursor_y = 0.0
        row_h = 0.0
        used_area = 0.0

    for idx, item in enumerate(items):
        tier = max(1, min(8, int(item.get("tier", 2))))
        size = PACK_UNIT / tier
        if cursor_x + size > PACK_UNIT + 1e-6:
            cursor_x = 0.0
            cursor_y += row_h
            row_h = 0.0
        if cursor_y + size > PACK_UNIT + 1e-6:
            flush_page()
        px = round((cursor_x / PACK_UNIT) * canvas_w)
        py = round((cursor_y / PACK_UNIT) * canvas_h)
        pw = max(MIN_CELL_PX, round((size / PACK_UNIT) * canvas_w))
        ph = max(MIN_CELL_PX, round((size / PACK_UNIT) * canvas_h))
        cur_rects.append(
            {
                "order": idx + 1,
                "label": str(item.get("label") or f"F{idx + 1}"),
                "tier": tier,
                "timestamp": item.get("timestamp", idx),
                "reason": item.get("reason") or "frame",
                "x": px,
                "y": py,
                "w": pw,
                "h": ph,
            }
        )
        cursor_x += size
        row_h = max(row_h, size)
        used_area += size * size

    flush_page()
    return pages


def pack_contact_sheet(arguments: dict[str, Any]) -> dict[str, Any]:
    """Pack frames into contact-sheet page(s) using either 'shelf' (variable tier) or 'grid' mode."""
    frames = arguments.get("frames")
    if not isinstance(frames, list):
        raise ValueError("Field 'frames' must be a list")
    mode = str(arguments.get("mode") or "shelf").lower()
    if mode not in ("shelf", "grid"):
        raise ValueError("Field 'mode' must be 'shelf' or 'grid'")
    canvas_w = _as_pos_int(arguments.get("canvas_width"), "canvas_width", 1280)
    canvas_h = _as_pos_int(arguments.get("canvas_height"), "canvas_height", 720)

    if not frames:
        return {
            "plugin_id": PLUGIN_ID,
            "mode": mode,
            "page_count": 0,
            "total_tiles": 0,
            "avg_fill_pct": 0.0,
            "total_token_estimate": 0,
            "pages": [],
        }

    if mode == "grid":
        aspect = canvas_w / canvas_h
        plan = _grid_plan(len(frames), aspect)
        cols, rows = plan["cols"], plan["rows"]
        cell_w = max(MIN_CELL_PX, canvas_w // cols)
        cell_h = max(MIN_CELL_PX, canvas_h // rows)
        rects = [
            {
                "order": idx + 1,
                "label": str(f.get("label") or f"F{idx + 1}") if isinstance(f, dict) else f"F{idx + 1}",
                "tier": int(f.get("tier", 1)) if isinstance(f, dict) else 1,
                "timestamp": f.get("timestamp", idx) if isinstance(f, dict) else idx,
                "reason": f.get("reason", "frame") if isinstance(f, dict) else "frame",
                "x": (idx % cols) * cell_w,
                "y": (idx // cols) * cell_h,
                "w": cell_w,
                "h": cell_h,
            }
            for idx, f in enumerate(frames)
        ]
        fill_pct = round((len(frames) / (cols * rows)) * 100.0, 2)
        pages = [
            {
                "page": 1,
                "width": cols * cell_w,
                "height": rows * cell_h,
                "cols": cols,
                "rows": rows,
                "holes": plan["holes"],
                "tile_count": len(frames),
                "fill_pct": fill_pct,
                "waste_pct": round(100.0 - fill_pct, 2),
                "token_estimate": _estimate_frame_tokens(cols * cell_w, rows * cell_h),
                "rects": rects,
            }
        ]
    else:
        normalized_items = [
            f if isinstance(f, dict) else {"label": f"F{i + 1}", "tier": 2}
            for i, f in enumerate(frames)
        ]
        pages = _pack_shelf_pages(normalized_items, canvas_w, canvas_h)

    avg_fill = round(sum(p["fill_pct"] for p in pages) / len(pages), 2) if pages else 0.0
    total_tok = sum(p["token_estimate"] for p in pages)
    return {
        "plugin_id": PLUGIN_ID,
        "mode": mode,
        "page_count": len(pages),
        "total_tiles": len(frames),
        "avg_fill_pct": avg_fill,
        "total_token_estimate": total_tok,
        "pages": pages,
    }


def tune_thresholds(arguments: dict[str, Any]) -> dict[str, Any]:
    """Sweep cut threshold candidates and recommend the closest match to a target keep ratio."""
    frames = arguments.get("frames")
    if not isinstance(frames, list) or len(frames) == 0:
        raise ValueError("Field 'frames' must be a non-empty list")

    target_ratio = _as_non_neg_float(arguments.get("target_keep_ratio"), "target_keep_ratio", 0.25)
    target_ratio = max(0.05, min(1.0, target_ratio))
    raw_candidates = arguments.get("candidates")
    if raw_candidates is None:
        candidates = [4.0, 6.0, 8.0, 10.0, 12.0, 15.0, 18.0, 24.0, 32.0]
    elif isinstance(raw_candidates, list) and raw_candidates:
        candidates = [_as_non_neg_float(c, "candidates[]") for c in raw_candidates]
    else:
        raise ValueError("Field 'candidates' must be a non-empty list of numbers")

    min_gap_sec = _as_non_neg_float(arguments.get("min_gap_sec"), "min_gap_sec", 0.5)
    heartbeat_sec = _as_non_neg_float(arguments.get("heartbeat_sec"), "heartbeat_sec", 0.0)

    sweep: list[dict[str, Any]] = []
    best: dict[str, Any] | None = None
    for thr in candidates:
        res = gate_keyframes(
            {
                "frames": frames,
                "cut_threshold": thr,
                "min_gap_sec": min_gap_sec,
                "heartbeat_sec": heartbeat_sec,
            }
        )
        ratio = res["kept_count"] / res["total_frames"]
        err = abs(ratio - target_ratio)
        row = {
            "cut_threshold": thr,
            "kept_count": res["kept_count"],
            "keep_ratio": round(ratio, 4),
            "reduction_pct": res["reduction_pct"],
            "target_error": round(err, 4),
        }
        sweep.append(row)
        if best is None or err < best["target_error"]:
            best = row

    return {
        "plugin_id": PLUGIN_ID,
        "total_frames": len(frames),
        "target_keep_ratio": target_ratio,
        "recommended": best,
        "sweep": sweep,
    }


def run_pipeline(arguments: dict[str, Any]) -> dict[str, Any]:
    """Run end-to-end live-screen pipeline: gating, dedup, contact-sheet packing, and token savings."""
    gated = gate_keyframes(arguments)
    packed = pack_contact_sheet(
        {
            "frames": gated["kept"],
            "mode": arguments.get("layout_mode", "shelf"),
            "canvas_width": arguments.get("canvas_width", 1280),
            "canvas_height": arguments.get("canvas_height", 720),
        }
    )
    single_tok = _estimate_frame_tokens(
        _as_pos_int(arguments.get("canvas_width"), "canvas_width", 1280),
        _as_pos_int(arguments.get("canvas_height"), "canvas_height", 720),
    )
    naive_tokens = gated["total_frames"] * single_tok
    packed_tokens = packed["total_token_estimate"]
    token_savings_pct = (
        round(((naive_tokens - packed_tokens) / naive_tokens) * 100.0, 2) if naive_tokens > 0 else 0.0
    )

    return {
        "plugin_id": PLUGIN_ID,
        "version": PLUGIN_VERSION,
        "summary": (
            f"Kept {gated['kept_count']}/{gated['total_frames']} frames "
            f"({gated['reduction_pct']}% dropped) into {packed['page_count']} sheet(s), "
            f"avg fill {packed['avg_fill_pct']}%, vision token savings {token_savings_pct}%."
        ),
        "gating": gated,
        "packing": packed,
        "token_efficiency": {
            "naive_tokens": naive_tokens,
            "packed_tokens": packed_tokens,
            "saved_tokens": max(0, naive_tokens - packed_tokens),
            "savings_pct": max(0.0, token_savings_pct),
        },
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "screen_diff_frames",
        "description": "Score a pair of RGB or grayscale frames using HSV weighted difference, luminance MAD, SSIM approximation, dark-scene gain, and letterbox compensation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prev_frame": {"type": "object"},
                "cur_frame": {"type": "object"},
                "cut_threshold": {"type": "number", "minimum": 0},
                "noise_floor": {"type": "number", "minimum": 0},
                "normalize": {"type": "boolean"},
            },
            "required": ["prev_frame", "cur_frame"],
        },
    },
    {
        "name": "screen_gate_keyframes",
        "description": "Filter a frame stream using causal cut gating, duplicate signature suppression, cooldown, heartbeat keepalive, and density tier assignment (1..8).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frames": {"type": "array", "items": {"type": "object"}},
                "cut_threshold": {"type": "number", "minimum": 0},
                "noise_floor": {"type": "number", "minimum": 0},
                "min_gap_sec": {"type": "number", "minimum": 0},
                "heartbeat_sec": {"type": "number", "minimum": 0},
                "fps": {"type": "number", "minimum": 0.1},
                "tier_curve": {"type": "string", "enum": ["standard", "perceptual"]},
            },
            "required": ["frames"],
        },
    },
    {
        "name": "screen_pack_sheet",
        "description": "Pack kept frames into contact-sheet page(s) using variable-tier shelf packing or aspect-matched grid layout.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frames": {"type": "array", "items": {"type": "object"}},
                "mode": {"type": "string", "enum": ["shelf", "grid"]},
                "canvas_width": {"type": "integer", "minimum": 16},
                "canvas_height": {"type": "integer", "minimum": 16},
            },
            "required": ["frames"],
        },
    },
    {
        "name": "screen_tune_thresholds",
        "description": "Sweep candidate cut thresholds against a frame sequence to recommend the best match for a target keep ratio.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frames": {"type": "array", "items": {"type": "object"}},
                "target_keep_ratio": {"type": "number", "minimum": 0.05, "maximum": 1.0},
                "candidates": {"type": "array", "items": {"type": "number"}},
                "min_gap_sec": {"type": "number", "minimum": 0},
                "heartbeat_sec": {"type": "number", "minimum": 0},
            },
            "required": ["frames"],
        },
    },
    {
        "name": "screen_parse_region",
        "description": "Validate a capture rectangle ('x,y,w,h') and compute aspect-preserving cell dimensions and token estimate for a quality preset.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "region": {"type": "string"},
                "quality": {"type": "string", "enum": ["low", "standard", "high", "ultra"]},
            },
            "required": ["region"],
        },
    },
    {
        "name": "screen_run_pipeline",
        "description": "Execute the full live-screen pipeline: frame-delta gating, deduplication, tier assignment, contact-sheet packing, and token-savings accounting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frames": {"type": "array", "items": {"type": "object"}},
                "cut_threshold": {"type": "number", "minimum": 0},
                "noise_floor": {"type": "number", "minimum": 0},
                "min_gap_sec": {"type": "number", "minimum": 0},
                "heartbeat_sec": {"type": "number", "minimum": 0},
                "layout_mode": {"type": "string", "enum": ["shelf", "grid"]},
                "canvas_width": {"type": "integer", "minimum": 16},
                "canvas_height": {"type": "integer", "minimum": 16},
            },
            "required": ["frames"],
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be a JSON object")

    if name == "screen_diff_frames":
        return score_frame_pair(args)
    if name == "screen_gate_keyframes":
        return gate_keyframes(args)
    if name == "screen_pack_sheet":
        return pack_contact_sheet(args)
    if name == "screen_tune_thresholds":
        return tune_thresholds(args)
    if name == "screen_parse_region":
        return parse_region(args)
    if name == "screen_run_pipeline":
        return run_pipeline(args)
    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(
        prog=PLUGIN_ID,
        description="SuperAI Live Screen CLI — frame-delta scoring, keyframe gating, and contact-sheet packing.",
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
