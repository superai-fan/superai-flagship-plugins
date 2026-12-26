"""Comprehensive pytest suite for superai-image-studio."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_image_studio import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    ImageStudioEngine,
    handle_tool,
    main,
    reset_workspaces,
    resolve_pixel_size,
    validate_skill_manifest,
)


@pytest.fixture(autouse=True)
def _clean_workspaces() -> None:
    reset_workspaces()


def test_manifest_exact_14_keys_and_identity() -> None:
    data = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
        "id", "slug", "name_en", "name_zh", "version", "category",
        "execution_mode", "compat", "license", "intent_tags",
        "summary_en", "summary_zh", "homepage", "zero_trust_verified",
    }
    assert set(data.keys()) == expected
    assert data["id"] == PLUGIN_ID == "superai-image-studio"
    assert data["slug"] == "superai-image-studio"
    assert data["category"] == "视觉与多模态"
    assert data["execution_mode"] == "hybrid"
    assert data["compat"] == ["superai", "mcp", "dsh"]
    assert data["license"] == "MIT"
    assert 6 <= len(data["intent_tags"]) <= 12
    assert len(set(data["intent_tags"])) == len(data["intent_tags"])
    assert data["homepage"] == "https://superai.fan/plugins/superai-image-studio"
    assert data["zero_trust_verified"] is True


def test_pixel_size_resolution_and_4k_square_cap() -> None:
    sz_16_9_2k = resolve_pixel_size("16:9", "2K")
    assert sz_16_9_2k["width"] == 2560 and sz_16_9_2k["height"] == 1440
    assert sz_16_9_2k["size_token"] == "2560x1440"

    sz_1_1_4k = resolve_pixel_size("1:1", "4K")
    assert sz_1_1_4k["width"] == 2880 and sz_1_1_4k["height"] == 2880

    sz_auto = resolve_pixel_size("16:9", "auto")
    assert sz_auto["size_token"] == "auto"

    with pytest.raises(ValueError):
        resolve_pixel_size("21:9", "2K")
    with pytest.raises(ValueError):
        resolve_pixel_size("1:1", "8K")


def test_multi_channel_adapters_shaping_and_mask_guard() -> None:
    eng = ImageStudioEngine()

    std = eng.shape_request(
        "standard-image-v1",
        "Minimalist lamp on oak table",
        mode="mask_edit",
        aspect_ratio="16:9",
        tier="2K",
        reference_images=["ref-01"],
        has_mask=True,
    )
    assert std["shaped_payload"]["endpoint"] == "images/edits"
    assert std["shaped_payload"]["mask_attached"] is True
    assert std["shaped_payload"]["size"] == "2560x1440"

    unified = eng.shape_request(
        "unified-edit-v1",
        "Glass bottle studio edit",
        mode="img2img",
        reference_images=["ref-02"],
        watermark=False,
    )
    assert unified["shaped_payload"]["endpoint"] == "images/generations"
    assert unified["shaped_payload"]["watermark"] is False
    assert unified["shaped_payload"]["images"] == [{"image_ref": "ref-02"}]

    aspect = eng.shape_request("aspect-catalog-v1", "Architectural courtyard", aspect_ratio="3:4", tier="4K")
    assert aspect["shaped_payload"]["aspect_ratio"] == "3:4"
    assert aspect["shaped_payload"]["image_size"] == "4K"

    mm = eng.shape_request(
        "multimodal-native-v1",
        "Botanical notebook cover",
        aspect_ratio="4:3",
        tier="2K",
        prompt_extend=False,
    )
    assert mm["shaped_payload"]["parameters"]["size"] == "2304*1728"
    assert mm["shaped_payload"]["prompt_extend"] is False

    # Mask edit must fail cleanly on non-mask adapters
    with pytest.raises(ValueError, match="mask"):
        eng.shape_request(
            "aspect-catalog-v1",
            "Try unsupported mask",
            mode="mask_edit",
            reference_images=["ref-01"],
            has_mask=True,
        )


def test_comparison_batch_and_job_lineage() -> None:
    eng = ImageStudioEngine()
    cmp_res = eng.shape_comparison(
        targets=[
            {"channel_id": "standard-image-v1", "model": "studio-image-2.5"},
            {"channel_id": "unified-edit-v1", "model": "fusion-draw-5-pro"},
            {"channel_id": "unknown-channel", "model": "bad"},
        ],
        prompt="Editorial ceramic vase",
        aspect_ratio="1:1",
        tier="2K",
    )
    assert len(cmp_res["jobs"]) == 2
    assert len(cmp_res["errors"]) == 1

    root_job = cmp_res["jobs"][0]
    child = eng.shape_request(
        "standard-image-v1",
        "Adjust lighting slightly warmer",
        mode="img2img",
        reference_images=[root_job["job_id"]],
        parent_job_id=root_job["job_id"],
    )
    lineage = eng.job_lineage(child["job_id"])
    assert [step["job_id"] for step in lineage] == [root_job["job_id"], child["job_id"]]


def test_canvas_nodes_annotations_cycle_guard_and_file_safety() -> None:
    eng = ImageStudioEngine()
    snap0 = eng.canvas_snapshot()
    assert snap0["node_count"] == 4
    assert len(snap0["execution_order"]) == 4

    ann = eng.add_node("annotation", "Color Check", x=400, y=300, data={"target_node_id": "node-0003", "note": "Cool tint"})
    edge = eng.connect_nodes("node-0003", ann["node_id"], relation="annotates")
    assert edge["target_id"] == ann["node_id"]

    # Adding a back-edge must raise cycle error
    with pytest.raises(ValueError, match="cycle"):
        eng.connect_nodes("node-0003", "node-0001")

    # Safe document file accepted; executable suffixes rejected
    ok_file = eng.add_node("file", "Brief PDF", data={"filename": "brief.pdf", "size_bytes": 1024})
    assert ok_file["node_type"] == "file"
    with pytest.raises(ValueError, match="blocked"):
        eng.add_node("file", "Bad File", data={"filename": "dropper.exe", "size_bytes": 64})
    with pytest.raises(ValueError, match="unsafe"):
        eng.add_node("file", "Traversal", data={"filename": "../secret.txt", "size_bytes": 64})


def test_template_library_search_favorite_and_interpolation() -> None:
    eng = ImageStudioEngine()
    found = eng.browse_templates(query="studio")
    assert found["total"] >= 1

    fav = eng.toggle_favorite("tpl-product-hero", True)
    assert fav["favorite"] is True and fav["total_favorites"] == 1
    favs = eng.browse_templates(favorites_only=True)
    assert favs["total"] == 1

    applied = eng.apply_template(
        "tpl-editorial-poster",
        values={"subject": "botanical mug", "palette": "charcoal and ivory"},
        language="en",
    )
    assert "botanical mug" in applied["rendered_prompt"]
    assert "charcoal and ivory" in applied["rendered_prompt"]
    assert applied["missing_slots"] == ["lighting"]


def test_ecommerce_set_planner_anchors_secondary_shots_to_hero() -> None:
    eng = ImageStudioEngine()
    plan = eng.plan_ecommerce_set(
        product_name="Porcelain Teapot",
        selling_points=["heat-safe handle", "drip-free spout"],
        aspect_ratio="1:1",
        tier="2K",
        shot_count=6,
    )
    assert plan["shot_count"] == 6
    assert plan["shots"][0]["uses_hero_reference"] is False
    assert all(s["uses_hero_reference"] is True for s in plan["shots"][1:])
    assert all(s["reference_anchor"] == plan["hero_anchor"] for s in plan["shots"][1:])
    assert plan["shots"][0]["size_spec"]["size_token"] == "2048x2048"


def test_canvas_skills_and_manifest_validation() -> None:
    eng = ImageStudioEngine()
    pol = eng.run_skill("prompt_polish", params={"prompt": "Ceramic mug 8k masterpiece", "language": "en"})
    assert "8k" not in pol["result"]["polished"].lower()
    assert len(pol["result"]["removed_buzzwords"]) >= 2

    rev = eng.run_skill(
        "reverse_prompt",
        params={
            "subject": "brushed aluminum lamp",
            "detail": "detailed",
            "language": "zh",
            "notes": {"text_on_image": "STUDIO 01", "lens": "85mm f/1.8"},
        },
    )
    assert "STUDIO 01" in rev["result"]["prompt"]
    assert "85mm f/1.8" in rev["result"]["prompt"]

    split = eng.run_skill("layer_split", node_id="node-0003", params={"layers": ["bg", "fg", "title"]})
    assert len(split["created_layers"]) == 3

    ext = eng.run_skill("content_extract", node_id="node-0003")
    assert ext["extracted"]["node_type"] == "image"

    good_manifest = validate_skill_manifest({
        "version": 1,
        "fields": [
            {"id": "api-token", "label": "Token", "type": "secret", "required": True},
            {"id": "quality", "label": "Quality", "type": "select", "default": "high", "expose": True},
        ],
        "apply": [{"kind": "file", "path": "config.json", "content": "{}"}],
    })
    assert good_manifest["valid"] is True
    assert good_manifest["fields"][0]["expose"] is False
    assert good_manifest["fields"][0]["redacted"] is True

    bad_manifest = validate_skill_manifest({"version": 2, "fields": []})
    assert bad_manifest["valid"] is False


def test_tool_spec_and_handle_tool_roundtrip() -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    assert {t["name"] for t in TOOL_SPEC} == {
        "studio_shape_request",
        "canvas_manage",
        "templates_browse",
        "ecommerce_plan",
        "canvas_skill_run",
        "studio_state",
    }

    r1 = handle_tool("studio_shape_request", {"prompt": "Studio watch shot", "aspect_ratio": "1:1", "tier": "2K"})
    assert r1["ok"] is True and r1["job"]["size_spec"]["width"] == 2048

    r2 = handle_tool("canvas_manage", {"action": "add_node", "node_type": "prompt", "title": "Alt Prompt", "data": {"text": "Warm rim"}})
    assert r2["ok"] is True and r2["canvas"]["node_count"] == 5

    r3 = handle_tool("templates_browse", {"action": "apply", "template_id": "tpl-product-hero", "values": {"subject": "watch", "palette": "slate"}})
    assert r3["ok"] is True and "watch" in r3["rendered_prompt"]

    r4 = handle_tool("ecommerce_plan", {"product_name": "Chronograph Watch", "shot_count": 4})
    assert r4["ok"] is True and r4["plan"]["shot_count"] == 4

    r5 = handle_tool("studio_state", {"lineage_job_id": r1["job"]["job_id"]})
    assert r5["ok"] is True and len(r5["lineage"]) == 1

    assert handle_tool("unknown_tool")["ok"] is False
    assert handle_tool("studio_shape_request", {"prompt": "   "})["ok"] is False


def test_cli_list_tools_and_stateful_invocation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 6

    state_file = tmp_path / "studio.json"
    assert main([
        "--state-file", str(state_file),
        "--tool", "canvas_manage",
        "--args", json.dumps({"action": "add_node", "node_type": "image", "title": "CLI Render"}),
    ]) == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["ok"] is True and state_file.exists()

    reset_workspaces()
    assert main([
        "--state-file", str(state_file),
        "--tool", "studio_state",
        "--args", "{}",
    ]) == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["ok"] is True and out2["canvas"]["node_count"] == 5

    assert main(["--tool", "studio_state", "--args", "{broken"]) == 2


def test_ui_index_minimalist_bw_and_zero_external_assets() -> None:
    html_path = PLUGIN_ROOT / "ui" / "index.html"
    assert html_path.exists()
    html = html_path.read_text(encoding="utf-8")

    # Minimalist B&W palette + #16A34A metric accent
    for token in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert token in html.upper() or token.lower() in html.lower()

    # Zero external assets or dangerous JS primitives
    assert not re.search(r"<script[^>]+src=", html, re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=", html, re.IGNORECASE)
    assert not re.search(r"<iframe\b", html, re.IGNORECASE)
    assert not re.search(r"\be" + r"val\s*\(", html)
    assert ("document." + "write") not in html
    # Allow only the standard inline SVG XML namespace URI
    without_svg_ns = html.replace("http://www.w3.org/2000/svg", "")
    assert not re.search(r"https?://", without_svg_ns)
    assert "canvasViewport" in html and "ecommerceView" in html and "templateList" in html
