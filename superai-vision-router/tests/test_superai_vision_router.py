"""Tests for SuperAI Vision Router."""

from __future__ import annotations

import json
from pathlib import Path
import sys

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_vision_router import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    CircuitBreakerStore,
    classify_failure,
    color_histogram,
    crop_region,
    handle_tool,
    main,
    pixel_diff_grid,
    plan_ocr_chunks,
    route_vision_request,
)


def _solid_grid(width: int, height: int, rgb: list[int]) -> list[list[list[int]]]:
    return [[list(rgb) for _ in range(width)] for _ in range(height)]


def test_classify_failure_taxonomy() -> None:
    auth = classify_failure(status=401, message="Unauthorized")
    assert auth["kind"] == "AUTH"
    assert auth["do_not_retry_turn"] is True
    assert auth["cooldown_seconds"] == 3600

    rate = classify_failure(status=429, message="Too many requests", retry_after_seconds=90)
    assert rate["kind"] == "RATE_LIMIT"
    assert rate["cooldown_seconds"] == 90
    assert rate["advance_fallback"] is True

    srv = classify_failure(message="Upstream HTTP 520 error")
    assert srv["kind"] == "SERVER"
    assert srv["retry_same_backend"] is True

    quota = classify_failure(status=402, message="Insufficient credits")
    assert quota["kind"] == "QUOTA"
    assert quota["do_not_retry_turn"] is True

    unknown = classify_failure(message="something odd")
    assert unknown["kind"] == "OTHER"


def test_circuit_breaker_persistence_and_rotation(tmp_path: Path) -> None:
    state_file = tmp_path / "breakers.json"
    store = CircuitBreakerStore(state_file)
    auth_fail = classify_failure(status=401, message="Invalid api key")
    store.record_failure("cloud-a", auth_fail, now=1000.0, credential_fingerprint="fp-old")

    # Reload from disk
    reloaded = CircuitBreakerStore(state_file)
    avail, state = reloaded.is_available("cloud-a", now=1010.0, credential_fingerprint="fp-old")
    assert avail is False
    assert state.startswith("open:AUTH:")

    # Credential rotation unlocks AUTH breaker immediately
    avail_rot, state_rot = reloaded.is_available("cloud-a", now=1010.0, credential_fingerprint="fp-new")
    assert avail_rot is True
    assert state_rot == "credential_rotated"

    # Half-open after TTL expiry for rate limit
    rl_fail = classify_failure(status=429, retry_after_seconds=30)
    reloaded.record_failure("cloud-b", rl_fail, now=2000.0)
    avail_mid, _ = reloaded.is_available("cloud-b", now=2010.0)
    assert avail_mid is False
    avail_after, state_after = reloaded.is_available("cloud-b", now=2035.0)
    assert avail_after is True
    assert state_after == "half_open"

    reloaded.record_success("cloud-b")
    assert reloaded.is_available("cloud-b", now=2036.0) == (True, "closed")


def test_strict_local_only_privacy_gate() -> None:
    cloud_only = [
        {"id": "cloud-vlm", "is_local": False, "latency_ms": 400, "capabilities": {"general": 0.95}},
    ]
    blocked = route_vision_request(task="general", backends=cloud_only, local_only=True)
    assert blocked["ok"] is False
    assert blocked["code"] == "PRIVACY_BLOCKED"
    assert blocked["image_egress_possible"] is False
    assert blocked["skipped"][0]["reason"] == "local_only_blocked"

    allowed = route_vision_request(task="general", backends=cloud_only, local_only=False)
    assert allowed["ok"] is True
    assert allowed["primary"] == "cloud-vlm"
    assert allowed["image_egress_possible"] is True


def test_auto_vs_ordered_routing_and_turn_memory() -> None:
    backends = [
        {"id": "slow-ok", "is_local": True, "latency_ms": 1800, "capabilities": {"ocr": 0.78}, "success_rate": 0.9},
        {"id": "fast-strong", "is_local": True, "latency_ms": 150, "capabilities": {"ocr": 0.96}, "success_rate": 0.99},
        {"id": "cloud-pro", "is_local": False, "latency_ms": 700, "capabilities": {"ocr": 0.97}, "success_rate": 0.98},
    ]
    auto_plan = route_vision_request(task="ocr", backends=backends, local_only=True, mode="auto")
    assert auto_plan["ok"] is True
    assert auto_plan["primary"] == "fast-strong"
    assert auto_plan["image_egress_possible"] is False

    ordered_plan = route_vision_request(task="ocr", backends=backends, local_only=True, mode="ordered")
    assert ordered_plan["primary"] == "slow-ok"

    exhausted = route_vision_request(
        task="ocr",
        backends=backends,
        local_only=True,
        failed_this_turn=["slow-ok", "fast-strong"],
    )
    assert exhausted["ok"] is False
    assert exhausted["code"] == "VISION_BACKEND_UNAVAILABLE_THIS_TURN"


def test_crop_region_scaling_and_slicing() -> None:
    grid = _solid_grid(10, 10, [10, 20, 30])
    grid[2][4] = [250, 0, 0]
    cropped = crop_region(
        width=10,
        height=10,
        source_width=20,
        source_height=20,
        region=[8, 4, 12, 8],
        pixels=grid,
    )
    assert cropped["ok"] is True
    assert cropped["box"] == [4, 2, 6, 4]
    assert cropped["crop_width"] == 2
    assert cropped["crop_height"] == 2
    assert cropped["pixels"][0][0] == [250, 0, 0]

    bad = crop_region(width=10, height=10, region=[1, 2])
    assert bad["ok"] is False


def test_color_histogram_and_luminance() -> None:
    pixels = [
        [[255, 255, 255], [255, 255, 255], [255, 255, 255]],
        [[0, 0, 0], [255, 255, 255], [255, 255, 255]],
    ]
    res = color_histogram(pixels=pixels, top=3, quantize_step=16)
    assert res["ok"] is True
    assert res["total_pixels"] == 6
    assert res["polarity"] == "light"
    assert res["dominant"][0]["hex"] == "#F0F0F0"
    assert res["dominant"][0]["count"] == 5

    empty = color_histogram(pixels=[])
    assert empty["ok"] is False


def test_pixel_diff_grid_hotspots() -> None:
    orig = _solid_grid(8, 8, [255, 255, 255])
    rebuilt = _solid_grid(8, 8, [255, 255, 255])
    # Flip top-left 2x2 cell and one pixel in bottom-right
    for y in range(2):
        for x in range(2):
            rebuilt[y][x] = [0, 0, 0]
    rebuilt[7][7] = [200, 200, 200]

    diff = pixel_diff_grid(original=orig, rebuilt=rebuilt, threshold=16, grid_n=4, top_regions=3)
    assert diff["ok"] is True
    assert diff["diff_pixels"] == 5
    assert diff["total_pixels"] == 64
    assert diff["worst_regions"][0]["cell"] == [0, 0]
    assert diff["worst_regions"][0]["diff_ratio"] == 1.0

    mismatch = pixel_diff_grid(original=orig, rebuilt=_solid_grid(4, 4, [0, 0, 0]))
    assert mismatch["ok"] is False


def test_plan_ocr_chunks_overlap() -> None:
    plan = plan_ocr_chunks(image_height=2500, chunk_height=1000, overlap=200)
    assert plan["ok"] is True
    assert plan["chunk_count"] == 3
    assert plan["chunks"][0]["y1"] == 0
    assert plan["chunks"][1]["y1"] == 800
    assert plan["chunks"][-1]["y2"] == 2500

    assert plan_ocr_chunks(image_height=0)["ok"] is False


def test_handle_tool_route_with_ocr_chunks_and_breaker(tmp_path: Path) -> None:
    state_file = tmp_path / "cb.json"
    fail_res = handle_tool(
        "vision_breaker_status",
        {
            "action": "record_failure",
            "backend_id": "edge-a",
            "state_path": str(state_file),
            "failure": {"status": 503, "message": "Service unavailable"},
        },
    )
    assert fail_res["ok"] is True
    assert fail_res["classification"]["kind"] == "SERVER"

    plan = handle_tool(
        "vision_route_plan",
        {
            "task": "ocr",
            "local_only": True,
            "state_path": str(state_file),
            "ocr_image_height": 3000,
            "backends": [
                {"id": "edge-a", "is_local": True, "latency_ms": 100, "capabilities": {"ocr": 0.9}},
                {"id": "edge-b", "is_local": True, "latency_ms": 200, "capabilities": {"ocr": 0.88}},
            ],
        },
    )
    assert plan["ok"] is True
    assert plan["primary"] == "edge-b"
    assert plan["ocr_chunks"]["chunk_count"] >= 3

    reset = handle_tool("vision_breaker_status", {"action": "reset", "state_path": str(state_file)})
    assert reset["ok"] is True
    assert reset["count"] == 0

    assert handle_tool("unknown_tool", {})["ok"] is False


def test_tool_spec_and_cli(capsys) -> None:
    assert PLUGIN_ID == "superai-vision-router"
    assert len(TOOL_SPEC) == 6
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin"] == "superai-vision-router"
    assert len(listed["tools"]) == 6

    rc = main(
        [
            "--tool",
            "vision_classify_failure",
            "--args",
            json.dumps({"status": 429, "retry_after_seconds": 40}),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["kind"] == "RATE_LIMIT"
    assert out["cooldown_seconds"] == 40

    assert main(["--tool", "vision_classify_failure", "--args", "{invalid"]) == 2


def test_manifest_schema_contract() -> None:
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected_keys = {
        "id",
        "slug",
        "name_en",
        "name_zh",
        "version",
        "category",
        "execution_mode",
        "compat",
        "license",
        "intent_tags",
        "summary_en",
        "summary_zh",
        "homepage",
        "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected_keys
    assert manifest["id"] == "superai-vision-router"
    assert manifest["slug"] == "superai-vision-router"
    assert manifest["category"] == "视觉与多模态"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-vision-router"
    assert "superai" in manifest["compat"]
    assert 6 <= len(manifest["intent_tags"]) <= 12
