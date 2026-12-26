"""Pytest suite for superai-media-ffmpeg (pure stdlib dry-run media planner)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_media_ffmpeg import (
    ENCODE_PRESETS,
    PLUGIN_ID,
    TOOL_SPEC,
    compile_atempo_chain,
    compile_filtergraph,
    escape_filter_path,
    format_timecode,
    handle_tool,
    main,
    parse_timecode,
    plan_contact_sheet,
    plan_media_job,
    plan_pipeline,
    sanitize_filename,
    sanitize_media_path,
    validate_argv,
    validate_frame_pattern,
)


def test_manifest_and_constants() -> None:
    assert PLUGIN_ID == "superai-media-ffmpeg"
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    expected = {
        "id", "slug", "name_en", "name_zh", "version", "category", "execution_mode",
        "compat", "license", "intent_tags", "summary_en", "summary_zh", "homepage",
        "zero_trust_verified",
    }
    assert set(manifest.keys()) == expected
    assert manifest["id"] == PLUGIN_ID
    assert manifest["slug"] == PLUGIN_ID
    assert manifest["category"] == "工具与能力"
    assert manifest["execution_mode"] == "local_bridge"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert "bilibili-1080p" in ENCODE_PRESETS
    assert len(TOOL_SPEC) == 6


def test_timecode_parsing_and_formatting() -> None:
    assert parse_timecode(0) == 0.0
    assert parse_timecode("12.5") == 12.5
    assert parse_timecode("02:30.250") == pytest.approx(150.25)
    assert parse_timecode("01:02:03.5") == pytest.approx(3723.5)
    assert format_timecode(3723.5) == "01:02:03.500"

    for bad in ("-5", "01:60", "00:00:61", "abc", "", "1:2:3:4", True):
        with pytest.raises(ValueError):
            parse_timecode(bad)  # type: ignore[arg-type]


def test_path_sanitization_and_injection_guards() -> None:
    assert sanitize_media_path("clips/demo clip.mp4") == "clips/demo clip.mp4"
    assert sanitize_filename('bad:name/with*chars?.mp4') == "bad_name_with_chars_.mp4"
    assert "\\:" in escape_filter_path("C:/subs/movie's.srt") or "\\'" in escape_filter_path("subs/movie's.srt")

    for bad_path in (
        "../secret.mp4",
        "-i.mp4",
        "clip.mp4;whoami",
        "clip$(id).mp4",
        "https://example.com/a.mp4",
        "clip\nnewline.mp4",
        "frames/%03d.png",
    ):
        with pytest.raises(ValueError):
            sanitize_media_path(bad_path)

    pat = validate_frame_pattern("out/shot-%03d.png")
    assert pat["pad_width"] == 3
    assert pat["sample_outputs"] == ["out/shot-001.png", "out/shot-002.png", "out/shot-003.png"]

    with pytest.raises(ValueError):
        validate_frame_pattern("dir-%03d/frame-%03d.png")
    with pytest.raises(ValueError):
        validate_frame_pattern("out/frame-%s.png")


def test_filtergraph_compiler_and_atempo_chain() -> None:
    assert compile_atempo_chain(0.25) == "atempo=0.5,atempo=0.5"
    assert compile_atempo_chain(250.0) == "atempo=100,atempo=2.5"
    assert compile_atempo_chain(1.5) == "atempo=1.5"

    compiled = compile_filtergraph(
        [
            {"type": "scale", "width": 1280, "height": 720, "keep_aspect": True},
            {"type": "pad", "width": 1280, "height": 720},
            {"type": "rotate", "degrees": 90},
            {"type": "speed", "factor": 0.25},
            {"type": "volume", "gain": 1.2},
            {"type": "subtitles", "path": "subs/ch1.srt"},
        ]
    )
    assert "scale=1280:720:force_original_aspect_ratio=decrease" in compiled["video_filter"]
    assert "transpose=1" in compiled["video_filter"]
    assert "subtitles='subs/ch1.srt'" in compiled["video_filter"]
    assert compiled["audio_filter"] == "atempo=0.5,atempo=0.5,volume=1.2"


def test_trim_concat_and_source_overwrite_protection() -> None:
    trim = plan_media_job("trim", {"input": "a.mp4", "output": "a_cut.mp4", "start": "00:05", "end": "00:15"})
    assert trim["dry_run"] is True
    assert trim["audit"]["safe"] is True
    assert "-c" in trim["argv"] and "copy" in trim["argv"]

    # Refuse overwriting source
    with pytest.raises(ValueError):
        plan_media_job("trim", {"input": "a.mp4", "output": "A.MP4", "start": 0, "duration": 5})

    # Concat demuxer mode
    cc_copy = plan_media_job("concat", {"inputs": ["c1.mp4", "c2.mp4"], "output": "merged.mp4"})
    assert "file 'c1.mp4'" in cc_copy["concat_list_content"]
    assert cc_copy["audit"]["safe"] is True

    # Normalized reencode concat with silent second clip
    cc_norm = plan_media_job(
        "concat",
        {
            "inputs": ["c1.mp4", "c2.mp4"],
            "output": "merged_norm.mp4",
            "reencode": True,
            "normalize": {"width": 1280, "height": 720, "fps": 30},
            "audio_inputs": [{"present": True}, {"present": False, "duration": 3.5}],
        },
    )
    fc_idx = cc_norm["argv"].index("-filter_complex") + 1
    assert "anullsrc=r=48000:cl=stereo,atrim=duration=3.500" in cc_norm["argv"][fc_idx]
    assert "concat=n=2:v=1:a=1[vout][aout]" in cc_norm["argv"][fc_idx]
    assert cc_norm["audit"]["safe"] is True


def test_transcode_subtitle_extract_gif_and_adjust() -> None:
    tx = plan_media_job("transcode", {"input": "in.mp4", "output": "out.mp4", "preset": "vertical-1080p", "fps": 30})
    assert "scale=1080:1920" in tx["argv"][tx["argv"].index("-vf") + 1]
    assert tx["audit"]["safe"] is True

    aud_only = plan_media_job("transcode", {"input": "in.mp4", "output": "out.m4a", "preset": "podcast-audio"})
    assert "-vn" in aud_only["argv"]

    sub = plan_media_job("subtitle_burn", {"input": "in.mp4", "subtitle": "subs/a.srt", "output": "sub.mp4"})
    assert "subtitles='subs/a.srt'" in sub["argv"][sub["argv"].index("-vf") + 1]

    seq = plan_media_job("extract", {"input": "in.mp4", "what": "frames", "output": "frames/f-%04d.png", "fps": 2, "max_frames": 20})
    assert seq["pattern_info"]["pad_width"] == 4
    assert seq["audit"]["safe"] is True

    gif = plan_media_job("gif", {"input": "in.mp4", "output": "anim.gif", "start": 1, "duration": 3, "fps": 10, "width": 320})
    assert len(gif["passes"]) == 2
    assert gif["passes"][0]["step"] == "palettegen"
    assert gif["passes"][1]["step"] == "paletteuse"
    assert gif["passes"][0]["audit"]["safe"] and gif["passes"][1]["audit"]["safe"]

    adj_vol = plan_media_job("adjust", {"input": "in.mp4", "output": "loud.mp4", "volume": 1.5})
    assert "-c:v" in adj_vol["argv"] and "copy" in adj_vol["argv"]

    adj_rot = plan_media_job("adjust", {"input": "in.mp4", "output": "rot.mp4", "rotate": 180, "mute": True})
    assert "hflip,vflip" in adj_rot["argv"][adj_rot["argv"].index("-vf") + 1]
    assert "-an" in adj_rot["argv"]


def test_contact_sheet_geometry_and_microsecond_floor() -> None:
    sheet = plan_contact_sheet(
        {"input": "video/demo.mp4", "duration": 10.0, "count": 6, "columns": 3, "width": 320, "fps": 24}
    )
    assert sheet["rows"] == 2
    assert sheet["columns"] == 3
    assert sheet["cell_height"] == 180
    assert sheet["canvas_width"] == 3 * 320 + 2 * 8 + 16
    assert sheet["canvas_height"] == 2 * 180 + 1 * 8 + 16
    assert len(sheet["frames"]) == 6
    assert sheet["frames"][0]["seconds"] == 0.0
    assert sheet["frames"][-1]["seconds"] < 10.0
    assert sheet["audit"]["safe"] is True


def test_pipeline_lineage_and_argv_audit() -> None:
    pipe = plan_pipeline(
        [
            {"operation": "trim", "spec": {"input": "src/raw.mp4", "output": "tmp/cut.mp4", "start": 0, "duration": 30}},
            {"operation": "transcode", "spec": {"input": "tmp/cut.mp4", "output": "out/final.mp4", "preset": "web-720p"}},
        ]
    )
    assert pipe["all_safe"] is True
    assert pipe["initial_sources"] == ["src/raw.mp4"]
    assert "out/final.mp4" in pipe["produced_artifacts"]

    # Step 2 must not overwrite step 1's initial source
    with pytest.raises(ValueError):
        plan_pipeline(
            [
                {"operation": "trim", "spec": {"input": "src/raw.mp4", "output": "tmp/cut.mp4", "start": 0, "duration": 30}},
                {"operation": "transcode", "spec": {"input": "tmp/cut.mp4", "output": "src/raw.mp4", "preset": "web-720p"}},
            ]
        )

    bad_audit = validate_argv(["bash", "-i", "http://evil.invalid/x.mp4", "a;b"])
    assert bad_audit["safe"] is False
    codes = {i["code"] for i in bad_audit["issues"]}
    assert {"DISALLOWED_BIN", "UNSAFE_PROTOCOL", "SHELL_META"} <= codes


def test_handle_tool_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    res = handle_tool("media_list_presets", {})
    assert "web-720p" in res["presets"]
    assert "contact_sheet" in res["operations"]

    rc_list = main(["--list-tools"])
    assert rc_list == 0
    assert len(json.loads(capsys.readouterr().out)) == 6

    rc_tc = main(["--tool", "media_parse_timecode", "--args", '{"value":"00:01:30.250"}'])
    assert rc_tc == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["seconds"] == pytest.approx(90.25)

    rc_err = main(["--tool", "media_plan_operation", "--args", '{"operation":"nope","spec":{}}'])
    assert rc_err == 2
