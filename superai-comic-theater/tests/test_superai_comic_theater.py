"""Tests for superai-comic-theater plugin."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_comic_theater import (
    CATEGORIES,
    PLUGIN_ID,
    TOOL_SPEC,
    ComicTheaterEngine,
    handle_tool,
    main,
    validate_workflow_graph,
)


def test_validate_ui_and_api_workflow_graphs() -> None:
    ui_graph = {
        "nodes": [
            {"id": 1, "type": "LoadImage", "mode": 0, "inputs": {"image": "hero.png"}},
            {"id": 2, "type": "CLIPTextEncode", "mode": 0, "title": "Positive", "inputs": {"text": "hero in rain"}},
            {"id": 3, "type": "MutedDebug", "mode": 2, "inputs": {"note": "skip"}},
            {"id": 4, "type": "BypassNode", "mode": 4, "inputs": {}},
            {"id": 5, "type": "VideoCombine", "mode": 0, "inputs": {"fps": 24}},
        ],
        "links": [
            [10, 1, 0, 5, 0, "IMAGE"],
            [11, 2, 0, 5, 1, "CONDITIONING"],
            [12, 3, 0, 5, 2, "ANY"],
        ],
    }
    report = validate_workflow_graph(ui_graph)
    assert report["valid"] is True
    assert report["node_count"] == 4
    assert report["muted_dropped"] == 1
    assert report["bypass_passthrough"] == 1
    assert report["out_kind"] == "video"
    assert report["ref_images"] == 1
    assert any(s["role"] == "positive" for s in report["slots"])

    cyclic_api = {
        "1": {"class_type": "NodeA", "inputs": {"x": ["2", 0]}},
        "2": {"class_type": "NodeB", "inputs": {"y": ["1", 0]}},
    }
    cyc_report = validate_workflow_graph(cyclic_api)
    assert cyc_report["valid"] is False
    assert cyc_report["has_cycle"] is True


def test_register_and_filter_workflows() -> None:
    engine = ComicTheaterEngine()
    reg = handle_tool(
        "theater_workflow_register",
        {
            "key": "custom::ink-t2i",
            "title": "Ink Wash Portrait",
            "graph": {
                "1": {"class_type": "CLIPTextEncode", "inputs": {"prompt": "ink portrait"}},
                "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
            },
            "tags": ["ink", "portrait"],
        },
        engine=engine,
    )
    assert reg["ok"] is True
    assert reg["workflow"]["category"] == "t2i"
    assert reg["workflow"]["out_kind"] == "image"

    filtered = handle_tool("theater_workflow_list", {"category": "t2i", "query": "ink"}, engine=engine)
    assert filtered["ok"] is True
    assert filtered["total"] == 1
    assert filtered["workflows"][0]["key"] == "custom::ink-t2i"
    assert set(CATEGORIES) >= set(filtered["category_counts"].keys())


def test_prompt_compile_and_preset_search() -> None:
    engine = ComicTheaterEngine()
    search = handle_tool("theater_prompt_compile", {"mode": "search_presets", "query": "neon"}, engine=engine)
    assert search["ok"] is True
    assert search["count"] >= 1

    compiled = handle_tool(
        "theater_prompt_compile",
        {
            "style": "cinematic anime",
            "framing": "medium close-up",
            "action": "character opens lantern",
            "assets": [{"name": "Lin", "look": "dark cloak"}],
            "preset_ids": ["lt-neon", "cm-push", "ng-text"],
        },
        engine=engine,
    )
    assert compiled["ok"] is True
    assert "lantern" in compiled["positive"]
    assert "cyan and magenta neon" in compiled["positive"]
    assert "watermark" in compiled["negative"]
    assert len(compiled["digest"]) == 12


def test_queue_lifecycle_and_validation() -> None:
    engine = ComicTheaterEngine()
    bad_num = handle_tool(
        "theater_queue_submit",
        {"workflow_key": "studio::t2i-character-portrait", "params": {"5::steps": 999}},
        engine=engine,
    )
    assert bad_num["ok"] is False
    assert bad_num["error"] == "invalid_params"

    bad_opt = handle_tool(
        "theater_queue_submit",
        {"workflow_key": "studio::i2v-first-frame", "params": {"8::motion_mode": "invalid"}},
        engine=engine,
    )
    assert bad_opt["ok"] is False

    submitted = handle_tool(
        "theater_queue_submit",
        {"workflow_key": "studio::i2v-first-frame", "prompt": "slow pan", "shot_id": "shot-0001"},
        engine=engine,
    )
    assert submitted["ok"] is True
    jid = submitted["job"]["job_id"]
    assert submitted["job"]["status"] == "queued"

    started = handle_tool("theater_queue_control", {"action": "start", "job_id": jid}, engine=engine)
    assert started["job"]["status"] == "running"

    done = handle_tool("theater_queue_control", {"action": "complete", "job_id": jid}, engine=engine)
    assert done["job"]["status"] == "success"
    assert done["job"]["artifacts"][0]["simulated"] is True

    cannot_cancel = handle_tool("theater_queue_control", {"action": "cancel", "job_id": jid}, engine=engine)
    assert cannot_cancel["ok"] is False


def test_run_next_and_cancel_guard() -> None:
    engine = ComicTheaterEngine()
    j1 = engine.submit_job({"workflow_key": "studio::upscale-restore-hd"})["job"]["job_id"]
    j2 = engine.submit_job({"workflow_key": "studio::t2v-storyboard-motion"})["job"]["job_id"]

    canceled = engine.control_queue({"action": "cancel", "job_id": j1})
    assert canceled["job"]["status"] == "canceled"
    assert engine.control_queue({"action": "complete", "job_id": j1})["ok"] is False

    ran = engine.control_queue({"action": "run_next"})
    assert ran["ok"] is True
    assert ran["job"]["job_id"] == j2
    assert ran["job"]["status"] == "success"


def test_project_storyboard_and_manifest_export() -> None:
    engine = ComicTheaterEngine()
    proj = handle_tool(
        "theater_manifest_export",
        {"action": "create_project", "title": "Lantern Pilot", "ratio": "9:16"},
        engine=engine,
    )
    assert proj["ok"] is True
    pid = proj["project"]["project_id"]

    asset = handle_tool(
        "theater_manifest_export",
        {"action": "add_asset", "project_id": pid, "kind": "character", "name": "Lin", "look": "blue coat"},
        engine=engine,
    )
    assert asset["ok"] is True

    s1 = handle_tool(
        "theater_manifest_export",
        {"action": "add_shot", "project_id": pid, "shot_action": "Walk into alley", "seconds": 4},
        engine=engine,
    )
    s2 = handle_tool(
        "theater_manifest_export",
        {"action": "add_shot", "project_id": pid, "shot_action": "Open lantern", "seconds": 5},
        engine=engine,
    )
    handle_tool(
        "theater_queue_submit",
        {"workflow_key": "studio::i2v-first-frame", "shot_id": s2["shot"]["shot_id"], "prompt": "push in", "execute": True},
        engine=engine,
    )

    manifest = handle_tool("theater_manifest_export", {"action": "export_manifest", "project_id": pid}, engine=engine)
    assert manifest["ok"] is True
    assert manifest["shot_count"] == 2
    assert manifest["completed_shots"] == 1
    assert manifest["total_duration_sec"] == 9.0
    assert manifest["timeline"][1]["start_sec"] == 4.0
    assert manifest["timeline"][1]["artifact"] is not None
    assert len(manifest["digest"]) == 20
    assert s1["shot"]["shot_id"] == manifest["timeline"][0]["shot_id"]


def test_edge_cases_and_persistence(tmp_path: Path) -> None:
    store = tmp_path / "theater.json"
    engine = ComicTheaterEngine(storage_path=store)
    assert handle_tool("unknown_tool", {}, engine=engine)["ok"] is False
    assert engine.register_workflow({"key": "", "title": ""})["ok"] is False
    assert engine.register_workflow({"key": "bad", "title": "Bad", "graph": {}})["ok"] is False
    assert engine.compile_prompt({})["ok"] is False
    assert engine.submit_job({"workflow_key": "missing"})["ok"] is False
    assert engine.manifest_ops({"action": "export_manifest", "project_id": "missing"})["ok"] is False

    engine.manifest_ops({"action": "create_project", "project_id": "p-save", "title": "Saved"})
    reloaded = ComicTheaterEngine(storage_path=store)
    assert "p-save" in reloaded.projects


def test_tool_spec_cli_and_ui_compliance(tmp_path: Path, capsys) -> None:
    assert PLUGIN_ID == "superai-comic-theater"
    assert 4 <= len(TOOL_SPEC) <= 6

    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID
    assert len(listed["tools"]) == len(TOOL_SPEC)

    store = tmp_path / "cli_theater.json"
    assert main(["--store", str(store), "--tool", "theater_manifest_export", "--args", '{"action":"status"}']) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["workflow_count"] >= 6

    assert main(["--tool", "theater_workflow_list", "--args", "{bad"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False

    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected_keys = {
        "id", "slug", "name_en", "name_zh", "version", "category", "execution_mode",
        "compat", "license", "intent_tags", "summary_en", "summary_zh", "homepage", "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected_keys
    assert manifest["id"] == PLUGIN_ID
    assert manifest["category"] == "工作流与自动化"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["zero_trust_verified"] is True

    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for token in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert token in html
    low = html.lower()
    assert not re.search(r"<script[^>]+src=", low)
    assert not re.search(r"<link[^>]+href=", low)
    assert "<iframe" not in low
    assert "document.write" not in low
    assert not re.search(r"\beval\s*\(", low)
    low_no_svg_ns = low.replace("http://www.w3.org/2000/svg", "")
    assert "http://" not in low_no_svg_ns
    assert "https://" not in low_no_svg_ns
