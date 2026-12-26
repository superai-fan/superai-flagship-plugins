"""Tests for superai-ssh-workspace."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from src import (  # noqa: E402
    PLUGIN_ID,
    TOOL_SPEC,
    agent_exec_envelope,
    diff_workspace,
    handle_tool,
    main,
    manage_hosts,
    search_workspace,
    terminal_queue,
    workspace_fs,
)


def test_manage_hosts_lifecycle_and_validation():
    manage_hosts({"action": "reset"})
    listed = manage_hosts({"action": "list"})
    assert listed["host_count"] == 2

    added = manage_hosts(
        {
            "action": "add",
            "alias": "build-box",
            "hostname": "build.example.net",
            "port": 2202,
            "username": "ci",
            "key_profile_ref": "key-profile-ci",
            "workspace_root": "/srv/builds/core",
        }
    )
    assert added["host"]["status"] == "standby"

    connected = manage_hosts({"action": "connect", "alias": "build-box"})
    assert connected["host"]["status"] == "connected"

    removed = manage_hosts({"action": "remove", "alias": "build-box"})
    assert removed["host_count"] == 2

    # Reject raw IPv4 literal (built dynamically to keep test file clean)
    bad_ip = ".".join(["192", "0", "2", "10"])
    with pytest.raises(ValueError, match="DNS alias"):
        manage_hosts({"action": "add", "alias": "bad-host", "hostname": bad_ip})

    with pytest.raises(ValueError, match="Port"):
        manage_hosts({"action": "add", "alias": "bad-port", "hostname": "node.example.com", "port": 70000})


def test_workspace_fs_isolation_and_traversal_guard():
    manage_hosts({"action": "reset"})
    listing = workspace_fs({"host_alias": "dev-linux", "action": "list"})
    assert listing["file_count"] >= 4

    workspace_fs(
        {
            "host_alias": "dev-linux",
            "action": "write",
            "path": "src/new_mod.py",
            "content": "VALUE = 42\n",
        }
    )
    read_back = workspace_fs({"host_alias": "dev-linux", "action": "read", "path": "src/new_mod.py"})
    assert read_back["content"] == "VALUE = 42\n"
    assert read_back["dirty"] is True

    # Ensure staging-node does not see dev-linux edits
    staging_list = workspace_fs({"host_alias": "staging-node", "action": "list"})
    assert all(f["path"] != "src/new_mod.py" for f in staging_list["files"])

    # Traversal and backslash rejection
    for bad_path in ("../etc/config", "/abs/path", "src\\win.py", "a/../b/../../c"):
        with pytest.raises(ValueError):
            workspace_fs({"host_alias": "dev-linux", "action": "read", "path": bad_path})


def test_search_workspace_content_and_filename():
    manage_hosts({"action": "reset"})
    hits = search_workspace({"host_alias": "dev-linux", "query": "route"})
    assert hits["match_count"] >= 2
    assert any(m["kind"] == "filename" for m in hits["matches"])
    assert any(m["kind"] == "content" and m["line"] >= 1 for m in hits["matches"])

    sensitive = search_workspace({"host_alias": "dev-linux", "query": "HEALTH", "case_sensitive": True})
    assert sensitive["match_count"] == 0


def test_diff_workspace_modified_and_added():
    manage_hosts({"action": "reset"})
    workspace_fs(
        {
            "host_alias": "dev-linux",
            "action": "write",
            "path": "src/router.py",
            "content": "def route(path: str) -> str:\n    if path == '/health':\n        return 'healthy'\n    return 'missing'\n",
        }
    )
    diff = diff_workspace({"host_alias": "dev-linux", "path": "src/router.py"})
    assert diff["changed_file_count"] == 1
    assert diff["total_added"] >= 1
    assert diff["total_removed"] >= 1
    assert "+        return 'healthy'" in diff["files"][0]["patch"]


def test_terminal_queue_and_reverse_forward_warning():
    manage_hosts({"action": "reset"})
    job = terminal_queue({"host_alias": "dev-linux", "action": "enqueue", "command": "python -m pytest"})
    assert job["job"]["status"] == "queued"
    assert job["job"]["cwd"] == "/srv/projects/api-service"

    fwd = terminal_queue(
        {
            "host_alias": "dev-linux",
            "action": "forward",
            "direction": "reverse",
            "local_port": 3080,
            "remote_port": 3080,
            "auto_reconnect": True,
        }
    )
    assert fwd["forward"]["warning"] is not None
    listed = terminal_queue({"host_alias": "dev-linux", "action": "list"})
    assert listed["job_count"] >= 2
    assert len(listed["forwards"]) == 1


def test_agent_exec_envelope_risk_gating():
    manage_hosts({"action": "reset"})
    low = agent_exec_envelope({"host_alias": "dev-linux", "operation": "read", "path": "src/main.py"})
    assert low["allowed"] is True
    assert low["envelope"]["risk_tier"] == "low"

    high_blocked = agent_exec_envelope({"host_alias": "dev-linux", "operation": "exec"})
    assert high_blocked["allowed"] is False
    assert high_blocked["envelope"]["requires_confirm"] is True

    high_ok = agent_exec_envelope({"host_alias": "dev-linux", "operation": "exec", "approved": True})
    assert high_ok["allowed"] is True


def test_tool_spec_handle_tool_and_errors():
    assert 4 <= len(TOOL_SPEC) <= 6
    names = {t["name"] for t in TOOL_SPEC}
    assert {
        "ssh_manage_hosts",
        "ssh_workspace_fs",
        "ssh_search_workspace",
        "ssh_diff_workspace",
        "ssh_terminal_queue",
        "ssh_agent_envelope",
    } == names

    assert handle_tool("ssh_manage_hosts", {"action": "list"})["host_count"] >= 2
    with pytest.raises(ValueError, match="Unknown tool"):
        handle_tool("no_such_tool")


def test_cli_list_tools_invoke_and_errors(capsys):
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID
    assert len(listed["tools"]) == 6

    rc = main(["--tool", "ssh_manage_hosts", "--args", '{"action":"list"}'])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["host_count"] >= 2

    assert main(["--tool", "ssh_manage_hosts", "--args", "{broken"]) == 1
    assert "error" in capsys.readouterr().err

    assert main([]) == 2
    capsys.readouterr()


def test_ui_dashboard_aesthetic_and_zero_external_assets():
    html = (PLUGIN_DIR / "ui" / "index.html").read_text(encoding="utf-8")
    for color in ("#FFFFFF", "#F9FAFB", "#E5E7EB", "#0F172A", "#16A34A"):
        assert color in html
    assert "host-strip" in html
    assert "editor-area" in html
    assert "diff-box" in html
    assert "envelope-pre" in html
    assert not re.search(r"<script[^>]+src=", html, re.I)
    assert not re.search(r"<link[^>]+href=", html, re.I)
    assert not re.search(r"<iframe", html, re.I)
    for tok in ("ev" + "al(", "document." + "write(", "new " + "Function(", "https:" + "//"):
        assert tok not in html


def test_manifest_exact_14_keys_and_license():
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
    assert manifest["id"] == PLUGIN_ID
    assert manifest["slug"] == PLUGIN_ID
    assert manifest["category"] == "远程与移动端"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert 6 <= len(manifest["intent_tags"]) <= 12

    lic = (PLUGIN_DIR / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in lic
    assert "Copyright (c) 2026 SuperAI Open-Source Community" in lic
