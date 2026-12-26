"""Pytest suite for superai-pro-sidebar (per-conversation isolated workbench)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_pro_sidebar import (
    PLUGIN_ID,
    SidebarManager,
    TOOL_SPEC,
    build_file_tree,
    compute_file_diff,
    create_default_registry,
    handle_tool,
    main,
    normalize_workspace_path,
    register_tab,
    register_viewer,
    resolve_viewer,
    search_files,
)


def test_manifest_and_ui_hygiene() -> None:
    assert PLUGIN_ID == "superai-pro-sidebar"
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
        "id", "slug", "name_en", "name_zh", "version", "category", "execution_mode",
        "compat", "license", "intent_tags", "summary_en", "summary_zh", "homepage",
        "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected
    assert manifest["id"] == PLUGIN_ID
    assert manifest["category"] == "UI 增强"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True

    html = (PLUGIN_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    forbidden_tokens = (
        "<script " + 'src="http',
        "<link " + 'href="http',
        "<iframe " + 'src="http',
        "document." + "write",
        "create" + "Element('script')",
        "ev" + "al(",
        "new " + "Function(",
    )
    for forbidden in forbidden_tokens:
        assert forbidden not in html
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html


def test_path_normalization_blocks_traversal() -> None:
    assert normalize_workspace_path("src\\app.py") == "src/app.py"
    assert normalize_workspace_path("./docs/notes.md") == "docs/notes.md"

    for bad in ("../outside/secret.txt", "src/../../secret", "/abs/path", "D:\\temp\\a.txt", ".git/config", "node_modules/x.js", "a\x00b.txt", ""):
        with pytest.raises(ValueError):
            normalize_workspace_path(bad)


def test_per_conversation_isolation_and_buffer_lifecycle() -> None:
    mgr = SidebarManager()
    mgr.edit_file("conv-1", "src/app.py", 'def greet(name: str) -> str:\n    return f"Hi, {name}!"\n')
    mgr.edit_file("conv-1", "src/new_helper.py", "def helper():\n    return 42\n")
    mgr.add_task("conv-1", "Ship sidebar")
    mgr.enqueue_side_chat("conv-1", "Explain diff stats")

    snap1 = mgr.get_snapshot("conv-1")
    snap2 = mgr.get_snapshot("conv-2")
    assert snap1["dirty_count"] == 2
    assert len(snap1["tasks"]) == 1
    assert len(snap1["side_chat"]) == 1

    # conv-2 remains completely clean and isolated
    assert snap2["dirty_count"] == 0
    assert snap2["tasks"] == []
    assert snap2["side_chat"] == []

    # Save and revert behavior
    saved = mgr.save_file("conv-1", "src/app.py")
    assert saved["saved"] is True
    assert saved["buffer"]["dirty"] is False

    reverted = mgr.revert_file("conv-1", "src/new_helper.py")
    assert reverted["removed"] is True
    assert mgr.get_snapshot("conv-1")["dirty_count"] == 0


def test_file_tree_and_search() -> None:
    mgr = SidebarManager()
    mgr.edit_file("conv-t", "src/app.py", "changed content line\n")
    state = mgr._ensure("conv-t")
    tree = build_file_tree(state["buffers"], mgr.registry)
    assert tree["type"] == "dir"
    assert tree["has_dirty"] is True
    child_names = [c["name"] for c in tree["children"]]
    assert child_names[:2] == ["docs", "src"]  # folders first

    hits = search_files(state["buffers"], "changed")
    assert len(hits) == 1
    assert hits[0]["path"] == "src/app.py"
    assert hits[0]["line"] == 1


def test_line_diff_generator() -> None:
    diff = compute_file_diff("src/app.py", "a\nb\nc\n", "a\nB\nc\nd\n")
    assert diff["changed"] is True
    assert diff["added"] == 2
    assert diff["removed"] == 1
    assert any(row["kind"] == "insert" and row["text"] == "B" for row in diff["rows"])
    assert any(row["kind"] == "delete" and row["text"] == "b" for row in diff["rows"])
    assert "@@" in diff["unified"]

    mgr = SidebarManager()
    mgr.edit_file("conv-d", "README.md", "# Updated\n")
    changes = mgr.diff_changes("conv-d")
    assert changes["file_count"] == 1
    assert changes["files"][0]["path"] == "README.md"


def test_tasks_and_side_chat_queue() -> None:
    mgr = SidebarManager()
    t = mgr.add_task("conv-x", "Verify tests", kind="subagent")
    assert t["status"] == "pending"
    t2 = mgr.update_task("conv-x", t["id"], "done")
    assert t2["status"] == "done"

    m1 = mgr.enqueue_side_chat("conv-x", "First question", model="fast-model")
    m2 = mgr.enqueue_side_chat("conv-x", "Second question")
    revoked = mgr.revoke_side_chat("conv-x", m1["id"])
    assert revoked["status"] == "revoked"
    with pytest.raises(ValueError):
        mgr.revoke_side_chat("conv-x", m1["id"])

    promoted = mgr.promote_side_chat("conv-x", m2["id"])
    assert promoted["promoted"] is True
    assert promoted["status"] == "promoted"


def test_extensible_tab_and_viewer_registry() -> None:
    reg = create_default_registry()
    assert resolve_viewer(reg, "docs/guide.md")["id"] == "markdown-preview"
    assert resolve_viewer(reg, "src/app.py")["id"] == "text-editor"

    with pytest.raises(ValueError):
        register_tab(reg, {"id": "files", "title": "Override Builtin"})

    custom_tab = register_tab(reg, {"id": "plugin:db-panel", "title": "Database", "order": 70})
    assert custom_tab["builtin"] is False

    custom_viewer = register_viewer(reg, {"id": "plugin:notebook", "title": "Notebook", "extensions": ["ipynb"], "priority": 80})
    assert custom_viewer["extensions"] == [".ipynb"]
    assert resolve_viewer(reg, "notebooks/demo.ipynb")["id"] == "plugin:notebook"


def test_handle_tool_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert len(TOOL_SPEC) == 6
    mgr = SidebarManager()

    res = handle_tool("sidebar_open_or_edit_file", {"conversation_id": "conv-m", "action": "open", "path": "docs/notes.md", "line": 3}, manager=mgr)
    assert res["viewer"]["id"] == "markdown-preview"
    assert res["buffer"]["cursor_line"] == 3

    reg = handle_tool("sidebar_registry_op", {"action": "resolve_viewer", "path": "report.jsonl"}, manager=mgr)
    assert reg["viewer"]["id"] == "jsonl-cards"

    rc_list = main(["--list-tools"])
    assert rc_list == 0
    assert len(json.loads(capsys.readouterr().out)) == 6

    rc_ws = main(["--tool", "sidebar_get_workspace", "--args", '{"conversation_id":"conv-cli","search":"greet"}'])
    assert rc_ws == 0
    ws = json.loads(capsys.readouterr().out)
    assert ws["conversation_id"] == "conv-cli"
    assert len(ws["search_results"]) == 1

    rc_err = main(["--tool", "sidebar_open_or_edit_file", "--args", '{"conversation_id":"conv-cli","action":"open","path":"../bad"}'])
    assert rc_err == 2
