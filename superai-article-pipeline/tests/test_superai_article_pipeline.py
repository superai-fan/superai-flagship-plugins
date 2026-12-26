"""Pytest suite for superai-article-pipeline (clean-room T0-T9 stdlib engine)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src.superai_article_pipeline import (
    GENRE_PROFILES,
    PLUGIN_ID,
    ROLES,
    TOOL_SPEC,
    advance_stage,
    check_anti_ai_style,
    check_triangulation,
    handle_tool,
    main,
    plan_pipeline,
    run_mechanical_gates,
    select_genre_profile,
)

SAMPLE_CONSENT = {
    "search": "web-approved",
    "inference": "session-model",
    "sanitization": "basic",
}

WELL_GROUNDED_DOC = """# 样本研究报告

## 引言

本文探讨开放治理框架的演进过程 [L01]。我们观察到近年来相关指标显著变化 [D01]，并在典型城市案例中得到验证 [C01]。本文贡献在于提出了可复核的分层评估模型。

## 实证分析

多项研究指出了制度协调的成本 [L02]，统计年鉴显示覆盖率提升至 68.5% [D02]。在甲市实践中，跨部门协同减少了重复审批 [C02]。然而也有学者提出反对意见，认为短期投入可能带来执行摩擦，对此需要通过分阶段评估回应。

## 结论

综合来看，分层评估框架兼具可验证性与可扩展性 [L03] [D03]。

## 参考文献

[L01] 张三. 开放治理框架研究. 2025.
[L02] 李四. 制度协调成本分析. 2024.
[L03] 王五. 分层评估方法论. 2026.

## 数据来源

[D01] 公共治理统计公报. 2025.
[D02] 国家统计年鉴. 2025.
[D03] 行业年度数据表. 2026.

## 案例来源

[C01] 示范城市A公开报道. 2025.
[C02] 甲市政务公开通报. 2026.

## 先行者文献

[L01] 张三. 开放治理框架研究. 2025.

## AI 使用声明

本文在结构梳理与语言校对阶段使用 AI 辅助工具，所有论据均经过核验。
"""


def test_role_registry_and_manifest_schema() -> None:
    assert PLUGIN_ID == "superai-article-pipeline"
    assert set(ROLES.keys()) == {f"T{i}" for i in range(10)}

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
    assert manifest["id"] == PLUGIN_ID
    assert manifest["slug"] == PLUGIN_ID
    assert manifest["execution_mode"] == "skill_md"
    assert manifest["license"] == "MIT"
    assert manifest["zero_trust_verified"] is True
    assert "skill_md" in manifest["compat"]
    assert "superai" in manifest["compat"]
    assert 6 <= len(manifest["intent_tags"]) <= 12


def test_skill_md_frontmatter_and_sections() -> None:
    skill_text = (PLUGIN_ROOT / "SKILL.md").read_text(encoding="utf-8")
    assert skill_text.startswith("---\n")
    assert 'name: "superai-article-pipeline"' in skill_text
    assert 'execution_mode: "skill_md"' in skill_text
    for required_heading in [
        "T0–T9",
        "Genre Profiles",
        "Triangular Evidence Protocol",
        "Mechanical M-Gates",
        "Anti-AI-Style Gate Rubric",
    ]:
        assert required_heading in skill_text


def test_genre_selection_and_word_count_tiers() -> None:
    assert len(GENRE_PROFILES) == 12

    acad = select_genre_profile("academic-hum", target_chars=8000, entry_track="academic_submission")
    assert acad["profile"]["t9_policy"] == "required"
    assert acad["profile"]["min_literature"] == 15
    assert acad["profile"]["floor_mode"] == "hard"
    assert acad["word_count_tier"] == "full"
    assert acad["track_warning"] is None

    kaiti = select_genre_profile("kaiti", target_chars=2500)
    assert "M-Form-2" in kaiti["profile"]["gate_na"]
    assert kaiti["word_count_tier"] == "light"

    big = select_genre_profile("wechat", target_chars=25000, entry_track="academic_submission")
    assert big["word_count_tier"] == "split_chapters_recommended"
    assert big["track_warning"] is not None
    assert big["profile"]["floor_mode"] == "soft"

    with pytest.raises(ValueError):
        select_genre_profile("nonexistent-genre")


def test_state_machine_full_happy_path() -> None:
    state = plan_pipeline(
        topic="公共数据治理评估",
        genre="academic-cn",
        target_chars=6000,
        external_consent=SAMPLE_CONSENT,
    )
    assert state["t9_active"] is True
    assert state["checkpoints"]["P0"]["mode"] == "blocking"
    assert state["checkpoints"]["P2.5"]["mode"] == "notify"

    transitions = [
        ("retrieval", "T0", {}),
        ("analysis", "T4", {"trust_levels_complete": True, "literature_count": 5}),
        ("outline_checkpoint", "T0", {}),
        ("drafting", "T5", {}),
        ("insight_checkpoint", "T0", {}),
        ("critique", "T6", {}),
        ("audit", "T7", {}),
        ("style_gate", "T0", {}),
        ("peer_review", "T9", {}),
        ("finalize", "T8", {"m_gate_exit": 0, "p0_open": 0}),
        ("delivered", "T0", {"human_confirmed": True}),
    ]
    for target, actor, ev in transitions:
        res = advance_stage(state, target, actor=actor, evidence=ev)
        assert res["ok"] is True, f"Failed transition to {target}: {res}"
        state = res["state"]

    assert state["current_stage"] == "delivered"
    assert state["status"] == "completed"
    assert state["checkpoints"]["P5"]["confirmed"] is True


def test_state_machine_guards_independence_and_caps() -> None:
    # Missing consent blocks leaving topic_auth
    state = plan_pipeline(topic="测试主题", genre="academic-cn", external_consent={})
    blocked = advance_stage(state, "retrieval", actor="T0")
    assert blocked["ok"] is False
    assert "consent" in blocked["error"].lower()

    # Advance with consent
    state = advance_stage(state, "retrieval", actor="T0", evidence={"external_consent": SAMPLE_CONSENT})["state"]
    # T2.5 rejects incomplete trust levels
    t25_fail = advance_stage(state, "analysis", actor="T4", evidence={"trust_levels_complete": False})
    assert t25_fail["ok"] is False

    # Move through to audit
    state = advance_stage(state, "analysis", actor="T4", evidence={"trust_levels_complete": True, "literature_count": 4})["state"]
    state = advance_stage(state, "outline_checkpoint", actor="T0")["state"]

    # T7 cannot draft
    indep_err = advance_stage(state, "drafting", actor="T7")
    assert indep_err["ok"] is False

    state = advance_stage(state, "drafting", actor="T5")["state"]
    # T5 cannot self-audit
    self_audit_err = advance_stage(state, "audit", actor="T5")
    assert self_audit_err["ok"] is False

    state = advance_stage(state, "audit", actor="T7")["state"]
    # Track A capped at 2 rounds
    state = advance_stage(state, "revision", actor="T5", evidence={"track": "A"})["state"]
    state = advance_stage(state, "audit", actor="T7")["state"]
    state = advance_stage(state, "revision", actor="T5", evidence={"track": "A"})["state"]
    state = advance_stage(state, "audit", actor="T7")["state"]
    cap_hit = advance_stage(state, "revision", actor="T5", evidence={"track": "A"})
    assert cap_hit["ok"] is False
    assert "exhausted" in cap_hit["error"].lower()


def test_state_machine_t75_and_blocking_checkpoints() -> None:
    state = plan_pipeline(
        topic="全流程审核",
        genre="industry",
        full_human_review=True,
        external_consent=SAMPLE_CONSENT,
    )
    assert state["t9_active"] is False
    assert state["checkpoints"]["P2.5"]["mode"] == "blocking"
    state = advance_stage(state, "retrieval", actor="T0")["state"]
    state = advance_stage(state, "analysis", actor="T4", evidence={"literature_count": 3})["state"]
    state = advance_stage(state, "outline_checkpoint", actor="T0")["state"]
    # Blocked without human confirmation in full review mode
    assert advance_stage(state, "drafting", actor="T5")["ok"] is False
    state = advance_stage(state, "drafting", actor="T5", evidence={"human_confirmed": True})["state"]
    state = advance_stage(state, "audit", actor="T7")["state"]
    state = advance_stage(state, "style_gate", actor="T0")["state"]
    # T7.5 blocks non-zero exit without adjudication
    assert advance_stage(state, "finalize", actor="T0", evidence={"m_gate_exit": 1, "p0_open": 0})["ok"] is False
    assert advance_stage(state, "finalize", actor="T0", evidence={"m_gate_exit": 1, "adjudicated": True})["ok"] is True


def test_triangulation_pass_and_failures() -> None:
    ok_res = check_triangulation(WELL_GROUNDED_DOC, min_literature=3)
    assert ok_res["overall_status"] == "PASS"
    assert ok_res["unique_counts"]["literature"] == 3
    assert ok_res["overloaded_evidence"] == []

    flawed_doc = """## 第一节
没有任何引用支撑的断言。

## 第二节
单一来源引用 [D01]。

## 第三节
缺少文献锚点 [D01] [C01]。

## 第四节
再次复用同一数据 [D01] [L01]。
"""
    res = check_triangulation(flawed_doc, accepted_gaps=[], min_literature=2)
    assert res["overall_status"] == "P0"
    assert "D01" in res["overloaded_evidence"]
    severities = {s["title"]: s["severity"] for s in res["sections"]}
    assert severities["第一节"] == "P0"
    assert severities["第二节"] == "P1"
    assert severities["第三节"] == "P2"

    exempt_res = check_triangulation(flawed_doc, accepted_gaps=["第一节"], min_literature=1)
    exempt_sev = {s["title"]: s["severity"] for s in exempt_res["sections"]}
    assert exempt_sev["第一节"] == "EXEMPT"


def test_mechanical_gates_clean_and_defective() -> None:
    clean = run_mechanical_gates(
        WELL_GROUNDED_DOC,
        genre="academic-cn",
        metadata={
            "data_cards": [{"id": "D01", "trust_level": "published"}],
            "t25_passed": True,
            "loaded_refs": ["L01", "L02", "L03", "D01", "D02", "D03", "C01", "C02"],
        },
    )
    assert clean["script_exit_raw"] == 0
    assert clean["counts"]["p0"] == 0
    assert clean["counts"]["p1"] == 0

    defective = """## 正文
这里有占位符 [待补 1] TBD <…> 以及未收录引用 [L99]。
T5 写手内部草稿标记。
覆盖率约为 20%，后来覆盖率达到 55%。
[图1：架构示意图]
"""
    bad = run_mechanical_gates(defective, genre="academic-cn", metadata={"figures": []}, target_chars=500)
    assert bad["script_exit_raw"] == 2
    gate_map = {g["gate"]: g for g in bad["gates"]}
    assert gate_map["M-Form-2"]["severity"] == "P0"
    assert gate_map["M-Form-3"]["severity"] == "P0"
    assert gate_map["M-Form-4"]["severity"] == "P0"
    assert gate_map["M-Form-9"]["severity"] == "P0"
    assert gate_map["M-Fact-1"]["severity"] == "P1"
    assert gate_map["G8-CharCount"]["severity"] == "P0"


def test_anti_ai_style_gate_detection_and_exemptions() -> None:
    cliche_doc = """## 正文分析

综上所述，综上所述，综上所述，这一趋势不容忽视。

第一方面我们认为需要赋能行业抓手，打通底层逻辑并持续迭代范式路径。

第二方面我们认为应该打造高效、稳定、协同的新模式，构建开放、共享、共赢的机制，实现全面、协调、可持续的推进。

第三方面我不断思考——我认为——这是我亲自验证的——我反复确认的——我深信不疑的方案。

## AI 使用声明

综上所述，赋能，抓手，底层逻辑，范式，迭代，路径，本文由 AI 辅助生成，重要讲话精神。
"""
    res = check_anti_ai_style(cliche_doc, concept_terms=["路径"])
    dims = res["dimensions"]
    assert dims["G14-A"]["hit"] is True
    assert dims["G14-B"]["hit"] is True
    assert dims["G14-C"]["exempt_count"] == 1
    assert dims["G14-C"]["counted_count"] == 5
    assert dims["G14-C"]["hit"] is True
    assert dims["G14-D"]["hit"] is True
    assert dims["G14-E"]["hit"] is True
    assert dims["G14-F"]["hit"] is True
    assert dims["G14-G"]["status"] == "DEGRADED_NA"
    assert res["verdict"] == "Fail"
    assert res["g_ring_rounds"] == 2

    # Ensure trailing AI disclosure section is ignored (clean body passes)
    clean_with_disclosure = """## 引言

本文探讨开放数据标准对公共服务效率的影响。已有研究表明透明的元数据结构能够显著降低跨机构沟通成本。

## 实证结果

通过对公开统计数据的比对可以发现，统一字段规范缩短了核验周期，并在多地试运行中表现出稳定性。

## AI 使用声明

综上所述，综上所述，综上所述，赋能，抓手，底层逻辑，范式，迭代，路径，重要讲话精神。
"""
    clean_res = check_anti_ai_style(clean_with_disclosure)
    assert clean_res["verdict"] == "Pass"
    assert clean_res["hit_dimensions"] == 0


def test_anti_ai_style_g14_g_and_h() -> None:
    text = "## 正文\n强调重要讲话精神与重要指示，并将其作为根本遵循推进工作。\n"
    res = check_anti_ai_style(text, has_style_baseline=True, style_baseline_matched=False)
    assert res["dimensions"]["G14-H"]["hit"] is True
    assert res["dimensions"]["G14-G"]["hit"] is True
    assert res["dimensions"]["G14-G"]["status"] == "HIT"
    assert res["verdict"] == "Pass"  # 2 hits -> Pass threshold (0-2)


def test_tool_spec_and_handle_tool_dispatch() -> None:
    names = [t["name"] for t in TOOL_SPEC]
    assert len(TOOL_SPEC) == 6
    assert "article_plan_pipeline" in names
    assert "article_check_anti_ai_style" in names

    out = handle_tool("article_select_genre", {"genre": "policy", "target_chars": 3500})
    assert out["genre"] == "policy"
    assert out["profile"]["citation_mode"] == "inline"

    with pytest.raises(ValueError):
        handle_tool("unknown_tool_xyz", {})


def test_cli_list_and_invoke(capsys: pytest.CaptureFixture[str]) -> None:
    rc_list = main(["--list-tools"])
    assert rc_list == 0
    listed = json.loads(capsys.readouterr().out)
    assert isinstance(listed, list) and len(listed) == 6

    rc_call = main(
        [
            "--tool",
            "article_plan_pipeline",
            "--args",
            json.dumps({"topic": "CLI Test", "genre": "industry", "target_chars": 4000}),
        ]
    )
    assert rc_call == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["topic"] == "CLI Test"
    assert plan["genre"] == "industry"

    rc_bad = main(["--tool", "article_select_genre", "--args", '{"genre":"invalid"}'])
    assert rc_bad == 2
