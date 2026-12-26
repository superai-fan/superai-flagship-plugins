"""Unit and contract tests for superai-plugin-market."""

from __future__ import annotations

import json
import re
import runpy
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src import (  # noqa: E402
    OFFICIAL_CATEGORIES,
    PLUGIN_ID,
    TOOL_SPEC,
    PluginMarketEngine,
    compare_semver,
    handle_tool,
    is_upgrade,
    main,
    parse_semver,
    satisfies_range,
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


def test_manifest_matches_v2_schema_constraints() -> None:
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    assert set(manifest.keys()) == EXPECTED_MANIFEST_KEYS
    assert manifest["id"] == PLUGIN_ID == "superai-plugin-market"
    assert manifest["slug"] == "superai-plugin-market"
    assert manifest["category"] == "插件市场与管理"
    assert manifest["execution_mode"] == "hybrid"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-plugin-market"
    assert manifest["zero_trust_verified"] is True


def test_all_23_official_categories_present_and_populated() -> None:
    engine = PluginMarketEngine()
    res = engine.list_categories()
    assert res["total_categories"] == 23
    assert len(OFFICIAL_CATEGORIES) == 23
    assert [c["category"] for c in res["categories"]] == list(OFFICIAL_CATEGORIES)
    assert all(c["total"] >= 1 for c in res["categories"])
    populated = engine.list_categories(only_populated=True)
    assert populated["returned"] == 23


def test_bilingual_search_filter_sort_and_pagination() -> None:
    engine = PluginMarketEngine()
    mem = engine.search_plugins(query="记忆")
    assert mem["total"] >= 2
    assert all(p["category"] == "记忆" for p in mem["items"])

    by_mode = engine.search_plugins(execution_mode="skill_md")
    assert by_mode["total"] >= 2
    assert all(p["execution_mode"] == "skill_md" for p in by_mode["items"])

    by_cat = engine.search_plugins(category="安全与权限")
    assert by_cat["total"] == 1
    assert by_cat["items"][0]["id"] == "superai-zero-trust-guard"

    paged = engine.search_plugins(sort_by="downloads", limit=3, offset=1)
    assert len(paged["items"]) == 3
    assert paged["items"][0]["downloads_30d"] >= paged["items"][1]["downloads_30d"] >= paged["items"][2]["downloads_30d"]

    installed = engine.search_plugins(installed_only=True)
    assert installed["total"] >= 5
    assert all(p["installed"] for p in installed["items"])


def test_semver_parsing_comparison_and_upgrade_guard() -> None:
    parsed = parse_semver("v1.2.3-rc.10+build.5")
    assert parsed is not None
    assert (parsed.major, parsed.minor, parsed.patch, parsed.prerelease) == (1, 2, 3, ("rc", "10"))
    assert parse_semver("not-a-version") is None

    assert compare_semver("1.0.0-rc.9", "1.0.0-rc.10") == -1
    assert compare_semver("1.0.0-beta.1", "1.0.0") == -1
    assert compare_semver("1.0.0+abc", "1.0.0+xyz") == 0
    assert compare_semver("bad", "1.0.0") is None

    assert is_upgrade("1.0.0", "1.1.0") is True
    assert is_upgrade("1.1.0", "1.0.0") is False
    assert is_upgrade("1.0.0", "1.0.0") is False
    assert is_upgrade("1.0.0", "invalid") is False


def test_host_compatibility_ranges_and_verdicts() -> None:
    assert satisfies_range("1.2.3", "*") is True
    assert satisfies_range("1.2.3", "^1.0.0") is True
    assert satisfies_range("2.0.0", "^1.0.0") is False
    assert satisfies_range("1.0.9", "~1.0.2") is True
    assert satisfies_range("1.1.0", "~1.0.2") is False
    assert satisfies_range("1.0.0", ">=0.9.0 <1.5.0") is True
    assert satisfies_range("1.5.0", ">=0.9.0 <1.5.0") is False
    assert satisfies_range("2.0.0", "^1.0.0 || ^2.0.0") is True
    assert satisfies_range("1.0.0", "broken >=") is None

    engine = PluginMarketEngine()
    compat_ok = engine.check_compatibility("superai-runtime-doctor", host_version="1.2.0")
    assert compat_ok["compatibility"]["status"] == "compatible"

    compat_low = engine.check_compatibility("superai-runtime-doctor", host_version="0.9.0")
    assert compat_low["compatibility"]["status"] == "incompatible"
    assert compat_low["compatibility"]["direction"] == "belowMin"

    compat_high = engine.check_compatibility("superai-runtime-doctor", host_version="2.5.0")
    assert compat_high["compatibility"]["status"] == "incompatible"
    assert compat_high["compatibility"]["direction"] == "aboveMax"


def test_update_checks_and_channel_resolution() -> None:
    engine = PluginMarketEngine()
    stable = engine.check_updates(plugin_ids=["superai-plugin-market", "superai-zero-trust-guard"], channel="stable")
    by_id = {row["id"]: row for row in stable["results"]}
    assert by_id["superai-plugin-market"]["update_available"] is False
    assert by_id["superai-zero-trust-guard"]["update_available"] is True
    assert by_id["superai-zero-trust-guard"]["target_version"] == "1.1.0"

    beta = engine.check_updates(plugin_ids=["superai-plugin-market"], channel="beta")
    assert beta["results"][0]["update_available"] is True
    assert beta["results"][0]["target_version"] == "1.1.0-beta.2"

    dev = engine.check_updates(plugin_ids=["superai-plugin-market"], channel="dev")
    assert dev["results"][0]["target_version"] == "1.2.0-dev.1"

    missing = engine.check_updates(plugin_ids=["superai-flow-orchestrator", "superai-unknown"])
    assert missing["results"][0]["status"] == "not_installed"
    assert missing["results"][1]["status"] == "not_found"


def test_lifecycle_state_machine_dry_run_apply_and_guards(tmp_path: Path) -> None:
    state_file = tmp_path / "market_state.json"
    engine = PluginMarketEngine(state_path=state_file)

    # Dry-run install does not mutate state
    dry = engine.plan_lifecycle("install", "superai-flow-orchestrator", dry_run=True)
    assert dry["ok"] is True
    assert dry["applied"] is False
    assert dry["from_state"] == "available"
    assert dry["to_state"] == "installed_enabled"
    assert len(dry["steps"]) >= 3
    assert engine.search_plugins(query="superai-flow-orchestrator")["items"][0]["installed"] is False

    # Incompatible install is blocked
    blocked = engine.plan_lifecycle("install", "superai-runtime-doctor", host_version="0.8.0", dry_run=False)
    assert blocked["ok"] is False
    assert blocked["applied"] is False
    assert any("host_incompatible" in b for b in blocked["blockers"])

    # Real install persists state
    applied = engine.plan_lifecycle("install", "superai-flow-orchestrator", dry_run=False)
    assert applied["ok"] is True and applied["applied"] is True
    assert state_file.exists()

    # Disable -> Enable
    dis = engine.plan_lifecycle("disable", "superai-flow-orchestrator", dry_run=False)
    assert dis["ok"] is True and dis["to_state"] == "installed_disabled"
    ena = engine.plan_lifecycle("enable", "superai-flow-orchestrator", dry_run=False)
    assert ena["ok"] is True and ena["to_state"] == "installed_enabled"

    # Update refuses downgrade
    downgrade = engine.plan_lifecycle("update", "superai-zero-trust-guard", target_version="0.9.0", dry_run=False)
    assert downgrade["ok"] is False and "not_an_upgrade" in downgrade["blockers"]

    # Update succeeds forwards
    upd = engine.plan_lifecycle("update", "superai-zero-trust-guard", dry_run=False)
    assert upd["ok"] is True and upd["current_version"] == "1.1.0"

    # Uninstall requires confirm and protects core market plugin
    no_confirm = engine.plan_lifecycle("uninstall", "superai-flow-orchestrator", dry_run=False, confirm=False)
    assert no_confirm["ok"] is False and "confirmation_required" in no_confirm["blockers"]

    protected = engine.plan_lifecycle("uninstall", "superai-plugin-market", dry_run=False, confirm=True)
    assert protected["ok"] is False and "protected_core_plugin" in protected["blockers"]

    removed = engine.plan_lifecycle("uninstall", "superai-flow-orchestrator", dry_run=False, confirm=True)
    assert removed["ok"] is True and removed["applied"] is True and removed["to_state"] == "available"

    # Reloaded engine preserves state
    reloaded = PluginMarketEngine(state_path=state_file)
    assert reloaded.search_plugins(query="superai-zero-trust-guard")["items"][0]["version"] == "1.1.0"


def test_groups_crud_and_single_theme_exclusivity() -> None:
    engine = PluginMarketEngine()
    assert engine.manage_groups("create", name="focus")["ok"] is True
    assert engine.manage_groups("create", name="focus")["ok"] is False

    # Install second theme so we can verify exclusivity rule
    assert engine.plan_lifecycle("install", "superai-theme-slate", dry_run=False)["ok"] is True
    dual_theme = engine.manage_groups("set_members", name="focus", members=["superai-theme-mono", "superai-theme-slate"])
    assert dual_theme["ok"] is False
    assert dual_theme["error"] == "at_most_one_theme_per_group"

    valid = engine.manage_groups("set_members", name="focus", members=["superai-theme-mono", "superai-usage-ledger"])
    assert valid["ok"] is True
    assert engine.manage_groups("toggle", name="focus", enabled=False)["ok"] is True
    listing = engine.manage_groups("list")
    focus = next(g for g in listing["groups"] if g["name"] == "focus")
    assert focus["state"] == "all_off"

    assert engine.manage_groups("rename", name="focus", new_name="review")["ok"] is True
    assert engine.manage_groups("delete", name="review")["ok"] is True


def test_tool_spec_handle_tool_and_error_cases() -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    names = [t["name"] for t in TOOL_SPEC]
    assert set(names) == {
        "market_list_categories",
        "market_search_plugins",
        "market_check_updates",
        "market_check_compatibility",
        "market_plan_lifecycle",
        "market_manage_groups",
    }

    assert handle_tool("market_list_categories", {})["total_categories"] == 23
    assert handle_tool("market_search_plugins", {"query": "插件市场"})["total"] >= 1
    assert handle_tool("market_check_updates", {"channel": "stable"})["checked"] >= 1
    assert handle_tool("market_check_compatibility", {"plugin_id": "superai-plugin-market"})["compatibility"]["status"] == "compatible"
    assert handle_tool("market_plan_lifecycle", {"action": "install", "plugin_id": "superai-skill-atlas", "dry_run": True})["dry_run"] is True
    assert handle_tool("market_manage_groups", {"action": "list"})["ok"] is True

    with pytest.raises(ValueError):
        handle_tool("market_nonexistent", {})
    with pytest.raises(ValueError):
        PluginMarketEngine().search_plugins(category="不存在的分类")
    with pytest.raises(ValueError):
        PluginMarketEngine().search_plugins(execution_mode="invalid_mode")
    with pytest.raises(KeyError):
        PluginMarketEngine().check_compatibility("superai-missing-id")


def test_cli_list_tools_invoke_and_error_exit(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID
    assert len(listed["tools"]) == 6

    monkeypatch.setattr(
        sys,
        "argv",
        ["superai_plugin_market", "--tool", "market_list_categories", "--args", "{}"],
    )
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("src.superai_plugin_market", run_name="__main__")
    assert exc_info.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_categories"] == 23

    assert main(["--tool", "market_list_categories", "--args", "{bad-json"]) == 2
    assert main(["--tool", "market_unknown", "--args", "{}"]) == 1


def test_ui_html_self_contained_palette_and_23_categories() -> None:
    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    for cat in OFFICIAL_CATEGORIES:
        assert cat in html

    assert not re.search(r"<script[^>]+src=", html, re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=", html, re.IGNORECASE)
    assert "<iframe" not in html.lower()
    blocked_call = "".join(("ev", "al", "("))
    blocked_doc = "".join(("document", ".", "write", "("))
    assert blocked_call not in html
    assert blocked_doc not in html

    urls = set(re.findall(r"https?://[^\s\"'<>)]+", html))
    allowed = {
        "https://superai.fan",
        "https://superai.fan/plugins/superai-plugin-market",
        "https://github.com/superai-fan",
    }
    assert urls.issubset(allowed)


def test_clean_room_source_has_no_network_imports_or_dynamic_exec() -> None:
    src_text = (PLUGIN_ROOT / "src" / "superai_plugin_market.py").read_text(encoding="utf-8")
    for mod in ("requests", "urllib", "httpx", "aiohttp", "socket"):
        assert not re.search(rf"^\s*(?:import|from)\s+{mod}\b", src_text, re.MULTILINE)
    dyn_pat = r"\b" + "".join(("ev", "al")) + r"\s*\(|\b" + "".join(("ex", "ec")) + r"\s*\(|" + "".join(("__", "import", "__")) + r"\s*\("
    assert not re.search(dyn_pat, src_text)
    assert "".join(("except ", "Exception", ": pass")) not in src_text
