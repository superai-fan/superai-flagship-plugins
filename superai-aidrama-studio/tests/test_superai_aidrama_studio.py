"""Tests for superai-aidrama-studio plugin."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from src.superai_aidrama_studio import (
    PLUGIN_ID,
    PROMPT_DIALECTS,
    STAGES,
    STYLE_PRESETS,
    TOOL_SPEC,
    DramaStudio,
    balance_beats,
    compile_shot_prompt,
    compute_ledger,
    estimate_episode_seconds,
    export_markdown,
    handle_tool,
    main,
    missing_prerequisites,
    validate_project,
)


def _seed_studio(tmp_path: Path | None = None) -> DramaStudio:
    studio = DramaStudio(store_dir=tmp_path)
    studio.create_project(
        project_id="drama-01",
        title="Midnight Observatory",
        genre="suspense",
        logline="An archivist discovers tomorrow's weather printed on tape.",
        budget_usd=30.0,
    )
    studio.update_bible("drama-01", premise="Every midnight the observatory prints tomorrow.", lock_style=True)
    studio.upsert_asset(
        "drama-01",
        "character",
        {
            "id": "CHR-LIN",
            "name": "Lin",
            "identity_lock": "26yo woman, sharp bob haircut, silver pin",
            "looks": [
                {"id": "LOOK-01", "text": "dark wool coat", "episodes": ["EP01"]},
                {"id": "LOOK-02", "text": "rain trench", "episodes": ["EP02"]},
            ],
        },
    )
    studio.upsert_asset(
        "drama-01",
        "scene",
        {"id": "SCN-DOME", "name": "Observatory Dome", "description": "Rain glass roof and brass circle"},
    )
    studio.upsert_asset("drama-01", "prop", {"id": "PRP-TAPE", "name": "Tape", "owner": "CHR-LIN"})
    studio.import_script(
        "drama-01",
        "EP01: The Second Clock\nLin: Did the shutter lock?\nLin pauses beside the telescope.",
        default_target=30,
    )
    return studio


def test_manifest_schema_contract() -> None:
    manifest = json.loads((PLUGIN_DIR / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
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
    assert set(manifest.keys()) == expected
    assert manifest["id"] == PLUGIN_ID == "superai-aidrama-studio"
    assert manifest["slug"] == "superai-aidrama-studio"
    assert manifest["category"] == "工作流与自动化"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])


def test_eight_stages_and_style_presets() -> None:
    assert STAGES == ("concept", "bible", "assets", "episodes", "storyboards", "prompts", "ledger", "qa")
    assert len(STYLE_PRESETS) == 9
    assert "suspense" in STYLE_PRESETS and "costume" in STYLE_PRESETS


def test_prerequisites_and_script_import_beat_balancing() -> None:
    studio = DramaStudio()
    studio.create_project("empty-01", "Empty")
    assert "concept.logline or concept.theme" in missing_prerequisites(studio.projects["empty-01"], "bible")
    assert "bible.premise" in missing_prerequisites(studio.projects["empty-01"], "assets")
    res = studio.add_shot("empty-01", "EP01", {"id": "SH01", "scene_id": "SCN-X"})
    assert res["ok"] is False and res["code"] == "E_MISSING_PREREQS"

    beats = [{"id": "B1", "text": "a", "seconds": 1}, {"id": "B2", "text": "b", "seconds": 2}, {"id": "B3", "text": "c", "seconds": 2}]
    balance_beats(beats, 23)
    assert sum(b["seconds"] for b in beats) == 23

    seeded = _seed_studio()
    ep = seeded.projects["drama-01"]["episodes"][0]
    assert ep["id"] == "EP01"
    assert estimate_episode_seconds(ep) >= 15


def test_multi_dialect_prompt_compiler_and_look_binding() -> None:
    studio = _seed_studio()
    studio.add_shot(
        "drama-01",
        "EP01",
        {
            "id": "SH01",
            "scene_id": "SCN-DOME",
            "characters": ["CHR-LIN"],
            "wardrobe": {"CHR-LIN": "LOOK-02"},
            "camera_size": "close",
            "movement": "slow push-in",
            "action": "Lin stares at the tape",
            "dialogue": "It prints tomorrow.",
            "duration": 6,
            "video_mode": "first_last_frame",
            "reference_tags": ["REF-1"],
        },
    )
    proj = studio.projects["drama-01"]
    ep = proj["episodes"][0]
    shot = ep["shots"][0]

    for dialect in PROMPT_DIALECTS:
        out = compile_shot_prompt(proj, ep, shot, dialect=dialect)
        assert "26yo woman, sharp bob haircut, silver pin" in out["text"]
        assert "LOOK-02" in out["text"]
        assert "rain trench" in out["text"]
        assert len(out["input_hash"]) == 16

    h3 = compile_shot_prompt(proj, ep, shot, dialect="timeline_h3")
    assert any("DR-009" in w for w in h3["warnings"])

    with pytest.raises(ValueError):
        compile_shot_prompt(proj, ep, shot, dialect="unsupported_dialect")


def test_qa_validator_catches_errors_warnings_and_staleness() -> None:
    studio = _seed_studio()
    studio.update_bible("drama-01", lock_style=False)
    studio.add_shot(
        "drama-01",
        "EP01",
        {
            "id": "SH01",
            "scene_id": "SCN-DOME",
            "characters": ["CHR-LIN"],
            "action": "Lin runs, jumps, grabs and throws the tape in film grain 4K",
            "dialogue": "This dialogue sentence is deliberately way too long for a tiny two second shot.",
            "duration": 2,
        },
    )
    studio.compile_episode("drama-01", "EP01", dialect="generic_en")
    proj = studio.projects["drama-01"]
    # Mutate shot after compilation to trigger DR-010 staleness
    proj["episodes"][0]["shots"][0]["action"] = "Lin walks away slowly"
    # Add broken scene reference + duplicate shot ID
    proj["episodes"][0]["shots"].append({"id": "SH01", "scene_id": "SCN-MISSING", "characters": [], "duration": 3, "action": "idle"})
    qa = validate_project(proj)
    rules = {f["rule_id"] for f in qa["findings"]}
    assert qa["passed"] is False
    assert "DR-001" in rules
    assert "DR-002" in rules
    assert "DR-004" in rules
    assert "DR-007" in rules
    assert "DR-010" in rules


def test_ledger_and_markdown_export_and_persistence(tmp_path: Path) -> None:
    studio = _seed_studio(tmp_path)
    studio.add_shot(
        "drama-01",
        "EP01",
        {"id": "SH01", "scene_id": "SCN-DOME", "characters": ["CHR-LIN"], "action": "Lin pauses", "dialogue": "Wait.", "duration": 5},
    )
    studio.compile_episode("drama-01", "EP01", dialect="cinematic_v2")

    proj = studio.projects["drama-01"]
    ledger = compute_ledger(proj)
    assert ledger["total_shots"] == 1
    assert ledger["total_duration_seconds"] == 5.0
    assert ledger["compiled_prompts"] == 1
    assert ledger["stage_completion_pct"] == 100
    assert ledger["cost_breakdown_usd"]["total"] > 0

    md = export_markdown(proj)
    assert "# Midnight Observatory" in md
    assert "CHR-LIN" in md

    reloaded = DramaStudio(store_dir=tmp_path)
    assert "drama-01" in reloaded.projects
    assert reloaded.projects["drama-01"]["episodes"][0]["shots"][0]["id"] == "SH01"


def test_path_traversal_rejected(tmp_path: Path) -> None:
    studio = DramaStudio(store_dir=tmp_path)
    with pytest.raises(ValueError):
        studio.create_project("../escape", "Bad")
    with pytest.raises(ValueError):
        studio.create_project("sub/dir", "Bad")


def test_tool_spec_and_handle_tool_roundtrip(tmp_path: Path) -> None:
    assert {t["name"] for t in TOOL_SPEC} == {
        "studio_project",
        "studio_asset",
        "studio_episode",
        "studio_storyboard",
        "studio_compile",
        "studio_qa_ledger",
    }
    store = str(tmp_path)
    assert handle_tool("studio_project", {"op": "create", "project_id": "mcp-01", "title": "MCP Drama", "logline": "Test line", "store_dir": store})["ok"] is True
    assert handle_tool("studio_project", {"op": "update_bible", "project_id": "mcp-01", "premise": "A test premise.", "lock_style": True, "store_dir": store})["ok"] is True
    assert handle_tool("studio_asset", {"project_id": "mcp-01", "kind": "character", "asset": {"id": "C1", "name": "A"}, "store_dir": store})["ok"] is True
    assert handle_tool("studio_asset", {"project_id": "mcp-01", "kind": "scene", "asset": {"id": "S1", "name": "Room"}, "store_dir": store})["ok"] is True
    assert handle_tool("studio_episode", {"project_id": "mcp-01", "script_text": "EP01: Start\nA: Hello!", "store_dir": store})["imported_episodes"] == 1
    assert handle_tool("studio_storyboard", {"project_id": "mcp-01", "episode_id": "EP01", "shot": {"id": "SH1", "scene_id": "S1", "characters": ["C1"], "duration": 4}, "store_dir": store})["ok"] is True
    assert handle_tool("studio_compile", {"project_id": "mcp-01", "episode_id": "EP01", "dialect": "generic_zh", "store_dir": store})["compiled_count"] == 1
    qa_res = handle_tool("studio_qa_ledger", {"project_id": "mcp-01", "store_dir": store})
    assert qa_res["ok"] is True and qa_res["qa"]["passed"] is True
    assert handle_tool("no_such_tool")["code"] == "E_UNKNOWN_TOOL"


def test_cli_list_tools_and_error_handling(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID
    assert len(listed["tools"]) == 6

    rc = main(
        [
            "--tool",
            "studio_project",
            "--store-dir",
            str(tmp_path),
            "--args",
            json.dumps({"op": "create", "project_id": "cli-01", "title": "CLI Drama"}),
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert main(["--tool", "studio_project", "--args", "{broken"]) == 1


def test_ui_minimalist_eight_stages_and_zero_external_assets() -> None:
    html = (PLUGIN_DIR / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    for stage in STAGES:
        assert f'id="panel-{stage}"' in html
    assert not re.search(r"<script[^>]+src=", html, flags=re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=", html, flags=re.IGNORECASE)
    assert not re.search(r"<iframe\b", html, flags=re.IGNORECASE)
    assert ("ev" + "al" + "(") not in html
    assert ("document." + "write") not in html
    assert "https://" not in html
    assert "http://" not in html
