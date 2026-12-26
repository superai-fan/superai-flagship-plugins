"""Unit and contract tests for superai-pet-companion."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src import (  # noqa: E402
    ITEM_CATALOG,
    PET_STATES,
    PLUGIN_ID,
    TOOL_SPEC,
    PetCompanionEngine,
    clamp_viewport_position,
    handle_tool,
    main,
)

EXPECTED_MANIFEST_KEYS = {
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


def test_manifest_matches_v2_schema() -> None:
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    assert set(manifest.keys()) == EXPECTED_MANIFEST_KEYS
    assert manifest["id"] == PLUGIN_ID == "superai-pet-companion"
    assert manifest["slug"] == "superai-pet-companion"
    assert manifest["category"] == "娱乐"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-pet-companion"
    assert manifest["zero_trust_verified"] is True


def test_interactions_shop_wallet_and_persistence(tmp_path: Path) -> None:
    state_file = tmp_path / "pet_state.json"
    pet = PetCompanionEngine(state_path=state_file)
    assert len(PET_STATES) == 8
    assert len(ITEM_CATALOG) >= 5

    # Pat boosts mood/affinity
    before_mood = pet.status()["mood"]
    res_pat = pet.interact("pat")
    assert res_pat["ok"] is True and res_pat["vitals"]["mood"] >= before_mood

    # Buy snack deducts coins and adds inventory
    buy = pet.interact("buy", item_id="star_bento")
    assert buy["ok"] is True and buy["coins"] == 95 and buy["inventory"]["star_bento"] == 1

    # Feed consumes snack and restores fullness
    feed = pet.interact("feed", item_id="star_bento")
    assert feed["ok"] is True and feed["state"] == "snack"
    assert feed["inventory"]["star_bento"] == 0

    # Play consumes toy
    play = pet.interact("play", item_id="plush_ball")
    assert play["ok"] is True and play["state"] == "play"
    assert pet.interact("play")["ok"] is False

    # Insufficient coins rejected without overwriting persisted balance
    pet._data["coins"] = 2
    assert pet.interact("buy", item_id="star_bento")["ok"] is False
    assert state_file.exists()

    reloaded = PetCompanionEngine(state_path=state_file)
    assert reloaded.status()["coins"] == 95


def test_tick_decay_and_nap_recovery() -> None:
    pet = PetCompanionEngine()
    start_energy = pet.status()["energy"]
    start_hunger = pet.status()["hunger"]
    t1 = pet.tick(60)
    assert t1["energy"] < start_energy
    assert t1["hunger"] < start_hunger

    pet.interact("nap")
    nap_energy = pet.status()["energy"]
    t2 = pet.tick(30)
    assert t2["energy"] >= nap_energy

    with pytest.raises(ValueError):
        pet.tick(0)


def test_work_mirroring_and_chatter_bubbles() -> None:
    pet = PetCompanionEngine()
    start_coins = pet.status()["coins"]
    busy = pet.set_work_status("running")
    assert busy["state"] == "busy"
    assert busy["chatter"]["zh"] and busy["chatter"]["en"]

    done = pet.set_work_status("completed", reward_coins=25)
    assert done["earned_coins"] == 25
    assert done["coins"] == start_coins + 25

    paused = pet.set_work_status("paused")
    assert paused["state"] == "nap"

    with pytest.raises(ValueError):
        pet.set_work_status("exploded")


def test_viewport_bounds_clamping_and_facing() -> None:
    clamped = clamp_viewport_position(-50, 999, viewport_width=800, viewport_height=600, pet_size=96, margin=12, vx=-10)
    assert clamped["clamped"] is True
    assert clamped["x"] == 12
    assert clamped["y"] == 600 - 96 - 12
    assert clamped["facing"] == "left"

    pet = PetCompanionEngine()
    moved = pet.move_to(200, 150, vx=20, viewport_width=800, viewport_height=600)
    assert moved["ok"] is True and moved["facing"] == "right" and moved["state"] == "dragged"


def test_tool_spec_handle_tool_and_errors() -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    assert {t["name"] for t in TOOL_SPEC} == {
        "pet_get_status",
        "pet_interact",
        "pet_tick",
        "pet_mirror_work",
        "pet_move_and_clamp",
        "pet_chatter",
    }
    assert handle_tool("pet_get_status", {})["ok"] is True
    assert handle_tool("pet_interact", {"action": "walk"})["state"] == "walk"
    assert handle_tool("pet_tick", {"minutes": 15})["ok"] is True
    assert handle_tool("pet_mirror_work", {"work_status": "idle"})["state"] == "idle"
    assert handle_tool("pet_move_and_clamp", {"x": 100, "y": 100})["ok"] is True
    assert handle_tool("pet_chatter", {"topic": "done"})["ok"] is True

    with pytest.raises(ValueError):
        handle_tool("pet_unknown", {})


def test_cli_list_tools_invoke_and_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID and len(listed["tools"]) == 6

    assert main(["--tool", "pet_get_status", "--args", "{}"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["name"] == "Kubo"

    assert main(["--tool", "pet_get_status", "--args", "{bad"]) == 2
    assert main(["--tool", "pet_unknown", "--args", "{}"]) == 1


def test_ui_html_self_contained_inline_svg_and_palette() -> None:
    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert "<svg" in html
    assert not re.search(r"<script[^>]+src=", html, re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=", html, re.IGNORECASE)
    assert "<iframe" not in html.lower()
    assert "<img" not in html.lower()
    assert "".join(("ev", "al", "(")) not in html
    assert "".join(("document", ".", "write", "(")) not in html

    urls = set(re.findall(r"https?://[^\s\"'<>)]+", html))
    assert urls.issubset({
        "https://superai.fan",
        "https://superai.fan/plugins/superai-pet-companion",
        "https://github.com/superai-fan",
    })


def test_clean_room_source_has_no_network_or_dynamic_exec() -> None:
    src_text = (PLUGIN_ROOT / "src" / "superai_pet_companion.py").read_text(encoding="utf-8")
    for mod in ("requests", "urllib", "httpx", "aiohttp", "socket", "subprocess"):
        assert not re.search(rf"^\s*(?:import|from)\s+{mod}\b", src_text, re.MULTILINE)
    dyn_pat = r"\b" + "".join(("ev", "al")) + r"\s*\(|\b" + "".join(("ex", "ec")) + r"\s*\(|" + "".join(("__", "import", "__")) + r"\s*\("
    assert not re.search(dyn_pat, src_text)
    assert "".join(("except ", "Exception", ": pass")) not in src_text
