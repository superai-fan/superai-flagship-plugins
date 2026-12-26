"""Comprehensive pytest suite for superai-wsl-workspace."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src import superai_wsl_workspace as mod  # noqa: E402


def test_manifest_strict_v2_schema() -> None:
    data = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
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
    assert set(data.keys()) == expected
    assert data["id"] == "superai-wsl-workspace"
    assert data["slug"] == "superai-wsl-workspace"
    assert data["category"] == "WSL 与 Windows 互操作"
    assert data["execution_mode"] == "local_bridge"
    assert data["license"] == "MIT"
    assert data["zero_trust_verified"] is True
    assert "superai" in data["compat"]
    assert 6 <= len(data["intent_tags"]) <= 12


def test_translate_path_posix_mount_drive_and_unc() -> None:
    drive_in = mod.translate_path("D:/projects/demo/main.py", target_style="posix")
    assert drive_in["ok"] is True
    assert drive_in["translated"] == "/mnt/d/projects/demo/main.py"

    mount_in = mod.translate_path("/mnt/d/projects/demo", target_style="drive")
    assert mount_in["ok"] is True
    assert mount_in["translated"] == "D:/projects/demo"

    unc_in = mod.translate_path("//wsl.localhost/Debian/srv/repo", target_style="posix")
    assert unc_in["ok"] is True
    assert unc_in["distro"] == "Debian"
    assert unc_in["translated"] == "/srv/repo"

    ext4_to_drive = mod.translate_path("/srv/repo", target_style="drive")
    assert ext4_to_drive["ok"] is False
    assert ext4_to_drive["code"] == "EAGENTPATH"


def test_path_traversal_and_root_boundary_guard() -> None:
    trav = mod.translate_path("/srv/workspace/../../outside")
    assert trav["ok"] is False and trav["code"] == "ETRAVERSAL"

    escaped = mod.translate_path("/srv/other/file.txt", workspace_root="/srv/workspace")
    assert escaped["ok"] is False and escaped["code"] == "ETRAVERSAL"

    nul = mod.translate_path("/srv/workspace/bad\x00name")
    assert nul["ok"] is False and nul["code"] == "ETRAVERSAL"


def test_rpc_framing_jsonl_and_len32_roundtrip() -> None:
    enc_j = mod.frame_rpc("encode", framing="jsonl", payload={"op": "stat", "path": "/srv/workspace"}, request_id=7)
    assert enc_j["ok"] is True
    assert enc_j["frame"].endswith("\n")
    dec_j = mod.frame_rpc("decode", framing="jsonl", raw_frame=enc_j["frame"])
    assert dec_j["ok"] is True and dec_j["payload"]["id"] == 7

    enc_l = mod.frame_rpc("encode", framing="len32", payload={"op": "ping"}, request_id=9)
    assert enc_l["ok"] is True
    dec_l = mod.frame_rpc("decode", framing="len32", raw_frame=enc_l["frame_hex"])
    assert dec_l["ok"] is True and dec_l["payload"]["id"] == 9

    oversized = mod.frame_rpc("encode", framing="jsonl", payload={"blob": "x" * 200}, max_frame_bytes=64)
    assert oversized["ok"] is False and oversized["code"] == "ETOOBIG"


def test_channel_fsm_protects_in_flight_requests() -> None:
    degraded = mod.manage_channel("boot", distro="Ubuntu", runtime_found=False)
    assert degraded["channel"]["state"] == "degraded"
    assert "runtimePath" in degraded["diagnosis"]

    booted = mod.manage_channel("boot", distro="Ubuntu", runtime_found=True)["channel"]
    assert booted["state"] == "ready"

    started = mod.manage_channel("request_start", channel_state=booted)["channel"]
    assert started["in_flight"] == 1

    # Even after TTL elapses, active in-flight call must NOT close the channel
    tick_busy = mod.manage_channel("idle_tick", channel_state=started, elapsed_sec=1200)
    assert tick_busy["closed"] is False
    assert tick_busy["reason"] == "in_flight_protected"

    ended = mod.manage_channel("request_end", channel_state=tick_busy["channel"], latency_ms=0.3)["channel"]
    assert ended["in_flight"] == 0 and ended["requests_served"] == 1

    tick_idle = mod.manage_channel("idle_tick", channel_state=ended, elapsed_sec=600)
    assert tick_idle["closed"] is True
    assert tick_idle["channel"]["state"] == "idle_closed"


def test_batch_ops_coalescing_search_and_stale_write_guard() -> None:
    res = mod.execute_batch_ops(
        operations=[
            {"op": "ping"},
            {"op": "stat", "path": "/srv/workspace/README.md"},
            {"op": "stat", "path": "/srv/workspace/README.md"},
            {"op": "search", "path": "/srv/workspace", "pattern": "greet"},
            {"op": "write", "path": "/srv/workspace/README.md", "content": "new", "expected_version": "bad:ver:0:0"},
            {"op": "read", "path": "/srv/workspace/../escape.txt"},
        ]
    )
    assert res["ok"] is True
    assert res["coalesced_hits"] == 1
    assert res["results"][2]["coalesced"] is True
    assert res["results"][3]["match_count"] >= 1
    assert res["results"][4]["code"] == "FS_STALE_VERSION"
    assert res["results"][5]["code"] == "ETRAVERSAL"


def test_version_token_and_benchmark_compare() -> None:
    tok = mod.check_version_token(101, 42, 1000, 900)
    assert tok["token"] == "101:42:1000:900"
    mismatch = mod.check_version_token(101, 43, 1000, 900, expected_token=tok["token"])
    assert mismatch["matched"] is False and mismatch["code"] == "FS_STALE_VERSION"

    bench = mod.benchmark_substrates(stat_count=200, readdir_count=40, search_ops=5, exec_ops=20)
    assert bench["ok"] is True
    assert bench["totals_ms"]["persistent_agent"] < bench["totals_ms"]["9p_share"]
    assert bench["totals_ms"]["persistent_agent"] < bench["totals_ms"]["spawn_per_call"]
    assert bench["speedup_vs_9p"] > 5.0


def test_tool_spec_handle_tool_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert mod.PLUGIN_ID == "superai-wsl-workspace"
    assert len(mod.TOOL_SPEC) == 6
    assert mod.handle_tool("unknown")["ok"] is False

    assert mod.main(["--list-tools"]) == 0
    assert json.loads(capsys.readouterr().out)["plugin"] == "superai-wsl-workspace"

    assert mod.main(["--tool", "wsl_translate_path", "--args", '{"path":"D:/work/app","target_style":"posix"}']) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["translated"] == "/mnt/d/work/app"

    assert mod.main(["--tool", "wsl_benchmark_compare", "--args", "[]"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False
