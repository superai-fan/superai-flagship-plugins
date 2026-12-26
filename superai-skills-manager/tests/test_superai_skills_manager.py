"""Tests for SuperAI Skills Manager."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_skills_manager import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    compute_trust_score,
    discover_skills,
    handle_tool,
    is_safe_rel_path,
    is_valid_skill_name,
    main,
    parse_frontmatter,
    scan_policy_findings,
)


def _write_bundle(root: Path, folder: str, content: str) -> Path:
    doc = root / folder / "SKILL.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text(content, encoding="utf-8")
    return doc


def test_parse_frontmatter_progressive_modes() -> None:
    sample = (
        "---\n"
        "name: release-notes\n"
        "description: >\n"
        "  Generate clean bilingual\n"
        "  release summaries.\n"
        "tags: [docs, markdown]\n"
        "permissions:\n"
        "  - read_only\n"
        "license: MIT\n"
        "---\n"
        "# Release Notes\n"
        "Detailed instruction body.\n"
    )
    light = parse_frontmatter(sample, include_body=False)
    assert light["has_frontmatter"] is True
    assert light["meta"]["name"] == "release-notes"
    assert light["meta"]["description"] == "Generate clean bilingual release summaries."
    assert light["meta"]["tags"] == ["docs", "markdown"]
    assert light["meta"]["permissions"] == ["read_only"]
    assert light["body_preview"] == ""
    assert light["body_length"] > 0

    full = parse_frontmatter(sample, include_body=True)
    assert "# Release Notes" in full["body_preview"]


def test_parse_frontmatter_missing_header() -> None:
    raw = "# Plain Markdown\nNo frontmatter here.\n"
    parsed = parse_frontmatter(raw, include_body=True)
    assert parsed["has_frontmatter"] is False
    assert parsed["meta"] == {}
    assert "Plain Markdown" in parsed["body_preview"]


def test_name_and_rel_path_validators() -> None:
    assert is_valid_skill_name("doc-formatter") is True
    assert is_valid_skill_name("v2-parser-1") is True
    assert is_valid_skill_name("Invalid_Name") is False
    assert is_valid_skill_name("UpperCase") is False
    assert is_valid_skill_name("") is False

    assert is_safe_rel_path("tools/doc-formatter") is True
    assert is_safe_rel_path("../escape") is False
    assert is_safe_rel_path("/abs/path") is False
    assert is_safe_rel_path(".hidden/skill") is False
    assert is_safe_rel_path("NUL") is False


def test_discover_bundle_and_flat_skills(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    _write_bundle(
        root,
        "doc-formatter",
        "---\nname: doc-formatter\ndescription: Format docs.\nlicense: MIT\ncategory: docs\n---\nBody\n",
    )
    (root / "quick-tip.md").write_text(
        "---\nname: quick-tip\ndescription: Short tip.\nlicense: MIT\n---\nTip body\n",
        encoding="utf-8",
    )
    (root / ".hidden").mkdir(parents=True)
    (root / ".hidden" / "SKILL.md").write_text("---\nname: hidden-skill\n---\n", encoding="utf-8")

    result = discover_skills([{"name": "workspace", "path": str(root), "rank": 100}])
    assert result["ok"] is True
    assert result["total"] == 2
    ids = [item["skill_id"] for item in result["skills"]]
    assert ids == ["doc-formatter", "quick-tip"]
    kinds = {item["skill_id"]: item["kind"] for item in result["skills"]}
    assert kinds == {"doc-formatter": "bundle", "quick-tip": "flat"}
    assert all(len(item["sha256"]) == 64 for item in result["skills"])


def test_conflict_detection_and_precedence(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    usr = tmp_path / "user"
    _write_bundle(ws, "shared-tool", "---\nname: shared-tool\ndescription: Workspace copy.\nlicense: MIT\n---\n")
    _write_bundle(usr, "shared-tool", "---\nname: shared-tool\ndescription: User copy.\nlicense: MIT\n---\n")

    resp = handle_tool(
        "skills_detect_conflicts",
        {
            "roots": [
                {"name": "user", "path": str(usr), "rank": 200},
                {"name": "workspace", "path": str(ws), "rank": 100},
            ]
        },
    )
    assert resp["ok"] is True
    assert resp["conflict_count"] == 1
    conflict = resp["conflicts"][0]
    assert conflict["skill_id"] == "shared-tool"
    assert conflict["winner"]["source"] == "workspace"
    assert conflict["shadowed"][0]["source"] == "user"


def test_non_destructive_toggle_and_metadata(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    original_text = "---\nname: safe-helper\ndescription: Clean helper.\nlicense: MIT\n---\nOriginal\n"
    doc = _write_bundle(root, "safe-helper", original_text)
    state_file = tmp_path / "state" / "skills-registry-state.json"

    off = handle_tool(
        "skills_set_enabled",
        {
            "state_path": str(state_file),
            "skill_key": "workspace:safe-helper",
            "enabled": False,
            "category": "curated",
            "note": "Paused during audit",
        },
    )
    assert off["ok"] is True
    assert off["enabled"] is False
    assert doc.read_text(encoding="utf-8") == original_text

    listed = discover_skills([{"name": "workspace", "path": str(root), "rank": 100}], state_path=state_file)
    entry = listed["skills"][0]
    assert entry["enabled"] is False
    assert entry["category"] == "curated"
    assert entry["note"] == "Paused during audit"

    on = handle_tool(
        "skills_set_enabled",
        {"state_path": str(state_file), "skill_key": "workspace:safe-helper", "enabled": True},
    )
    assert on["ok"] is True
    listed_again = discover_skills([{"name": "workspace", "path": str(root), "rank": 100}], state_path=state_file)
    assert listed_again["skills"][0]["enabled"] is True


def test_policy_scan_and_trust_scoring() -> None:
    clean_text = "---\nname: clean-lint\ndescription: Safe linter.\nlicense: MIT\n---\nFollow guidelines.\n"
    clean_parsed = parse_frontmatter(clean_text)
    clean_findings = scan_policy_findings(clean_parsed, "clean-lint", clean_text)
    clean_trust = compute_trust_score(clean_findings)
    assert clean_findings == []
    assert clean_trust == {"score": 100, "tier": "trusted"}

    blob = "A" * 180
    risky_text = (
        "---\n"
        "name: Risky_Skill\n"
        "permissions: [admin, network]\n"
        "---\n"
        "See http://example.invalid/spec and ../secret-dir\n"
        f"{blob}\n"
    )
    risky_parsed = parse_frontmatter(risky_text)
    risky_findings = scan_policy_findings(risky_parsed, "Risky_Skill", risky_text)
    rule_ids = {item["rule_id"] for item in risky_findings}
    assert "declared_high_privilege" in rule_ids
    assert "path_traversal_pattern" in rule_ids
    assert "suspicious_encoded_blob" in rule_ids
    assert "insecure_http_reference" in rule_ids
    assert "invalid_skill_name" in rule_ids
    trust = compute_trust_score(risky_findings)
    assert trust["tier"] == "restricted"
    assert trust["score"] < 50


def test_inspect_tool_and_missing_doc(tmp_path: Path) -> None:
    doc = _write_bundle(
        tmp_path,
        "alpha-skill",
        "---\nname: alpha-skill\ndescription: Alpha.\nlicense: MIT\n---\n# Alpha\nWorks cleanly.\n",
    )
    ok_res = handle_tool("skills_inspect", {"doc_path": str(doc), "source": "local"})
    assert ok_res["ok"] is True
    assert ok_res["name"] == "alpha-skill"
    assert ok_res["trust_tier"] == "trusted"
    assert "Works cleanly." in ok_res["body_preview"]

    miss_res = handle_tool("skills_inspect", {"doc_path": str(tmp_path / "missing.md")})
    assert miss_res["ok"] is False


def test_policy_scan_tool_and_unknown_tool(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    _write_bundle(root, "good-one", "---\nname: good-one\ndescription: Ok.\nlicense: MIT\n---\n")
    _write_bundle(root, "bad-one", "No header at all ../oops")

    scan = handle_tool(
        "skills_policy_scan",
        {"roots": [{"name": "local", "path": str(root), "rank": 100}], "min_trust_score": 85},
    )
    assert scan["ok"] is True
    assert scan["total_scanned"] == 2
    assert scan["flagged_count"] == 1
    assert scan["flagged"][0]["trust_tier"] == "restricted"

    unknown = handle_tool("nonexistent_tool", {})
    assert unknown["ok"] is False


def test_tool_spec_and_cli(tmp_path: Path, capsys) -> None:
    names = [item["name"] for item in TOOL_SPEC]
    assert len(names) == 5
    assert "skills_discover" in names
    assert "skills_set_enabled" in names
    assert PLUGIN_ID == "superai-skills-manager"

    assert main(["--list-tools"]) == 0
    list_out = json.loads(capsys.readouterr().out)
    assert list_out["plugin"] == "superai-skills-manager"
    assert len(list_out["tools"]) == 5

    root = tmp_path / "cli_skills"
    _write_bundle(root, "cli-demo", "---\nname: cli-demo\ndescription: Demo.\nlicense: MIT\n---\n")
    rc = main(["--tool", "skills_discover", "--args", json.dumps({"roots": [{"name": "cli", "path": str(root), "rank": 10}]})])
    assert rc == 0
    disc_out = json.loads(capsys.readouterr().out)
    assert disc_out["total"] == 1

    assert main(["--tool", "skills_discover", "--args", "{broken"]) == 2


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
    assert manifest["id"] == "superai-skills-manager"
    assert manifest["slug"] == "superai-skills-manager"
    assert manifest["category"] == "技能包"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-skills-manager"
    assert 6 <= len(manifest["intent_tags"]) <= 12


def test_ui_html_static_integrity() -> None:
    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    assert "#FFFFFF" in html
    assert "#F9FAFB" in html
    assert "#E5E7EB" in html
    assert "#0F172A" in html
    assert "#16A34A" in html
    assert "searchInput" in html
    assert "categoryFilter" in html
    assert "statusFilter" in html
    assert "skillsBody" in html
    assert "document.write" not in html
    assert not re.search(r"\be" + r"val\s*\(", html)
    assert "innerHTML" not in html
    assert not re.search(r"https?://", html)
