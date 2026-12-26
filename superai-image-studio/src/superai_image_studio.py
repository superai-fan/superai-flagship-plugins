"""SuperAI Multi-Channel Image Studio Engine.

Pure Python 3.12 stdlib implementation with zero external HTTP calls:
- Pluggable multi-channel request-shaping adapters (txt2img, img2img, mask edit)
- Aspect-ratio and resolution-tier pixel calculator (with 4K square total-pixel cap)
- Infinite node-graph canvas store with annotation cards, file safety filter, and DAG check
- Bilingual prompt template library with favorites and slot interpolation
- Ecommerce product-set shot planner anchored on a hero reference image
- Canvas skill pipeline (prompt polish, reverse prompt, layer split, content extract)
- Declarative skill manifest validator with secret masking
- Generation job lineage tracking and deterministic stateful CLI/MCP interface
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

PLUGIN_ID = "superai-image-studio"
ALLOWED_MODES = frozenset({"txt2img", "img2img", "mask_edit"})
ALLOWED_NODE_TYPES = frozenset({"image", "prompt", "annotation", "config", "layer", "file"})
ALLOWED_TIERS = frozenset({"auto", "1K", "2K", "4K"})
ALLOWED_SKILL_FIELD_TYPES = frozenset({"string", "secret", "boolean", "number", "select"})
MAX_SKILL_FIELDS = 32
MAX_SKILL_STEPS = 16
MAX_FILE_BYTES = 50 * 1024 * 1024
DEFAULT_WORKSPACE_ID = "studio-default"

# Blocked self-executing file suffixes for canvas file nodes
BLOCKED_FILE_SUFFIXES = frozenset({
    "exe", "com", "scr", "pif", "cpl", "msi", "msp", "dll", "sys",
    "bat", "cmd", "ps1", "psm1", "vbs", "vbe", "js", "mjs", "cjs",
    "jse", "wsf", "wsh", "hta", "jar", "apk", "app", "sh", "bash",
    "reg", "lnk", "html", "htm", "xhtml", "svg",
})

_BUZZWORD_RE = re.compile(
    r"\b(?:ultra\s*hd|8k|4k\s*uhd|masterpiece|best\s*quality|trending\s*on\s*artstation|hyperdetailed)\b"
    r"|高清|8K|杰作|超清|最佳画质|极致细节",
    re.IGNORECASE,
)
_SLOT_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
_SKILL_FIELD_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

PIXEL_MATRIX: dict[str, dict[str, tuple[int, int]]] = {
    "1:1":  {"1K": (1024, 1024), "2K": (2048, 2048), "4K": (2880, 2880)},
    "16:9": {"1K": (1280, 720),  "2K": (2560, 1440), "4K": (3840, 2160)},
    "9:16": {"1K": (720, 1280),  "2K": (1440, 2560), "4K": (2160, 3840)},
    "4:3":  {"1K": (1152, 864),  "2K": (2304, 1728), "4K": (3200, 2400)},
    "3:4":  {"1K": (864, 1152),  "2K": (1728, 2304), "4K": (2400, 3200)},
    "3:2":  {"1K": (1248, 832),  "2K": (2496, 1664), "4K": (3456, 2304)},
    "2:3":  {"1K": (832, 1248),  "2K": (1664, 2496), "4K": (2304, 3456)},
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stable_id(prefix: str, seed: str) -> str:
    digest = hashlib.sha256(seed.encode("utf-8", errors="replace")).hexdigest()[:8]
    return f"{prefix}-{digest}"


def resolve_pixel_size(aspect_ratio: str = "1:1", tier: str = "1K") -> dict[str, Any]:
    """Compute exact output pixel dimensions with a 4K square total-pixel cap."""
    ar = aspect_ratio.strip() if aspect_ratio else "1:1"
    norm_tier = tier.strip() if tier else "1K"
    if norm_tier == "auto":
        return {"aspect_ratio": ar, "tier": "auto", "width": None, "height": None, "size_token": "auto"}
    if norm_tier not in ALLOWED_TIERS:
        raise ValueError(f"Unsupported resolution tier '{tier}'; expected one of {sorted(ALLOWED_TIERS)}")
    if ar == "auto":
        return {"aspect_ratio": "auto", "tier": norm_tier, "width": None, "height": None, "size_token": "auto"}
    if ar not in PIXEL_MATRIX:
        raise ValueError(f"Unsupported aspect ratio '{aspect_ratio}'; expected one of {sorted(PIXEL_MATRIX)}")
    width, height = PIXEL_MATRIX[ar][norm_tier]
    return {
        "aspect_ratio": ar,
        "tier": norm_tier,
        "width": width,
        "height": height,
        "size_token": f"{width}x{height}",
        "total_pixels": width * height,
    }


@dataclass(frozen=True)
class AdapterProfile:
    """Declarative request-shaping adapter definition (no network I/O)."""

    adapter_id: str
    display_name: str
    display_name_zh: str
    endpoint_kind: str
    supports_mask: bool
    supports_reference_images: bool
    supports_watermark_toggle: bool
    supports_prompt_extend: bool
    size_vocabulary: str
    default_models: tuple[str, ...]
    prompt_char_limit: int = 4000

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["default_models"] = list(self.default_models)
        return payload


CHANNEL_ADAPTERS: dict[str, AdapterProfile] = {
    "standard-image-v1": AdapterProfile(
        adapter_id="standard-image-v1",
        display_name="Standard Images Protocol",
        display_name_zh="标准图像协议渠道",
        endpoint_kind="images_api",
        supports_mask=True,
        supports_reference_images=True,
        supports_watermark_toggle=False,
        supports_prompt_extend=False,
        size_vocabulary="pixel_cross",
        default_models=("studio-image-2.5", "studio-image-2.0"),
        prompt_char_limit=4000,
    ),
    "unified-edit-v1": AdapterProfile(
        adapter_id="unified-edit-v1",
        display_name="Unified Generate & Edit",
        display_name_zh="生成编辑一体协议",
        endpoint_kind="unified_generations",
        supports_mask=False,
        supports_reference_images=True,
        supports_watermark_toggle=True,
        supports_prompt_extend=False,
        size_vocabulary="pixel_cross",
        default_models=("fusion-draw-5-pro", "fusion-draw-5"),
        prompt_char_limit=3000,
    ),
    "aspect-catalog-v1": AdapterProfile(
        adapter_id="aspect-catalog-v1",
        display_name="Aspect & Tier Native",
        display_name_zh="比例档位原生协议",
        endpoint_kind="aspect_native",
        supports_mask=False,
        supports_reference_images=True,
        supports_watermark_toggle=False,
        supports_prompt_extend=False,
        size_vocabulary="aspect_tier",
        default_models=("chroma-pro-v2", "chroma-lite-v2"),
        prompt_char_limit=2500,
    ),
    "multimodal-native-v1": AdapterProfile(
        adapter_id="multimodal-native-v1",
        display_name="Multimodal Message Blocks",
        display_name_zh="多模态消息块协议",
        endpoint_kind="multimodal_blocks",
        supports_mask=False,
        supports_reference_images=True,
        supports_watermark_toggle=True,
        supports_prompt_extend=True,
        size_vocabulary="pixel_star",
        default_models=("vision-artisan-3", "vision-artisan-2"),
        prompt_char_limit=2000,
    ),
    "chat-bridge-v1": AdapterProfile(
        adapter_id="chat-bridge-v1",
        display_name="Gateway Chat Bridge",
        display_name_zh="统一网关对话桥接",
        endpoint_kind="chat_bridge",
        supports_mask=False,
        supports_reference_images=True,
        supports_watermark_toggle=False,
        supports_prompt_extend=False,
        size_vocabulary="pixel_cross",
        default_models=("gateway-image-fast",),
        prompt_char_limit=4000,
    ),
}


@dataclass(frozen=True)
class PromptTemplate:
    """Built-in bilingual reusable prompt case template."""

    template_id: str
    category: str
    title_en: str
    title_zh: str
    aspect_ratio: str
    prompt_en: str
    prompt_zh: str
    slots: tuple[str, ...]
    tags: tuple[str, ...]

    def to_dict(self, favorite: bool = False) -> dict[str, Any]:
        return {
            "template_id": self.template_id,
            "category": self.category,
            "title_en": self.title_en,
            "title_zh": self.title_zh,
            "aspect_ratio": self.aspect_ratio,
            "prompt_en": self.prompt_en,
            "prompt_zh": self.prompt_zh,
            "slots": list(self.slots),
            "tags": list(self.tags),
            "favorite": favorite,
        }


BUILTIN_TEMPLATES: list[PromptTemplate] = [
    PromptTemplate(
        template_id="tpl-product-hero",
        category="product",
        title_en="Minimalist Studio Hero Shot",
        title_zh="极简影棚主图",
        aspect_ratio="1:1",
        prompt_en=(
            "Commercial studio photograph of {{subject}}, centered on matte off-white pedestal, "
            "soft key light at 45 degrees with crisp rim separation, subtle contact shadow, "
            "{{palette}} color palette, 85mm lens, shallow depth of field, clean negative space."
        ),
        prompt_zh=(
            "{{subject}}商业影棚主图，居中摆放于哑光米白展台，45度柔和主光搭配利落轮廓光，"
            "自然接触阴影，{{palette}}配色，85mm焦段浅景深，四周保留干净负空间。"
        ),
        slots=("subject", "palette"),
        tags=("product", "studio", "hero", "主图", "棚拍"),
    ),
    PromptTemplate(
        template_id="tpl-editorial-poster",
        category="poster",
        title_en="Swiss Grid Editorial Poster",
        title_zh="瑞士网格海报版式",
        aspect_ratio="3:4",
        prompt_en=(
            "Minimalist Swiss-grid poster featuring {{subject}}, strong asymmetric typography zone at top, "
            "{{palette}} flat inks on warm uncoated paper grain, crisp geometric accent lines, "
            "{{lighting}} mood, print-ready composition."
        ),
        prompt_zh=(
            "极简瑞士网格风格海报，主体为{{subject}}，顶部预留非对称大标题排版区，"
            "暖调特种纸肌理与{{palette}}平涂油墨，几何细线分割，{{lighting}}氛围。"
        ),
        slots=("subject", "palette", "lighting"),
        tags=("poster", "typography", "grid", "海报", "版式"),
    ),
    PromptTemplate(
        template_id="tpl-handdrawn-story",
        category="illustration",
        title_en="Ink & Wash Concept Sketch",
        title_zh="手绘钢笔淡彩概念图",
        aspect_ratio="4:3",
        prompt_en=(
            "Architectural ink-and-wash illustration of {{subject}}, fine technical pen linework, "
            "translucent watercolor wash in {{palette}}, visible cold-press paper texture, "
            "balanced daylight shadows, expressive hand-drawn annotations."
        ),
        prompt_zh=(
            "{{subject}}钢笔淡彩概念插画，细腻针管笔线条，{{palette}}透明水彩晕染，"
            "冷压水彩纸肌理，自然日光阴影，边缘带少量手绘标注线。"
        ),
        slots=("subject", "palette"),
        tags=("illustration", "sketch", "handdrawn", "插画", "手绘"),
    ),
    PromptTemplate(
        template_id="tpl-lifestyle-scene",
        category="product",
        title_en="Sunlit Lifestyle Scene",
        title_zh="自然光场景氛围图",
        aspect_ratio="4:3",
        prompt_en=(
            "Candid lifestyle photography placing {{subject}} on a travertine table near a linen curtain, "
            "{{lighting}} window beams casting botanical shadows, tactile natural materials, "
            "50mm prime lens, warm documentary grading."
        ),
        prompt_zh=(
            "自然光生活方式实拍，{{subject}}置于洞石桌面，旁有亚麻窗帘与绿植投影，"
            "{{lighting}}斜射入窗，50mm定焦镜头，克制温暖的纪实色调。"
        ),
        slots=("subject", "lighting"),
        tags=("lifestyle", "scene", "natural-light", "场景图", "自然光"),
    ),
    PromptTemplate(
        template_id="tpl-ui-concept",
        category="ui-mockup",
        title_en="Monochrome Interface Showcase",
        title_zh="极简黑白界面展示",
        aspect_ratio="16:9",
        prompt_en=(
            "Overhead flat-lay presentation of {{subject}} displayed on a thin aluminum slate frame, "
            "crisp monochrome UI with subtle green metric indicator, neutral stone desk backdrop, "
            "diffused studio lighting, razor-sharp screen geometry."
        ),
        prompt_zh=(
            "俯拍平铺展示{{subject}}，超薄铝合金边框屏幕呈现极简黑白界面与少量绿色指标点缀，"
            "浅灰石材桌面背景，均匀漫射柔光，屏幕边缘锐利。"
        ),
        slots=("subject",),
        tags=("ui", "mockup", "minimalist", "界面", "展示"),
    ),
    PromptTemplate(
        template_id="tpl-macro-texture",
        category="editorial",
        title_en="Material Macro Close-Up",
        title_zh="材质微距特写",
        aspect_ratio="1:1",
        prompt_en=(
            "Extreme macro studio photograph highlighting the texture and craftsmanship of {{subject}}, "
            "raking side light revealing micro-grain, {{palette}} tonal harmony, 100mm macro lens, "
            "controlled falloff into smooth neutral background."
        ),
        prompt_zh=(
            "{{subject}}微距工艺特写，低角度掠射侧光突出细微肌理与边缘倒角，"
            "{{palette}}柔和影调过渡，100mm微距镜头，景深自然虚化至中性背景。"
        ),
        slots=("subject", "palette"),
        tags=("macro", "detail", "texture", "细节图", "材质"),
    ),
]


@dataclass
class CanvasNode:
    """Single node on the infinite node-graph studio canvas."""

    node_id: str
    node_type: str
    title: str
    x: float
    y: float
    width: float = 220.0
    height: float = 140.0
    data: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CanvasNode:
        return cls(**raw)


@dataclass
class CanvasEdge:
    """Directed edge linking two canvas nodes."""

    edge_id: str
    source_id: str
    target_id: str
    relation: str = "feeds"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CanvasEdge:
        return cls(**raw)


@dataclass
class GenerationJob:
    """Recorded shaped generation job supporting lineage and multi-model comparison."""

    job_id: str
    group_id: str
    channel_id: str
    model: str
    mode: str
    prompt: str
    aspect_ratio: str
    tier: str
    size_spec: dict[str, Any]
    shaped_payload: dict[str, Any]
    parent_job_id: str | None = None
    reference_count: int = 0
    has_mask: bool = False
    warnings: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> GenerationJob:
        return cls(**raw)


def _check_file_safety(filename: str, size_bytes: int) -> None:
    if size_bytes < 0:
        raise ValueError("file size_bytes must be non-negative")
    if size_bytes > MAX_FILE_BYTES:
        raise ValueError(f"file exceeds maximum canvas asset limit ({MAX_FILE_BYTES} bytes)")
    clean = filename.strip()
    if not clean or ".." in clean or "/" in clean or "\\" in clean:
        raise ValueError(f"unsafe file name: '{filename}'")
    suffix = Path(clean).suffix.lstrip(".").lower()
    if suffix in BLOCKED_FILE_SUFFIXES:
        raise ValueError(f"blocked self-executing file extension '.{suffix}'")


def validate_skill_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Validate a declarative canvas skill configuration manifest (version 1)."""
    if not isinstance(manifest, dict):
        return {"valid": False, "errors": ["manifest must be a JSON object"], "fields": [], "steps_count": 0}
    errors: list[str] = []
    if manifest.get("version") != 1:
        return {
            "valid": False,
            "errors": [f"unsupported manifest version '{manifest.get('version')}'; expected 1"],
            "fields": [],
            "steps_count": 0,
        }
    raw_fields = manifest.get("fields", [])
    if not isinstance(raw_fields, list):
        errors.append("'fields' must be a list")
        raw_fields = []
    if len(raw_fields) > MAX_SKILL_FIELDS:
        errors.append(f"field count {len(raw_fields)} exceeds cap ({MAX_SKILL_FIELDS})")

    seen_ids: set[str] = set()
    normalized_fields: list[dict[str, Any]] = []
    for idx, fld in enumerate(raw_fields[:MAX_SKILL_FIELDS]):
        if not isinstance(fld, dict):
            errors.append(f"fields[{idx}] must be an object")
            continue
        fid = str(fld.get("id", "")).strip()
        if not _SKILL_FIELD_ID_RE.match(fid):
            errors.append(f"fields[{idx}].id '{fid}' is invalid")
            continue
        if fid in seen_ids:
            errors.append(f"duplicate field id '{fid}'")
            continue
        seen_ids.add(fid)
        ftype = str(fld.get("type", "string")).strip().lower()
        if ftype not in ALLOWED_SKILL_FIELD_TYPES:
            errors.append(f"fields[{idx}].type '{ftype}' is unsupported")
            continue
        expose = False if ftype == "secret" else bool(fld.get("expose", False))
        default_val = fld.get("default")
        if ftype == "secret" and default_val:
            default_val = "•••"
            errors.append(f"secret field '{fid}' should not declare a plain default value")
        normalized_fields.append(
            {
                "id": fid,
                "label": str(fld.get("label") or fid),
                "type": ftype,
                "required": bool(fld.get("required", False)),
                "expose": expose,
                "redacted": ftype == "secret",
                "default": default_val,
            }
        )

    raw_apply = manifest.get("apply", [])
    if not isinstance(raw_apply, list):
        errors.append("'apply' must be a list")
        raw_apply = []
    if len(raw_apply) > MAX_SKILL_STEPS:
        errors.append(f"apply step count {len(raw_apply)} exceeds cap ({MAX_SKILL_STEPS})")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "fields": normalized_fields,
        "steps_count": len(raw_apply),
        "note": str(manifest.get("note", ""))[:300],
    }


def _polish_prompt(prompt: str, language: str = "en") -> dict[str, Any]:
    """Strip empty buzzwords and augment with concrete camera, light, and material cues."""
    cleaned = _BUZZWORD_RE.sub("", prompt)
    cleaned = re.sub(r"[,\s，；;]{2,}", ", ", cleaned).strip(" ,，；;")
    removed = _BUZZWORD_RE.findall(prompt)
    if language == "zh":
        suffix = "，明确主光方向与阴影过渡，交代主体材质肌理与景别焦段，保留干净构图留白。"
        if "光" not in cleaned and "焦" not in cleaned:
            polished = f"{cleaned}{suffix}" if cleaned else f"主体清晰居中{suffix}"
        else:
            polished = cleaned
    else:
        suffix = ", soft directional key light with subtle contact shadows, tactile material finish, 50mm lens depth, balanced negative space."
        if "light" not in cleaned.lower() and "lens" not in cleaned.lower():
            polished = f"{cleaned}{suffix}" if cleaned else f"Centered subject{suffix}"
        else:
            polished = cleaned
    return {
        "original": prompt,
        "polished": polished,
        "removed_buzzwords": removed,
        "char_count": len(polished),
    }


def _reverse_prompt(
    subject: str,
    visual_notes: dict[str, Any] | None = None,
    detail: str = "standard",
    language: str = "en",
) -> dict[str, Any]:
    """Synthesize a concrete, reusable prompt from structured image observations."""
    if detail not in {"concise", "standard", "detailed"}:
        raise ValueError("detail must be one of: 'concise', 'standard', 'detailed'")
    notes = visual_notes or {}
    lens = str(notes.get("lens", "50mm prime, f/2.8"))
    lighting = str(notes.get("lighting", "soft side daylight"))
    palette = str(notes.get("palette", "warm neutral stone and charcoal"))
    material = str(notes.get("material", "matte ceramic and brushed metal"))
    medium = str(notes.get("medium", "editorial photography"))
    text_on_image = str(notes.get("text_on_image", "")).strip()
    override = str(notes.get("requirement", "")).strip()

    if language == "zh":
        parts = [f"{medium}，主体为{subject}"]
        if detail in {"standard", "detailed"}:
            parts.append(f"光线为{lighting}，材质呈现{material}，配色以{palette}为主")
        if detail == "detailed":
            parts.append(f"镜头规格{lens}，构图保持清晰层次与负空间")
        if text_on_image:
            parts.append(f"画面原样保留文字「{text_on_image}」并维持原排版位置")
        if override:
            parts.append(f"额外要求：{override}")
        prompt = "；".join(parts) + "。"
    else:
        parts = [f"{medium} depicting {subject}"]
        if detail in {"standard", "detailed"}:
            parts.append(f"{lighting}, {material} surface texture, {palette} palette")
        if detail == "detailed":
            parts.append(f"shot on {lens}, balanced foreground-to-background separation")
        if text_on_image:
            parts.append(f'verbatim on-image text "{text_on_image}" in original layout position')
        if override:
            parts.append(f"constraint: {override}")
        prompt = ", ".join(parts) + "."
    return {"prompt": prompt, "detail": detail, "language": language, "char_count": len(prompt)}


class ImageStudioEngine:
    """Stateful multi-channel image studio and infinite node-graph canvas engine."""

    def __init__(self, workspace_id: str = DEFAULT_WORKSPACE_ID) -> None:
        self.workspace_id = workspace_id
        self._nodes: dict[str, CanvasNode] = {}
        self._edges: dict[str, CanvasEdge] = {}
        self._favorites: set[str] = set()
        self._jobs: list[GenerationJob] = []
        self._job_index: dict[str, GenerationJob] = {}
        self._seq = 1
        self._seed_default_canvas()

    def _next_id(self, prefix: str) -> str:
        val = f"{prefix}-{self._seq:04d}"
        self._seq += 1
        return val

    def _seed_default_canvas(self) -> None:
        prompt_node = CanvasNode(
            node_id="node-0001",
            node_type="prompt",
            title="Hero Concept",
            x=60.0,
            y=90.0,
            data={"text": "Matte ceramic pour-over kettle on travertine counter, morning rim light."},
        )
        cfg_node = CanvasNode(
            node_id="node-0002",
            node_type="config",
            title="Standard 16:9 / 2K",
            x=340.0,
            y=90.0,
            data={"channel_id": "standard-image-v1", "model": "studio-image-2.5", "aspect_ratio": "16:9", "tier": "2K"},
        )
        img_node = CanvasNode(
            node_id="node-0003",
            node_type="image",
            title="Output Preview",
            x=620.0,
            y=90.0,
            data={"width": 2560, "height": 1440, "mode": "txt2img", "layers": ["background", "subject"]},
        )
        ann_node = CanvasNode(
            node_id="node-0004",
            node_type="annotation",
            title="Lighting Note",
            x=620.0,
            y=280.0,
            width=220.0,
            height=96.0,
            data={"target_node_id": "node-0003", "note": "Keep spout reflection crisp; soften backdrop falloff."},
        )
        self._nodes = {n.node_id: n for n in (prompt_node, cfg_node, img_node, ann_node)}
        e1 = CanvasEdge(edge_id="edge-0001", source_id="node-0001", target_id="node-0002", relation="prompts")
        e2 = CanvasEdge(edge_id="edge-0002", source_id="node-0002", target_id="node-0003", relation="renders")
        e3 = CanvasEdge(edge_id="edge-0003", source_id="node-0003", target_id="node-0004", relation="annotates")
        self._edges = {e.edge_id: e for e in (e1, e2, e3)}
        self._seq = 5

    # ---- Multi-channel request shaping -------------------------------------

    def shape_request(
        self,
        channel_id: str,
        prompt: str,
        model: str | None = None,
        mode: str = "txt2img",
        aspect_ratio: str = "1:1",
        tier: str = "1K",
        reference_images: list[str] | None = None,
        has_mask: bool = False,
        watermark: bool | None = None,
        prompt_extend: bool | None = None,
        parent_job_id: str | None = None,
        group_id: str | None = None,
    ) -> dict[str, Any]:
        """Shape a normalized generation request according to the target adapter contract."""
        adapter = CHANNEL_ADAPTERS.get(channel_id)
        if adapter is None:
            raise ValueError(f"Unknown channel_id '{channel_id}'; expected one of {sorted(CHANNEL_ADAPTERS)}")
        norm_mode = mode.strip().lower()
        if norm_mode not in ALLOWED_MODES:
            raise ValueError(f"Unsupported mode '{mode}'; expected one of {sorted(ALLOWED_MODES)}")
        if not prompt or not prompt.strip():
            raise ValueError("prompt must be a non-empty string")
        refs = [r for r in (reference_images or []) if isinstance(r, str) and r.strip()]
        if norm_mode in {"img2img", "mask_edit"} and not refs:
            raise ValueError(f"mode '{norm_mode}' requires at least one reference image identifier")
        if has_mask or norm_mode == "mask_edit":
            if not adapter.supports_mask:
                raise ValueError(f"channel '{channel_id}' does not support native mask editing")
            has_mask = True

        selected_model = (model or adapter.default_models[0]).strip()
        warnings: list[str] = []
        effective_prompt = prompt.strip()
        if len(effective_prompt) > adapter.prompt_char_limit:
            warnings.append(
                f"Prompt length {len(effective_prompt)} exceeds adapter cap {adapter.prompt_char_limit}; truncated."
            )
            effective_prompt = effective_prompt[: adapter.prompt_char_limit]

        size_spec = resolve_pixel_size(aspect_ratio=aspect_ratio, tier=tier)
        if size_spec["width"] and size_spec["height"]:
            star_size = f"{size_spec['width']}*{size_spec['height']}"
            cross_size = f"{size_spec['width']}x{size_spec['height']}"
        else:
            star_size = "auto"
            cross_size = "auto"

        if adapter.endpoint_kind == "images_api":
            shaped: dict[str, Any] = {
                "endpoint": "images/edits" if norm_mode in {"img2img", "mask_edit"} else "images/generations",
                "model": selected_model,
                "prompt": effective_prompt,
                "size": cross_size,
                "reference_images": refs,
                "mask_attached": has_mask,
            }
        elif adapter.endpoint_kind == "unified_generations":
            shaped = {
                "endpoint": "images/generations",
                "model": selected_model,
                "prompt": effective_prompt,
                "size": cross_size,
                "images": [{"image_ref": r} for r in refs],
            }
        elif adapter.endpoint_kind == "aspect_native":
            shaped = {
                "endpoint": "aspect/generate",
                "model": selected_model,
                "prompt": effective_prompt,
                "aspect_ratio": aspect_ratio,
                "image_size": tier,
                "references": refs,
            }
        elif adapter.endpoint_kind == "multimodal_blocks":
            content_blocks: list[dict[str, Any]] = [{"text": effective_prompt}]
            content_blocks.extend({"image_ref": r} for r in refs)
            shaped = {
                "endpoint": "multimodal/generate",
                "model": selected_model,
                "messages": [{"role": "user", "content": content_blocks}],
                "parameters": {"size": star_size},
            }
        else:
            shaped = {
                "endpoint": "chat/completions",
                "model": selected_model,
                "messages": [{"role": "user", "content": effective_prompt}],
                "extra_body": {"size": cross_size, "reference_count": len(refs)},
            }

        if watermark is not None and adapter.supports_watermark_toggle:
            shaped["watermark"] = bool(watermark)
        elif watermark is not None:
            warnings.append(f"Adapter '{channel_id}' ignores watermark toggle.")

        if prompt_extend is not None and adapter.supports_prompt_extend:
            shaped["prompt_extend"] = bool(prompt_extend)
        elif prompt_extend is not None:
            warnings.append(f"Adapter '{channel_id}' ignores prompt_extend toggle.")

        job_id = self._next_id("job")
        gid = group_id or _stable_id("grp", f"{effective_prompt}:{norm_mode}:{len(self._jobs)}")
        job = GenerationJob(
            job_id=job_id,
            group_id=gid,
            channel_id=channel_id,
            model=selected_model,
            mode=norm_mode,
            prompt=effective_prompt,
            aspect_ratio=aspect_ratio,
            tier=tier,
            size_spec=size_spec,
            shaped_payload=shaped,
            parent_job_id=parent_job_id,
            reference_count=len(refs),
            has_mask=has_mask,
            warnings=warnings,
        )
        self._jobs.append(job)
        self._job_index[job_id] = job
        return job.to_dict()

    def shape_comparison(
        self,
        targets: list[dict[str, str]],
        prompt: str,
        mode: str = "txt2img",
        aspect_ratio: str = "1:1",
        tier: str = "1K",
        reference_images: list[str] | None = None,
        has_mask: bool = False,
    ) -> dict[str, Any]:
        """Shape identical inputs across multiple channels/models for side-by-side comparison."""
        if not targets:
            raise ValueError("targets must be a non-empty list of {channel_id, model} objects")
        gid = self._next_id("cmp")
        jobs: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for entry in targets:
            cid = str(entry.get("channel_id", "")).strip()
            mdl = entry.get("model")
            try:
                jobs.append(
                    self.shape_request(
                        channel_id=cid,
                        model=mdl,
                        prompt=prompt,
                        mode=mode,
                        aspect_ratio=aspect_ratio,
                        tier=tier,
                        reference_images=reference_images,
                        has_mask=has_mask,
                        group_id=gid,
                    )
                )
            except ValueError as exc:
                errors.append({"channel_id": cid, "model": mdl, "error": str(exc)})
        return {"group_id": gid, "jobs": jobs, "errors": errors}

    # ---- Infinite node-graph canvas ----------------------------------------

    def add_node(
        self,
        node_type: str,
        title: str,
        x: float = 120.0,
        y: float = 120.0,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        norm_type = node_type.strip().lower()
        if norm_type not in ALLOWED_NODE_TYPES:
            raise ValueError(f"Unsupported node_type '{node_type}'; expected one of {sorted(ALLOWED_NODE_TYPES)}")
        payload = dict(data) if data else {}
        if norm_type == "file":
            _check_file_safety(str(payload.get("filename", "")), int(payload.get("size_bytes", 0)))
        if norm_type == "annotation":
            target_id = payload.get("target_node_id")
            if target_id and target_id not in self._nodes:
                raise KeyError(f"Annotation target node '{target_id}' does not exist")
        node = CanvasNode(
            node_id=self._next_id("node"),
            node_type=norm_type,
            title=str(title or norm_type).strip()[:80],
            x=float(x),
            y=float(y),
            data=payload,
        )
        self._nodes[node.node_id] = node
        return node.to_dict()

    def _would_create_cycle(self, source_id: str, target_id: str) -> bool:
        if source_id == target_id:
            return True
        adj: dict[str, list[str]] = {}
        for edge in self._edges.values():
            adj.setdefault(edge.source_id, []).append(edge.target_id)
        adj.setdefault(source_id, []).append(target_id)
        visited: set[str] = set()
        stack = [target_id]
        while stack:
            cur = stack.pop()
            if cur == source_id:
                return True
            if cur in visited:
                continue
            visited.add(cur)
            stack.extend(adj.get(cur, []))
        return False

    def connect_nodes(self, source_id: str, target_id: str, relation: str = "feeds") -> dict[str, Any]:
        if source_id not in self._nodes:
            raise KeyError(f"Unknown source_id: {source_id}")
        if target_id not in self._nodes:
            raise KeyError(f"Unknown target_id: {target_id}")
        if self._would_create_cycle(source_id, target_id):
            raise ValueError(f"Connecting '{source_id}' -> '{target_id}' would create a cycle")
        edge = CanvasEdge(
            edge_id=self._next_id("edge"),
            source_id=source_id,
            target_id=target_id,
            relation=str(relation or "feeds")[:40],
        )
        self._edges[edge.edge_id] = edge
        return edge.to_dict()

    def topological_order(self) -> list[str]:
        indegree = {nid: 0 for nid in self._nodes}
        adj: dict[str, list[str]] = {nid: [] for nid in self._nodes}
        for edge in self._edges.values():
            if edge.source_id in adj and edge.target_id in indegree:
                adj[edge.source_id].append(edge.target_id)
                indegree[edge.target_id] += 1
        queue = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
        order: list[str] = []
        while queue:
            nid = queue.popleft()
            order.append(nid)
            for nxt in sorted(adj[nid]):
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    queue.append(nxt)
        return order

    def canvas_snapshot(self) -> dict[str, Any]:
        return {
            "workspace_id": self.workspace_id,
            "node_count": len(self._nodes),
            "edge_count": len(self._edges),
            "execution_order": self.topological_order(),
            "nodes": [n.to_dict() for n in self._nodes.values()],
            "edges": [e.to_dict() for e in self._edges.values()],
        }

    # ---- Prompt template library -------------------------------------------

    def browse_templates(
        self,
        query: str = "",
        category: str = "",
        favorites_only: bool = False,
    ) -> dict[str, Any]:
        q = query.strip().lower()
        cat = category.strip().lower()
        items: list[dict[str, Any]] = []
        for tpl in BUILTIN_TEMPLATES:
            is_fav = tpl.template_id in self._favorites
            if favorites_only and not is_fav:
                continue
            if cat and tpl.category.lower() != cat:
                continue
            hay = " ".join((tpl.title_en, tpl.title_zh, tpl.prompt_en, tpl.prompt_zh, " ".join(tpl.tags))).lower()
            if q and q not in hay:
                continue
            items.append(tpl.to_dict(favorite=is_fav))
        return {"total": len(items), "templates": items}

    def toggle_favorite(self, template_id: str, favorite: bool = True) -> dict[str, Any]:
        valid = {t.template_id for t in BUILTIN_TEMPLATES}
        if template_id not in valid:
            raise KeyError(f"Unknown template_id: {template_id}")
        if favorite:
            self._favorites.add(template_id)
        else:
            self._favorites.discard(template_id)
        return {"template_id": template_id, "favorite": bool(favorite), "total_favorites": len(self._favorites)}

    def apply_template(
        self,
        template_id: str,
        values: dict[str, str] | None = None,
        language: str = "en",
    ) -> dict[str, Any]:
        tpl = next((t for t in BUILTIN_TEMPLATES if t.template_id == template_id), None)
        if tpl is None:
            raise KeyError(f"Unknown template_id: {template_id}")
        supplied = values or {}
        raw_prompt = tpl.prompt_zh if language == "zh" else tpl.prompt_en

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            return str(supplied.get(key) or f"[{key}]")

        rendered = _SLOT_RE.sub(_replace, raw_prompt)
        missing = [slot for slot in tpl.slots if not supplied.get(slot)]
        return {
            "template_id": tpl.template_id,
            "aspect_ratio": tpl.aspect_ratio,
            "language": language,
            "rendered_prompt": rendered,
            "missing_slots": missing,
        }

    # ---- Ecommerce product-set planner -------------------------------------

    def plan_ecommerce_set(
        self,
        product_name: str,
        selling_points: list[str] | None = None,
        style: str = "minimalist studio",
        aspect_ratio: str = "1:1",
        tier: str = "2K",
        shot_count: int = 6,
    ) -> dict[str, Any]:
        name = product_name.strip()
        if not name:
            raise ValueError("product_name must be a non-empty string")
        points = [p.strip() for p in (selling_points or ["clean ergonomic form", "durable matte finish"]) if p.strip()]
        count = max(3, min(8, int(shot_count)))
        size_spec = resolve_pixel_size(aspect_ratio=aspect_ratio, tier=tier)
        blueprint = [
            ("hero_main", "Main Hero Shot", "主图", f"Clean studio hero shot of {name}, {style}, soft rim light, centered composition."),
            ("feature_callout", "Key Feature Callout", "卖点图", f"{name} highlighting {points[0]}, crisp editorial callout margins, neutral backdrop."),
            ("lifestyle_scene", "Lifestyle Usage Scene", "场景图", f"{name} placed in an authentic sunlit interior, natural shadow play, {style} mood."),
            ("detail_macro", "Detail Craft Macro", "细节图", f"Macro close-up of {name} texture and material seam, raking side light, {points[-1]}."),
            ("comparison_layout", "Spec & Scale View", "尺寸规格图", f"Flat-lay scale comparison of {name} on gridded matte surface, clean annotation space."),
            ("packaging_flatlay", "Packaging & Unboxing", "包装开箱图", f"Overhead unboxing arrangement for {name} with minimalist carton and accessories."),
            ("secondary_feature", "Secondary Benefit", "副卖点图", f"{name} demonstrating practical workflow benefit: {points[min(1, len(points) - 1)]}."),
            ("closing_banner", "Closing Brand Card", "收尾横幅", f"Wide closing presentation of {name}, balanced negative space for headline and CTA."),
        ]
        shots: list[dict[str, Any]] = []
        hero_ref = "shot-01:hero_main"
        for idx, (role, label_en, label_zh, prompt) in enumerate(blueprint[:count], start=1):
            shot_id = f"shot-{idx:02d}:{role}"
            shots.append(
                {
                    "shot_id": shot_id,
                    "role": role,
                    "label_en": label_en,
                    "label_zh": label_zh,
                    "prompt": prompt,
                    "uses_hero_reference": idx > 1,
                    "reference_anchor": None if idx == 1 else hero_ref,
                    "size_spec": size_spec,
                }
            )
        return {
            "product_name": name,
            "style": style,
            "shot_count": len(shots),
            "hero_anchor": hero_ref,
            "shots": shots,
        }

    # ---- Canvas skill pipeline ---------------------------------------------

    def run_skill(
        self,
        skill_id: str,
        node_id: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cfg = params or {}
        if skill_id == "prompt_polish":
            text = str(cfg.get("prompt") or "")
            if not text and node_id and node_id in self._nodes:
                text = str(self._nodes[node_id].data.get("text") or self._nodes[node_id].title)
            if not text.strip():
                raise ValueError("prompt_polish requires 'prompt' or a node with text")
            return {"skill_id": skill_id, "result": _polish_prompt(text, str(cfg.get("language", "en")))}

        if skill_id == "reverse_prompt":
            subject = str(cfg.get("subject") or "")
            if not subject and node_id and node_id in self._nodes:
                subject = self._nodes[node_id].title
            if not subject.strip():
                raise ValueError("reverse_prompt requires 'subject' or a valid node_id")
            res = _reverse_prompt(
                subject=subject.strip(),
                visual_notes=cfg.get("notes"),
                detail=str(cfg.get("detail", "standard")),
                language=str(cfg.get("language", "en")),
            )
            return {"skill_id": skill_id, "result": res}

        if skill_id == "layer_split":
            if not node_id or node_id not in self._nodes:
                raise KeyError("layer_split requires an existing image node_id")
            base = self._nodes[node_id]
            layer_names = cfg.get("layers") or ["background", "subject", "typography", "accent_overlay"]
            created: list[dict[str, Any]] = []
            for idx, lname in enumerate(layer_names[:6]):
                child = self.add_node(
                    node_type="layer",
                    title=f"{base.title} · {lname}",
                    x=base.x + 280.0,
                    y=base.y + idx * 92.0,
                    data={"parent_node_id": base.node_id, "layer_name": str(lname), "z_index": idx, "opacity": 1.0},
                )
                self.connect_nodes(base.node_id, child["node_id"], relation="splits_layer")
                created.append(child)
            return {"skill_id": skill_id, "parent_node_id": base.node_id, "created_layers": created}

        if skill_id == "content_extract":
            if not node_id or node_id not in self._nodes:
                raise KeyError("content_extract requires an existing node_id")
            target = self._nodes[node_id]
            return {
                "skill_id": skill_id,
                "node_id": target.node_id,
                "extracted": {
                    "node_type": target.node_type,
                    "title": target.title,
                    "keys": sorted(target.data.keys()),
                    "summary": json.dumps(target.data, ensure_ascii=False)[:240],
                },
            }

        if skill_id == "validate_manifest":
            return {"skill_id": skill_id, "result": validate_skill_manifest(cfg.get("manifest", {}))}

        raise ValueError(f"Unknown canvas skill '{skill_id}'")

    def job_lineage(self, job_id: str) -> list[dict[str, Any]]:
        chain: list[dict[str, Any]] = []
        current_id: str | None = job_id
        visited: set[str] = set()
        while current_id and current_id not in visited:
            visited.add(current_id)
            job = self._job_index.get(current_id)
            if job is None:
                break
            chain.append(
                {
                    "job_id": job.job_id,
                    "parent_job_id": job.parent_job_id,
                    "channel_id": job.channel_id,
                    "model": job.model,
                    "mode": job.mode,
                    "created_at": job.created_at,
                }
            )
            current_id = job.parent_job_id
        chain.reverse()
        return chain

    def state_summary(self) -> dict[str, Any]:
        return {
            "workspace_id": self.workspace_id,
            "adapters": [a.to_dict() for a in CHANNEL_ADAPTERS.values()],
            "aspect_ratios": sorted(PIXEL_MATRIX.keys()),
            "resolution_tiers": sorted(ALLOWED_TIERS),
            "template_count": len(BUILTIN_TEMPLATES),
            "favorite_count": len(self._favorites),
            "job_count": len(self._jobs),
            "canvas": self.canvas_snapshot(),
            "recent_jobs": [j.to_dict() for j in self._jobs[-5:]],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": PLUGIN_ID,
            "workspace_id": self.workspace_id,
            "seq": self._seq,
            "favorites": sorted(self._favorites),
            "nodes": [n.to_dict() for n in self._nodes.values()],
            "edges": [e.to_dict() for e in self._edges.values()],
            "jobs": [j.to_dict() for j in self._jobs],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ImageStudioEngine:
        eng = cls(workspace_id=str(raw.get("workspace_id", DEFAULT_WORKSPACE_ID)))
        eng._seq = int(raw.get("seq", 1))
        eng._favorites = set(raw.get("favorites", []))
        eng._nodes = {item["node_id"]: CanvasNode.from_dict(item) for item in raw.get("nodes", [])}
        eng._edges = {item["edge_id"]: CanvasEdge.from_dict(item) for item in raw.get("edges", [])}
        eng._jobs = [GenerationJob.from_dict(item) for item in raw.get("jobs", [])]
        eng._job_index = {j.job_id: j for j in eng._jobs}
        return eng


# ---------------------------------------------------------------------------
# MCP TOOL_SPEC & dispatcher
# ---------------------------------------------------------------------------

TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "studio_shape_request",
        "description": "Shape a txt2img, img2img, or mask-edit request for one or multiple channel adapters without external HTTP calls.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "default": DEFAULT_WORKSPACE_ID},
                "channel_id": {"type": "string"},
                "model": {"type": "string"},
                "targets": {"type": "array", "items": {"type": "object"}},
                "prompt": {"type": "string"},
                "mode": {"type": "string", "enum": ["txt2img", "img2img", "mask_edit"], "default": "txt2img"},
                "aspect_ratio": {"type": "string", "default": "1:1"},
                "tier": {"type": "string", "enum": ["auto", "1K", "2K", "4K"], "default": "1K"},
                "reference_images": {"type": "array", "items": {"type": "string"}},
                "has_mask": {"type": "boolean", "default": False},
                "watermark": {"type": "boolean"},
                "prompt_extend": {"type": "boolean"},
                "parent_job_id": {"type": "string"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "canvas_manage",
        "description": "Add nodes (image, prompt, annotation, config, layer, file), connect DAG edges, or inspect topological order.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "default": DEFAULT_WORKSPACE_ID},
                "action": {"type": "string", "enum": ["snapshot", "add_node", "connect"]},
                "node_type": {"type": "string"},
                "title": {"type": "string"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "data": {"type": "object"},
                "source_id": {"type": "string"},
                "target_id": {"type": "string"},
                "relation": {"type": "string", "default": "feeds"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "templates_browse",
        "description": "Search, favorite, or render bilingual prompt templates with slot substitution.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "default": DEFAULT_WORKSPACE_ID},
                "action": {"type": "string", "enum": ["list", "favorite", "apply"], "default": "list"},
                "query": {"type": "string"},
                "category": {"type": "string"},
                "favorites_only": {"type": "boolean", "default": False},
                "template_id": {"type": "string"},
                "favorite": {"type": "boolean", "default": True},
                "values": {"type": "object"},
                "language": {"type": "string", "enum": ["en", "zh"], "default": "en"},
            },
        },
    },
    {
        "name": "ecommerce_plan",
        "description": "Generate a multi-shot ecommerce product-set plan anchored to the main hero reference.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "default": DEFAULT_WORKSPACE_ID},
                "product_name": {"type": "string"},
                "selling_points": {"type": "array", "items": {"type": "string"}},
                "style": {"type": "string", "default": "minimalist studio"},
                "aspect_ratio": {"type": "string", "default": "1:1"},
                "tier": {"type": "string", "enum": ["auto", "1K", "2K", "4K"], "default": "2K"},
                "shot_count": {"type": "integer", "minimum": 3, "maximum": 8, "default": 6},
            },
            "required": ["product_name"],
        },
    },
    {
        "name": "canvas_skill_run",
        "description": "Execute built-in canvas skills (prompt_polish, reverse_prompt, layer_split, content_extract, validate_manifest).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "default": DEFAULT_WORKSPACE_ID},
                "skill_id": {"type": "string"},
                "node_id": {"type": "string"},
                "params": {"type": "object"},
            },
            "required": ["skill_id"],
        },
    },
    {
        "name": "studio_state",
        "description": "Return channel adapter catalog, pixel size options, canvas graph snapshot, and job lineage.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "default": DEFAULT_WORKSPACE_ID},
                "lineage_job_id": {"type": "string"},
            },
        },
    },
]

_WORKSPACES: dict[str, ImageStudioEngine] = {}


def _get_workspace(workspace_id: str) -> ImageStudioEngine:
    wid = str(workspace_id or DEFAULT_WORKSPACE_ID).strip() or DEFAULT_WORKSPACE_ID
    eng = _WORKSPACES.get(wid)
    if eng is None:
        eng = ImageStudioEngine(workspace_id=wid)
        _WORKSPACES[wid] = eng
    return eng


def reset_workspaces() -> None:
    """Clear all in-memory studio workspaces (useful for tests)."""
    _WORKSPACES.clear()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the image studio engine."""
    args = dict(arguments) if arguments else {}
    eng = _get_workspace(str(args.get("workspace_id", DEFAULT_WORKSPACE_ID)))
    try:
        if name == "studio_shape_request":
            if args.get("targets"):
                res = eng.shape_comparison(
                    targets=args["targets"],
                    prompt=str(args.get("prompt", "")),
                    mode=str(args.get("mode", "txt2img")),
                    aspect_ratio=str(args.get("aspect_ratio", "1:1")),
                    tier=str(args.get("tier", "1K")),
                    reference_images=args.get("reference_images"),
                    has_mask=bool(args.get("has_mask", False)),
                )
                return {"ok": True, "plugin_id": PLUGIN_ID, "comparison": res}
            job = eng.shape_request(
                channel_id=str(args.get("channel_id", "standard-image-v1")),
                model=args.get("model"),
                prompt=str(args.get("prompt", "")),
                mode=str(args.get("mode", "txt2img")),
                aspect_ratio=str(args.get("aspect_ratio", "1:1")),
                tier=str(args.get("tier", "1K")),
                reference_images=args.get("reference_images"),
                has_mask=bool(args.get("has_mask", False)),
                watermark=args.get("watermark"),
                prompt_extend=args.get("prompt_extend"),
                parent_job_id=args.get("parent_job_id"),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, "job": job}

        if name == "canvas_manage":
            action = str(args.get("action", "snapshot"))
            if action == "snapshot":
                return {"ok": True, "plugin_id": PLUGIN_ID, "canvas": eng.canvas_snapshot()}
            if action == "add_node":
                node = eng.add_node(
                    node_type=str(args.get("node_type", "")),
                    title=str(args.get("title", "")),
                    x=float(args.get("x", 120.0)),
                    y=float(args.get("y", 120.0)),
                    data=args.get("data"),
                )
                return {"ok": True, "plugin_id": PLUGIN_ID, "node": node, "canvas": eng.canvas_snapshot()}
            if action == "connect":
                edge = eng.connect_nodes(
                    source_id=str(args.get("source_id", "")),
                    target_id=str(args.get("target_id", "")),
                    relation=str(args.get("relation", "feeds")),
                )
                return {"ok": True, "plugin_id": PLUGIN_ID, "edge": edge, "canvas": eng.canvas_snapshot()}
            raise ValueError(f"Unsupported canvas action '{action}'")

        if name == "templates_browse":
            action = str(args.get("action", "list"))
            if action == "list":
                data = eng.browse_templates(
                    query=str(args.get("query", "")),
                    category=str(args.get("category", "")),
                    favorites_only=bool(args.get("favorites_only", False)),
                )
                return {"ok": True, "plugin_id": PLUGIN_ID, **data}
            if action == "favorite":
                fav = eng.toggle_favorite(str(args.get("template_id", "")), bool(args.get("favorite", True)))
                return {"ok": True, "plugin_id": PLUGIN_ID, **fav}
            if action == "apply":
                applied = eng.apply_template(
                    template_id=str(args.get("template_id", "")),
                    values=args.get("values"),
                    language=str(args.get("language", "en")),
                )
                return {"ok": True, "plugin_id": PLUGIN_ID, **applied}
            raise ValueError(f"Unsupported templates action '{action}'")

        if name == "ecommerce_plan":
            plan = eng.plan_ecommerce_set(
                product_name=str(args.get("product_name", "")),
                selling_points=args.get("selling_points"),
                style=str(args.get("style", "minimalist studio")),
                aspect_ratio=str(args.get("aspect_ratio", "1:1")),
                tier=str(args.get("tier", "2K")),
                shot_count=int(args.get("shot_count", 6)),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, "plan": plan}

        if name == "canvas_skill_run":
            out = eng.run_skill(
                skill_id=str(args.get("skill_id", "")),
                node_id=args.get("node_id"),
                params=args.get("params"),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, **out}

        if name == "studio_state":
            summary = eng.state_summary()
            lineage_id = args.get("lineage_job_id")
            if lineage_id:
                summary["lineage"] = eng.job_lineage(str(lineage_id))
            return {"ok": True, "plugin_id": PLUGIN_ID, **summary}

        raise ValueError(f"Unknown tool: {name}")
    except (ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "plugin_id": PLUGIN_ID, "error": str(exc), "tool": name}


def _load_state(path: Path) -> None:
    if not path.exists():
        return
    raw = json.loads(path.read_text(encoding="utf-8"))
    for wid, ws in raw.get("workspaces", {}).items():
        if isinstance(ws, dict):
            _WORKSPACES[wid] = ImageStudioEngine.from_dict(ws)


def _save_state(path: Path) -> None:
    payload = {
        "plugin_id": PLUGIN_ID,
        "workspaces": {wid: eng.to_dict() for wid, eng in _WORKSPACES.items()},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, --args, and --state-file."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Multi-Channel Image Studio")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="MCP tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of tool arguments.")
    parser.add_argument("--state-file", type=str, default="", help="Optional JSON file for workspace persistence.")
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
