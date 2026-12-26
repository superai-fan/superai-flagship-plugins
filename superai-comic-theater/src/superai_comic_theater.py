"""SuperAI Comic Theater — pure Python stdlib workflow theater & storyboard engine.

Clean-room implementation modeling ComfyUI-compatible plug-and-play workflows:
- DAG validation (missing links, duplicate nodes, cycles, muted/bypassed modes)
- Automatic semantic slot extraction (image, audio, text, number, boolean, option)
- Offline curated prompt preset library & deterministic shot prompt compiler
- Queue scheduler with mockable local runner (zero network or external binary calls)
- Comic/drama project model (assets, episodes, shots) and SHA-256 media manifest export
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLUGIN_ID = "superai-comic-theater"
PLUGIN_VERSION = "1.0.0"

CATEGORIES: tuple[str, ...] = ("t2i", "i2i", "t2v", "i2v", "lipsync", "tts", "upscale", "edit", "other")
OUTPUT_KINDS: tuple[str, ...] = ("image", "video", "audio", "text", "any")
JOB_STATES: tuple[str, ...] = ("queued", "running", "success", "error", "canceled")
SLOT_KINDS: tuple[str, ...] = ("image", "audio", "text", "number", "boolean", "option")
ASSET_KINDS: tuple[str, ...] = ("character", "scene", "prop")

CATEGORY_LABELS: dict[str, str] = {
    "t2i": "文生图",
    "i2i": "图生图",
    "t2v": "文生视频",
    "i2v": "图生视频",
    "lipsync": "对口型",
    "tts": "配音",
    "upscale": "超分修复",
    "edit": "图像编辑",
    "other": "其它",
}

PROMPT_PRESETS: dict[str, list[dict[str, Any]]] = {
    "light": [
        {"id": "lt-rim", "title": "Rim Backlight", "text": "side backlight outlining hair and shoulders, soft shadow face", "tags": ["rim", "轮廓光", "光影"]},
        {"id": "lt-window", "title": "Soft Window Light", "text": "single side window daylight, smooth falloff, crisp shadow detail", "tags": ["window", "窗光", "柔光"]},
        {"id": "lt-neon", "title": "Neon Split", "text": "cyan and magenta neon night reflection on wet pavement", "tags": ["neon", "霓虹", "夜景"]},
    ],
    "lens": [
        {"id": "ln-85", "title": "85mm Portrait", "text": "85mm telephoto portrait lens, shallow depth of field, smooth bokeh", "tags": ["85mm", "人像", "浅景深"]},
        {"id": "ln-35", "title": "35mm Environmental", "text": "35mm environmental framing, subject on left third, clear spatial context", "tags": ["35mm", "环境", "构图"]},
        {"id": "ln-ots", "title": "Over-the-Shoulder", "text": "over-the-shoulder dialogue framing, blurred foreground shoulder", "tags": ["ots", "过肩", "对话"]},
    ],
    "style": [
        {"id": "st-cinema", "title": "Cinematic Still", "text": "widescreen film still aesthetic, restrained color grading, subtle grain", "tags": ["cinema", "电影感", "胶片"]},
        {"id": "st-ink", "title": "Ink Wash", "text": "expressive ink wash brushwork on textured paper with soft bleed edges", "tags": ["ink", "水墨", "国风"]},
        {"id": "st-cel", "title": "Cel Animation", "text": "clean cel-shaded anime frames, crisp linework, cool shadow blocks", "tags": ["anime", "赛璐璐", "漫剧"]},
    ],
    "camera": [
        {"id": "cm-push", "title": "Slow Push-In", "text": "slow steady push-in from medium shot to close-up, stabilized rig", "tags": ["push", "推镜", "运镜"]},
        {"id": "cm-pan", "title": "Smooth Track Pan", "text": "even horizontal tracking pan with foreground parallax, locked focus", "tags": ["pan", "横移", "轨道"]},
        {"id": "cm-orbit", "title": "Half Orbit", "text": "smooth half-circle orbit keeping subject centered against shifting backdrop", "tags": ["orbit", "环绕", "运镜"]},
    ],
    "negative": [
        {"id": "ng-anat", "title": "Anatomy Guard", "text": "extra fingers, deformed hands, distorted face, duplicate subject, asymmetry", "tags": ["negative", "负向", "防崩"]},
        {"id": "ng-text", "title": "No Artifacts", "text": "watermark, logo, caption overlay, border frame, low-res blur, flicker", "tags": ["negative", "水印", "去字"]},
    ],
}

_EXT_MAP: dict[str, str] = {"image": "png", "video": "mp4", "audio": "wav", "text": "txt", "any": "bin"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any, length: int = 16) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:length]


def _clamp_float(value: Any, default: float, lo: float | None = None, hi: float | None = None) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if lo is not None:
        num = max(lo, num)
    if hi is not None:
        num = min(hi, num)
    return num


def _clamp_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def _infer_category(title: str, out_kind: str, ref_images: int, ref_audios: int) -> str:
    low = title.lower()
    if "lipsync" in low or "对口型" in title or "口型" in title:
        return "lipsync"
    if "upscale" in low or "超分" in title or "修复" in title:
        return "upscale"
    if out_kind == "audio" or "tts" in low or "voice" in low or "配音" in title:
        return "tts"
    if "edit" in low or "inpaint" in low or "编辑" in title:
        return "edit"
    if out_kind == "video":
        return "i2v" if ref_images > 0 else "t2v"
    if out_kind == "image":
        if ref_audios > 0:
            return "lipsync"
        return "i2i" if ref_images > 0 else "t2i"
    return "other"


def _infer_slot_kind(class_type: str, key: str, value: Any) -> str:
    ct = class_type.lower()
    lk = key.lower()
    if "loadimage" in ct or lk in {"image", "ref_image", "first_frame", "last_frame"}:
        return "image"
    if "loadaudio" in ct or lk in {"audio", "ref_audio", "voice_clip"}:
        return "audio"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "number"
    if lk in {"prompt", "text", "positive", "negative", "caption"} or "text" in ct:
        return "text"
    return "text"


def validate_workflow_graph(graph: dict[str, Any]) -> dict[str, Any]:
    """Validate a ComfyUI-compatible node graph dict and extract semantic slots.

    Supports both:
    - UI format: `{"nodes": [{"id": 1, "type": "...", "mode": 0, "inputs": {...}, "widgets_values": [...]}], "links": [[lid, src, src_slot, dst, dst_slot, dtype]]}`
    - API prompt map: `{"1": {"class_type": "...", "inputs": {"prompt": "...", "image": ["2", 0]}}}`
    """
    errors: list[str] = []
    warnings: list[str] = []
    active_nodes: dict[str, dict[str, Any]] = {}
    edges: list[tuple[str, str]] = []
    muted_count = 0
    bypass_count = 0

    if isinstance(graph.get("nodes"), list):
        seen_ids: set[str] = set()
        for raw in graph["nodes"]:
            if not isinstance(raw, dict) or "id" not in raw:
                errors.append("Node entry missing required 'id' field.")
                continue
            nid = str(raw["id"])
            if nid in seen_ids:
                errors.append(f"Duplicate node id: {nid}")
                continue
            seen_ids.add(nid)
            mode = _clamp_int(raw.get("mode", 0), 0, 0, 10)
            if mode == 2:
                muted_count += 1
                warnings.append(f"Node {nid} is muted (mode=2) and dropped.")
                continue
            if mode == 4:
                bypass_count += 1
                warnings.append(f"Node {nid} is bypassed (mode=4) and treated as passthrough.")
            raw_inputs = raw.get("inputs", {})
            inputs_map = dict(raw_inputs) if isinstance(raw_inputs, dict) else {}
            if not inputs_map and isinstance(raw.get("widgets_values"), list):
                for idx, wval in enumerate(raw["widgets_values"]):
                    inputs_map[f"widget_{idx}"] = wval
            active_nodes[nid] = {
                "id": nid,
                "class_type": str(raw.get("type") or raw.get("class_type") or "UnknownNode"),
                "mode": mode,
                "inputs": inputs_map,
                "title": str(raw.get("title", "")),
            }
        raw_links = graph.get("links", [])
        if isinstance(raw_links, list):
            for lnk in raw_links:
                if not isinstance(lnk, list) or len(lnk) < 5:
                    warnings.append("Skipped malformed link tuple.")
                    continue
                src_id, dst_id = str(lnk[1]), str(lnk[3])
                if src_id not in active_nodes or dst_id not in active_nodes:
                    warnings.append(f"Link references missing or muted node: {src_id} -> {dst_id}")
                    continue
                edges.append((src_id, dst_id))
    else:
        for raw_id, spec in graph.items():
            if not isinstance(spec, dict) or "class_type" not in spec:
                continue
            nid = str(raw_id)
            inputs_map = dict(spec.get("inputs", {})) if isinstance(spec.get("inputs"), dict) else {}
            active_nodes[nid] = {
                "id": nid,
                "class_type": str(spec["class_type"]),
                "mode": 0,
                "inputs": inputs_map,
                "title": str(spec.get("_meta", {}).get("title", "")) if isinstance(spec.get("_meta"), dict) else "",
            }
        for nid, node in active_nodes.items():
            for val in node["inputs"].values():
                if isinstance(val, list) and len(val) >= 2:
                    src_id = str(val[0])
                    if src_id not in active_nodes:
                        errors.append(f"Node {nid} references missing input node {src_id}")
                    else:
                        edges.append((src_id, nid))

    if not active_nodes:
        errors.append("Workflow graph contains no active nodes.")

    # Kahn topological sort for cycle detection
    indegree: dict[str, int] = {nid: 0 for nid in active_nodes}
    adj: dict[str, list[str]] = {nid: [] for nid in active_nodes}
    for src, dst in edges:
        adj[src].append(dst)
        indegree[dst] += 1
    queue = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
    order: list[str] = []
    while queue:
        cur = queue.popleft()
        order.append(cur)
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    has_cycle = len(order) != len(active_nodes)
    if has_cycle:
        errors.append("Workflow graph contains a dependency cycle.")

    # Extract parameter slots
    slots: list[dict[str, Any]] = []
    ref_images = 0
    ref_audios = 0
    out_kind = "image"
    for nid in order if not has_cycle else sorted(active_nodes):
        node = active_nodes[nid]
        ctype = node["class_type"]
        clow = ctype.lower()
        if "video" in clow or "animate" in clow:
            out_kind = "video"
        elif ("saveaudio" in clow or "tts" in clow or "voice" in clow) and out_kind != "video":
            out_kind = "audio"
        for key, val in node["inputs"].items():
            if isinstance(val, list) and len(val) >= 2:
                continue  # graph link, not editable scalar slot
            skind = _infer_slot_kind(ctype, key, val)
            if skind == "image":
                ref_images += 1
            elif skind == "audio":
                ref_audios += 1
            role = "other"
            lk = key.lower()
            tl = node["title"].lower()
            if skind == "text":
                if "neg" in lk or "neg" in tl:
                    role = "negative"
                elif "pos" in lk or "prompt" in lk or "pos" in tl or "prompt" in tl:
                    role = "positive"
            slot_entry: dict[str, Any] = {
                "slot_id": f"{nid}::{key}",
                "node": nid,
                "class_type": ctype,
                "key": key,
                "kind": skind,
                "label": node["title"] or f"{ctype}.{key}",
                "role": role,
                "value": val,
            }
            if skind == "number":
                if "step" in lk:
                    slot_entry.update({"min": 1, "max": 120, "step": 1})
                elif "cfg" in lk:
                    slot_entry.update({"min": 1.0, "max": 20.0, "step": 0.5})
                elif "width" in lk or "height" in lk:
                    slot_entry.update({"min": 256, "max": 2048, "step": 64})
                elif "second" in lk or "duration" in lk:
                    slot_entry.update({"min": 1, "max": 30, "step": 1})
            slots.append(slot_entry)

    return {
        "valid": not errors,
        "node_count": len(active_nodes),
        "link_count": len(edges),
        "muted_dropped": muted_count,
        "bypass_passthrough": bypass_count,
        "has_cycle": has_cycle,
        "topo_order": order,
        "out_kind": out_kind,
        "ref_images": ref_images,
        "ref_audios": ref_audios,
        "slots": slots,
        "errors": errors,
        "warnings": warnings,
    }


@dataclass
class WorkflowTemplate:
    key: str
    title: str
    category: str
    out_kind: str
    folder: str
    slots: list[dict[str, Any]]
    node_count: int = 1
    ref_images: int = 0
    ref_audios: int = 0
    tags: list[str] = field(default_factory=list)
    digest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "category": self.category,
            "category_label": CATEGORY_LABELS.get(self.category, self.category),
            "out_kind": self.out_kind,
            "folder": self.folder,
            "node_count": self.node_count,
            "ref_images": self.ref_images,
            "ref_audios": self.ref_audios,
            "tags": list(self.tags),
            "slots": list(self.slots),
            "digest": self.digest,
        }


def _build_default_workflows() -> list[WorkflowTemplate]:
    specs = [
        {
            "key": "studio::t2i-character-portrait",
            "title": "Character Portrait T2I",
            "category": "t2i",
            "out_kind": "image",
            "folder": "characters",
            "node_count": 7,
            "tags": ["portrait", "角色", "定妆照"],
            "slots": [
                {"slot_id": "2::text", "node": "2", "class_type": "CLIPTextEncode", "key": "text", "kind": "text", "label": "Positive Prompt", "role": "positive", "value": ""},
                {"slot_id": "3::text", "node": "3", "class_type": "CLIPTextEncode", "key": "text", "kind": "text", "label": "Negative Prompt", "role": "negative", "value": "watermark, blurry, deformed hands"},
                {"slot_id": "4::width", "node": "4", "class_type": "EmptyLatentImage", "key": "width", "kind": "number", "label": "Width", "role": "other", "value": 832, "min": 256, "max": 2048, "step": 64},
                {"slot_id": "4::height", "node": "4", "class_type": "EmptyLatentImage", "key": "height", "kind": "number", "label": "Height", "role": "other", "value": 1216, "min": 256, "max": 2048, "step": 64},
                {"slot_id": "5::steps", "node": "5", "class_type": "KSampler", "key": "steps", "kind": "number", "label": "Steps", "role": "other", "value": 24, "min": 1, "max": 100, "step": 1},
            ],
        },
        {
            "key": "studio::i2i-style-lock",
            "title": "Character Consistency I2I",
            "category": "i2i",
            "out_kind": "image",
            "folder": "characters",
            "node_count": 9,
            "ref_images": 1,
            "tags": ["consistency", "参考图", "三视图"],
            "slots": [
                {"slot_id": "1::image", "node": "1", "class_type": "LoadImage", "key": "image", "kind": "image", "label": "Reference Character", "role": "other", "value": "ref_front.png"},
                {"slot_id": "2::text", "node": "2", "class_type": "CLIPTextEncode", "key": "text", "kind": "text", "label": "Pose / Scene Prompt", "role": "positive", "value": ""},
                {"slot_id": "5::denoise", "node": "5", "class_type": "KSampler", "key": "denoise", "kind": "number", "label": "Denoise", "role": "other", "value": 0.55, "min": 0.05, "max": 1.0, "step": 0.05},
            ],
        },
        {
            "key": "studio::t2v-storyboard-motion",
            "title": "Storyboard Motion T2V",
            "category": "t2v",
            "out_kind": "video",
            "folder": "video",
            "node_count": 11,
            "tags": ["motion", "运镜", "分镜"],
            "slots": [
                {"slot_id": "2::text", "node": "2", "class_type": "TextEncode", "key": "text", "kind": "text", "label": "Shot Motion Prompt", "role": "positive", "value": ""},
                {"slot_id": "6::seconds", "node": "6", "class_type": "VideoSettings", "key": "seconds", "kind": "number", "label": "Duration (s)", "role": "other", "value": 4, "min": 1, "max": 15, "step": 1},
                {"slot_id": "6::fps", "node": "6", "class_type": "VideoSettings", "key": "fps", "kind": "number", "label": "FPS", "role": "other", "value": 24, "min": 8, "max": 60, "step": 1},
            ],
        },
        {
            "key": "studio::i2v-first-frame",
            "title": "First-Frame Animate I2V",
            "category": "i2v",
            "out_kind": "video",
            "folder": "video",
            "node_count": 13,
            "ref_images": 1,
            "tags": ["first-frame", "首帧", "漫剧视频"],
            "slots": [
                {"slot_id": "1::image", "node": "1", "class_type": "LoadImage", "key": "image", "kind": "image", "label": "First Frame", "role": "other", "value": "shot_01_first.png"},
                {"slot_id": "2::text", "node": "2", "class_type": "TextEncode", "key": "text", "kind": "text", "label": "Camera & Action", "role": "positive", "value": ""},
                {"slot_id": "7::seconds", "node": "7", "class_type": "VideoCombine", "key": "seconds", "kind": "number", "label": "Duration (s)", "role": "other", "value": 5, "min": 1, "max": 15, "step": 1},
                {"slot_id": "8::motion_mode", "node": "8", "class_type": "MotionSelect", "key": "motion_mode", "kind": "option", "label": "Motion Mode", "role": "other", "value": "smooth", "options": ["subtle", "smooth", "dynamic"]},
            ],
        },
        {
            "key": "studio::lipsync-dub-shot",
            "title": "Dialogue Lipsync Video",
            "category": "lipsync",
            "out_kind": "video",
            "folder": "audio",
            "node_count": 10,
            "ref_images": 1,
            "ref_audios": 1,
            "tags": ["lipsync", "对口型", "台词"],
            "slots": [
                {"slot_id": "1::image", "node": "1", "class_type": "LoadImage", "key": "image", "kind": "image", "label": "Speaker Frame", "role": "other", "value": "speaker.png"},
                {"slot_id": "2::audio", "node": "2", "class_type": "LoadAudio", "key": "audio", "kind": "audio", "label": "Dialogue Audio", "role": "other", "value": "line_01.wav"},
                {"slot_id": "3::text", "node": "3", "class_type": "TextPrompt", "key": "text", "kind": "text", "label": "Expression Hint", "role": "positive", "value": "natural calm expression"},
            ],
        },
        {
            "key": "studio::upscale-restore-hd",
            "title": "HD Frame Upscale",
            "category": "upscale",
            "out_kind": "image",
            "folder": "post",
            "node_count": 6,
            "ref_images": 1,
            "tags": ["upscale", "超分", "修复"],
            "slots": [
                {"slot_id": "1::image", "node": "1", "class_type": "LoadImage", "key": "image", "kind": "image", "label": "Source Frame", "role": "other", "value": "frame.png"},
                {"slot_id": "2::scale", "node": "2", "class_type": "UpscaleModel", "key": "scale", "kind": "number", "label": "Scale Factor", "role": "other", "value": 2, "min": 1, "max": 4, "step": 1},
            ],
        },
    ]
    result: list[WorkflowTemplate] = []
    for item in specs:
        result.append(
            WorkflowTemplate(
                key=item["key"],
                title=item["title"],
                category=item["category"],
                out_kind=item["out_kind"],
                folder=item["folder"],
                slots=item["slots"],
                node_count=item["node_count"],
                ref_images=item.get("ref_images", 0),
                ref_audios=item.get("ref_audios", 0),
                tags=item.get("tags", []),
                digest=_digest(item, 16),
            )
        )
    return result


class ComicTheaterEngine:
    """In-memory plug-and-play workflow theater, queue scheduler & manifest engine."""

    def __init__(self, storage_path: str | Path | None = None, seed_defaults: bool = True) -> None:
        self.workflows: dict[str, WorkflowTemplate] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.projects: dict[str, dict[str, Any]] = {}
        self._seq: int = 0
        self.storage_path: Path | None = Path(storage_path).resolve() if storage_path else None
        if seed_defaults:
            for wf in _build_default_workflows():
                self.workflows[wf.key] = wf
        if self.storage_path and self.storage_path.exists():
            self.load_snapshot(self.storage_path)

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def snapshot_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": PLUGIN_ID,
            "version": PLUGIN_VERSION,
            "seq": self._seq,
            "workflows": [wf.to_dict() for wf in self.workflows.values()],
            "jobs": list(self.jobs.values()),
            "projects": list(self.projects.values()),
        }

    def save_snapshot(self, path: Path | None = None) -> Path:
        target = path or self.storage_path
        if target is None:
            raise ValueError("storage_path is required to persist state")
        resolved = Path(target).resolve()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.snapshot_dict(), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(dir=str(resolved.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, resolved)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return resolved

    def load_snapshot(self, path: Path) -> None:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self._seq = _clamp_int(raw.get("seq", 0), 0, 0, 10_000_000)
        for item in raw.get("workflows", []):
            if "key" in item and "title" in item:
                self.workflows[item["key"]] = WorkflowTemplate(
                    key=str(item["key"]),
                    title=str(item["title"]),
                    category=str(item.get("category", "other")),
                    out_kind=str(item.get("out_kind", "any")),
                    folder=str(item.get("folder", "")),
                    slots=list(item.get("slots", [])),
                    node_count=_clamp_int(item.get("node_count", 1), 1, 1, 10000),
                    ref_images=_clamp_int(item.get("ref_images", 0), 0, 0, 100),
                    ref_audios=_clamp_int(item.get("ref_audios", 0), 0, 0, 100),
                    tags=[str(t) for t in item.get("tags", [])],
                    digest=str(item.get("digest", "")),
                )
        self.jobs = {j["job_id"]: j for j in raw.get("jobs", []) if "job_id" in j}
        self.projects = {p["project_id"]: p for p in raw.get("projects", []) if "project_id" in p}

    def _maybe_persist(self) -> None:
        if self.storage_path is not None:
            self.save_snapshot(self.storage_path)

    def register_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
        key = str(args.get("key", "")).strip()
        title = str(args.get("title", "")).strip()
        if not key or not title:
            return {"ok": False, "error": "key and title are required"}

        graph = args.get("graph")
        if isinstance(graph, dict):
            report = validate_workflow_graph(graph)
            if not report["valid"]:
                return {"ok": False, "error": "invalid_workflow_graph", "validation": report}
            slots = report["slots"]
            node_count = report["node_count"]
            ref_images = report["ref_images"]
            ref_audios = report["ref_audios"]
            out_kind = str(args.get("out_kind") or report["out_kind"])
        else:
            raw_slots = args.get("slots", [])
            if not isinstance(raw_slots, list) or not raw_slots:
                return {"ok": False, "error": "Provide either a valid 'graph' dict or non-empty 'slots' list"}
            slots = []
            ref_images = 0
            ref_audios = 0
            for idx, raw_s in enumerate(raw_slots):
                if not isinstance(raw_s, dict) or not raw_s.get("key"):
                    return {"ok": False, "error": f"Slot #{idx} missing 'key'"}
                skind = str(raw_s.get("kind", "text")).lower()
                if skind not in SLOT_KINDS:
                    return {"ok": False, "error": f"Invalid slot kind '{skind}'"}
                if skind == "image":
                    ref_images += 1
                elif skind == "audio":
                    ref_audios += 1
                node_id = str(raw_s.get("node", str(idx + 1)))
                skey = str(raw_s["key"])
                slots.append(
                    {
                        "slot_id": f"{node_id}::{skey}",
                        "node": node_id,
                        "class_type": str(raw_s.get("class_type", "CustomNode")),
                        "key": skey,
                        "kind": skind,
                        "label": str(raw_s.get("label", skey)),
                        "role": str(raw_s.get("role", "other")),
                        "value": raw_s.get("value", ""),
                    }
                )
            node_count = _clamp_int(args.get("node_count", len(slots)), len(slots), 1, 10000)
            out_kind = str(args.get("out_kind", "image")).lower()
            report = {"valid": True, "node_count": node_count, "warnings": [], "errors": []}

        if out_kind not in OUTPUT_KINDS:
            out_kind = "any"
        category = str(args.get("category", "")).strip().lower()
        if category not in CATEGORIES:
            category = _infer_category(title, out_kind, ref_images, ref_audios)
        tags = [str(t).strip().lower() for t in args.get("tags", []) if str(t).strip()] if isinstance(args.get("tags"), list) else []
        wf = WorkflowTemplate(
            key=key,
            title=title,
            category=category,
            out_kind=out_kind,
            folder=str(args.get("folder", "custom")).strip(),
            slots=slots,
            node_count=node_count,
            ref_images=ref_images,
            ref_audios=ref_audios,
            tags=tags,
            digest=_digest({"key": key, "title": title, "slots": slots}, 16),
        )
        self.workflows[wf.key] = wf
        self._maybe_persist()
        return {"ok": True, "workflow": wf.to_dict(), "validation": report}

    def list_workflows(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        opts = args or {}
        cat = str(opts.get("category", "")).strip().lower()
        out_kind = str(opts.get("out_kind", "")).strip().lower()
        query = str(opts.get("query", "")).strip().lower()
        items: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        for wf in self.workflows.values():
            counts[wf.category] = counts.get(wf.category, 0) + 1
            if cat and wf.category != cat:
                continue
            if out_kind and wf.out_kind != out_kind:
                continue
            if query:
                hay = f"{wf.key} {wf.title} {wf.folder} {' '.join(wf.tags)}".lower()
                if query not in hay:
                    continue
            items.append(wf.to_dict())
        return {
            "ok": True,
            "total": len(items),
            "category_counts": counts,
            "workflows": items,
        }

    def compile_prompt(self, args: dict[str, Any]) -> dict[str, Any]:
        if str(args.get("mode", "")).lower() == "search_presets":
            kw = str(args.get("query", "")).strip().lower()
            matches: list[dict[str, Any]] = []
            for group, entries in PROMPT_PRESETS.items():
                for entry in entries:
                    hay = f"{group} {entry['title']} {entry['text']} {' '.join(entry['tags'])}".lower()
                    if not kw or kw in hay:
                        matches.append({"group": group, **entry})
            return {"ok": True, "count": len(matches), "presets": matches}

        parts: list[str] = []
        for field_name in ("style", "framing", "camera", "action"):
            val = str(args.get(field_name, "")).strip()
            if val:
                parts.append(val)
        asset_looks = args.get("assets", [])
        if isinstance(asset_looks, list):
            for asset in asset_looks:
                if isinstance(asset, dict):
                    desc = ", ".join(x for x in (str(asset.get("name", "")).strip(), str(asset.get("look", "")).strip()) if x)
                    if desc:
                        parts.append(desc)
                elif str(asset).strip():
                    parts.append(str(asset).strip())

        preset_ids = args.get("preset_ids", [])
        neg_parts: list[str] = []
        custom_neg = str(args.get("negative", "")).strip()
        if custom_neg:
            neg_parts.append(custom_neg)
        if isinstance(preset_ids, list) and preset_ids:
            wanted = {str(p).strip() for p in preset_ids}
            for group, entries in PROMPT_PRESETS.items():
                for entry in entries:
                    if entry["id"] in wanted:
                        if group == "negative":
                            neg_parts.append(entry["text"])
                        else:
                            parts.append(entry["text"])

        if not parts:
            return {"ok": False, "error": "Provide at least one prompt component (action, style, framing, assets, or preset_ids)"}
        if not neg_parts:
            neg_parts.append(PROMPT_PRESETS["negative"][0]["text"])
        positive = ", ".join(parts)
        negative = ", ".join(neg_parts)
        return {
            "ok": True,
            "positive": positive,
            "negative": negative,
            "token_estimate": max(1, len(positive.split()) + len(negative.split())),
            "digest": _digest({"positive": positive, "negative": negative}, 12),
        }

    def _validate_params(self, wf: WorkflowTemplate, params: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        slot_by_id = {s["slot_id"]: s for s in wf.slots}
        resolved: dict[str, Any] = {s["slot_id"]: s["value"] for s in wf.slots}
        errors: list[str] = []
        for k, val in params.items():
            if k not in slot_by_id:
                errors.append(f"Unknown slot parameter: {k}")
                continue
            spec = slot_by_id[k]
            if spec["kind"] == "number":
                try:
                    num = float(val)
                except (TypeError, ValueError):
                    errors.append(f"Slot '{k}' requires a numeric value")
                    continue
                if "min" in spec and num < spec["min"]:
                    errors.append(f"Slot '{k}' value {num} below minimum {spec['min']}")
                if "max" in spec and num > spec["max"]:
                    errors.append(f"Slot '{k}' value {num} above maximum {spec['max']}")
                resolved[k] = num
            elif spec["kind"] == "option" and spec.get("options"):
                if str(val) not in [str(o) for o in spec["options"]]:
                    errors.append(f"Slot '{k}' must be one of {spec['options']}")
                    continue
                resolved[k] = str(val)
            else:
                resolved[k] = val
        return resolved, errors

    def submit_job(self, args: dict[str, Any]) -> dict[str, Any]:
        wf_key = str(args.get("workflow_key", "")).strip()
        if wf_key not in self.workflows:
            return {"ok": False, "error": f"Unknown workflow_key: {wf_key}"}
        wf = self.workflows[wf_key]
        raw_params = dict(args.get("params", {})) if isinstance(args.get("params"), dict) else {}

        # Convenience shorthand: fill first positive text slot when 'prompt' is provided
        if "prompt" in args and str(args["prompt"]).strip():
            pos_slot = next((s for s in wf.slots if s["kind"] == "text" and s.get("role") == "positive"), None)
            if pos_slot is not None and pos_slot["slot_id"] not in raw_params:
                raw_params[pos_slot["slot_id"]] = str(args["prompt"]).strip()

        resolved_params, param_errors = self._validate_params(wf, raw_params)
        if param_errors:
            return {"ok": False, "error": "invalid_params", "details": param_errors}

        job_id = self._next_id("run")
        shot_id = str(args.get("shot_id", "")).strip()
        job: dict[str, Any] = {
            "job_id": job_id,
            "workflow_key": wf.key,
            "workflow_title": wf.title,
            "category": wf.category,
            "out_kind": wf.out_kind,
            "shot_id": shot_id,
            "params": resolved_params,
            "status": "queued",
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "artifacts": [],
            "digest": _digest({"wf": wf.key, "params": resolved_params, "shot": shot_id}, 16),
        }
        self.jobs[job_id] = job

        if bool(args.get("execute", False)):
            return self.control_queue({"action": "complete", "job_id": job_id})

        self._maybe_persist()
        return {"ok": True, "job": job}

    def control_queue(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "list")).strip().lower()
        if action == "list":
            status_filter = str(args.get("status", "")).strip().lower()
            items = [j for j in self.jobs.values() if not status_filter or j["status"] == status_filter]
            counts = {st: 0 for st in JOB_STATES}
            for j in self.jobs.values():
                counts[j["status"]] = counts.get(j["status"], 0) + 1
            return {"ok": True, "count": len(items), "status_counts": counts, "jobs": items}

        if action == "run_next":
            pending = [j for j in self.jobs.values() if j["status"] == "queued"]
            if not pending:
                return {"ok": True, "message": "Queue is empty", "processed": 0}
            return self.control_queue({"action": "complete", "job_id": pending[0]["job_id"]})

        job_id = str(args.get("job_id", "")).strip()
        if not job_id or job_id not in self.jobs:
            return {"ok": False, "error": f"Unknown job_id: {job_id}"}
        job = self.jobs[job_id]

        if action == "start":
            if job["status"] != "queued":
                return {"ok": False, "error": f"Cannot start job in state '{job['status']}'"}
            job["status"] = "running"
            job["updated_at"] = _utc_now()
        elif action == "cancel":
            if job["status"] in {"success", "error"}:
                return {"ok": False, "error": f"Cannot cancel finished job in state '{job['status']}'"}
            job["status"] = "canceled"
            job["updated_at"] = _utc_now()
        elif action == "fail":
            job["status"] = "error"
            job["error"] = str(args.get("error", "Simulated runner failure"))
            job["updated_at"] = _utc_now()
        elif action == "complete":
            if job["status"] == "canceled":
                return {"ok": False, "error": "Cannot complete a canceled job"}
            ext = _EXT_MAP.get(job["out_kind"], "bin")
            filename = f"{job['job_id']}_{job['category']}.{ext}"
            artifact = {
                "artifact_id": self._next_id("art"),
                "kind": job["out_kind"],
                "filename": filename,
                "uri": f"virtual://theater/output/{filename}",
                "checksum": _digest({"job": job["job_id"], "digest": job["digest"]}, 20),
                "simulated": True,
            }
            job["status"] = "success"
            job["artifacts"] = [artifact]
            job["updated_at"] = _utc_now()
        else:
            return {"ok": False, "error": f"Unsupported queue action: {action}"}

        self._maybe_persist()
        return {"ok": True, "job": job}

    def manifest_ops(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "status")).strip().lower()
        if action == "status":
            return {
                "ok": True,
                "plugin_id": PLUGIN_ID,
                "version": PLUGIN_VERSION,
                "workflow_count": len(self.workflows),
                "job_count": len(self.jobs),
                "project_count": len(self.projects),
                "persistence_enabled": self.storage_path is not None,
            }

        if action == "create_project":
            title = str(args.get("title", "")).strip()
            if not title:
                return {"ok": False, "error": "title is required"}
            pid = str(args.get("project_id") or self._next_id("prj")).strip()
            project = {
                "project_id": pid,
                "title": title,
                "style": str(args.get("style", "cinematic anime")),
                "ratio": str(args.get("ratio", "9:16")),
                "assets": [],
                "shots": [],
                "created_at": _utc_now(),
                "updated_at": _utc_now(),
            }
            self.projects[pid] = project
            self._maybe_persist()
            return {"ok": True, "project": project}

        pid = str(args.get("project_id", "")).strip()
        if pid not in self.projects:
            return {"ok": False, "error": f"Unknown project_id: {pid}"}
        project = self.projects[pid]

        if action == "add_asset":
            name = str(args.get("name", "")).strip()
            kind = str(args.get("kind", "character")).strip().lower()
            if not name or kind not in ASSET_KINDS:
                return {"ok": False, "error": f"Valid name and kind in {list(ASSET_KINDS)} required"}
            asset = {
                "asset_id": self._next_id(kind[0].upper()),
                "kind": kind,
                "name": name,
                "look": str(args.get("look", "")).strip(),
                "workflow_key": str(args.get("workflow_key", "")).strip(),
            }
            project["assets"].append(asset)
            project["updated_at"] = _utc_now()
            self._maybe_persist()
            return {"ok": True, "asset": asset}

        if action == "add_shot":
            action_text = str(args.get("shot_action", "")).strip()
            if not action_text:
                return {"ok": False, "error": "shot_action is required"}
            wf_key = str(args.get("workflow_key", "studio::i2v-first-frame")).strip()
            shot = {
                "shot_id": self._next_id("shot"),
                "index": len(project["shots"]) + 1,
                "framing": str(args.get("framing", "medium")),
                "move": str(args.get("move", "push_in")),
                "seconds": _clamp_float(args.get("seconds", 4.0), 4.0, 0.5, 60.0),
                "action": action_text,
                "dialogue": str(args.get("dialogue", "")).strip(),
                "refs": list(args.get("refs", [])) if isinstance(args.get("refs"), list) else [],
                "workflow_key": wf_key,
            }
            project["shots"].append(shot)
            project["updated_at"] = _utc_now()
            self._maybe_persist()
            return {"ok": True, "shot": shot}

        if action == "export_manifest":
            clips: list[dict[str, Any]] = []
            cursor = 0.0
            for shot in project["shots"]:
                linked_jobs = [
                    j for j in self.jobs.values() if j["shot_id"] == shot["shot_id"] and j["status"] == "success"
                ]
                latest_art = linked_jobs[-1]["artifacts"][0] if linked_jobs and linked_jobs[-1]["artifacts"] else None
                dur = float(shot["seconds"])
                clips.append(
                    {
                        "shot_id": shot["shot_id"],
                        "index": shot["index"],
                        "start_sec": round(cursor, 2),
                        "duration_sec": dur,
                        "framing": shot["framing"],
                        "move": shot["move"],
                        "workflow_key": shot["workflow_key"],
                        "artifact": latest_art,
                    }
                )
                cursor += dur
            manifest = {
                "ok": True,
                "manifest_version": "1.0",
                "project_id": project["project_id"],
                "title": project["title"],
                "style": project["style"],
                "ratio": project["ratio"],
                "asset_count": len(project["assets"]),
                "shot_count": len(project["shots"]),
                "total_duration_sec": round(cursor, 2),
                "completed_shots": sum(1 for c in clips if c["artifact"] is not None),
                "timeline": clips,
                "generated_at": _utc_now(),
            }
            manifest["digest"] = _digest(manifest, 20)
            return manifest

        return {"ok": False, "error": f"Unsupported manifest action: {action}"}


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "theater_workflow_register",
        "description": "Validate and register a ComfyUI-compatible node graph or slot template with DAG cycle checks and semantic slot extraction.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "title": {"type": "string"},
                "category": {"type": "string", "enum": list(CATEGORIES)},
                "out_kind": {"type": "string", "enum": list(OUTPUT_KINDS)},
                "folder": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "graph": {"type": "object"},
                "slots": {"type": "array"},
            },
            "required": ["key", "title"],
        },
    },
    {
        "name": "theater_workflow_list",
        "description": "List and filter registered plug-and-play workflows by category, output kind, or search query.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string"},
                "out_kind": {"type": "string"},
                "query": {"type": "string"},
            },
        },
    },
    {
        "name": "theater_prompt_compile",
        "description": "Compile shot/asset positive and negative prompts from framing, camera, asset descriptions, and curated preset tags, or search presets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["compile", "search_presets"], "default": "compile"},
                "query": {"type": "string"},
                "style": {"type": "string"},
                "framing": {"type": "string"},
                "camera": {"type": "string"},
                "action": {"type": "string"},
                "negative": {"type": "string"},
                "assets": {"type": "array"},
                "preset_ids": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "theater_queue_submit",
        "description": "Validate slot overrides and enqueue a workflow run job with optional immediate execution via the mockable local runner.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow_key": {"type": "string"},
                "shot_id": {"type": "string"},
                "prompt": {"type": "string"},
                "params": {"type": "object"},
                "execute": {"type": "boolean", "default": False},
            },
            "required": ["workflow_key"],
        },
    },
    {
        "name": "theater_queue_control",
        "description": "Inspect or transition queued workflow jobs (list, start, complete, fail, cancel, run_next).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "start", "complete", "fail", "cancel", "run_next"], "default": "list"},
                "job_id": {"type": "string"},
                "status": {"type": "string"},
                "error": {"type": "string"},
            },
        },
    },
    {
        "name": "theater_manifest_export",
        "description": "Manage comic projects, assets, and storyboard shots, and export a digest-verified media timeline manifest.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "create_project", "add_asset", "add_shot", "export_manifest"], "default": "status"},
                "project_id": {"type": "string"},
                "title": {"type": "string"},
                "style": {"type": "string"},
                "ratio": {"type": "string"},
                "name": {"type": "string"},
                "kind": {"type": "string", "enum": list(ASSET_KINDS)},
                "look": {"type": "string"},
                "shot_action": {"type": "string"},
                "framing": {"type": "string"},
                "move": {"type": "string"},
                "seconds": {"type": "number"},
                "dialogue": {"type": "string"},
                "refs": {"type": "array", "items": {"type": "string"}},
                "workflow_key": {"type": "string"},
            },
        },
    },
]

_DEFAULT_ENGINE = ComicTheaterEngine()


def handle_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    engine: ComicTheaterEngine | None = None,
) -> dict[str, Any]:
    """Dispatch an MCP tool call to the Comic Theater engine."""
    args = arguments if isinstance(arguments, dict) else {}
    target = engine if engine is not None else _DEFAULT_ENGINE
    if name == "theater_workflow_register":
        return target.register_workflow(args)
    if name == "theater_workflow_list":
        return target.list_workflows(args)
    if name == "theater_prompt_compile":
        return target.compile_prompt(args)
    if name == "theater_queue_submit":
        return target.submit_job(args)
    if name == "theater_queue_control":
        return target.control_queue(args)
    if name == "theater_manifest_export":
        return target.manifest_ops(args)
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Comic Theater CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON string of tool arguments.")
    parser.add_argument("--store", type=str, default=None, help="Optional JSON snapshot file path.")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0

    if not parsed.tool:
        parser.error("Provide --list-tools or --tool <name>")

    try:
        tool_args = json.loads(parsed.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"Invalid --args JSON: {exc}"}, ensure_ascii=False))
        return 2

    if not isinstance(tool_args, dict):
        print(json.dumps({"ok": False, "error": "--args must decode to a JSON object"}, ensure_ascii=False))
        return 2

    engine = ComicTheaterEngine(storage_path=parsed.store) if parsed.store else _DEFAULT_ENGINE
    result = handle_tool(parsed.tool, tool_args, engine=engine)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", False) else 1


if __name__ == "__main__":
    sys.exit(main())
