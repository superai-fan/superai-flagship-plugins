"""Pure Python 3.12 stdlib engine for the SuperAI T0-T9 long-form article pipeline.

Implements:
- T0-T9 independent role registry and pipeline state machine with human checkpoints
- 12 genre profiles with T9 decision rules, floor severity, and N/A gate mappings
- Substantive H2-section triangular evidence verification ([L]/[D]/[C]/[S]/[P])
- Mechanical M-gate verification suite with F1-F9 failure-mode mapping
- 8-dimension Chinese anti-AI-style gate (G14-A through G14-H) with concept-term exemptions
- MCP-compatible TOOL_SPEC / handle_tool dispatcher and CLI entrypoint
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from typing import Any

PLUGIN_ID = "superai-article-pipeline"
PLUGIN_VERSION = "1.0.0"

ROLES: dict[str, dict[str, Any]] = {
    "T0": {
        "name_en": "Coordinator",
        "name_zh": "主控调度",
        "tier": "routing",
        "independent_from": [],
        "artifacts": ["status.md", "01-brief.md", "checkpoints/"],
        "description": "Owns topic confirmation, consent records, stage gates, and state transitions.",
    },
    "T1": {
        "name_en": "Literature Scout",
        "name_zh": "文献检索员",
        "tier": "retrieval",
        "independent_from": ["T4", "T5", "T7"],
        "artifacts": ["literature/cards.md", "literature/pioneers.md"],
        "description": "Collects published academic/industry literature with A/B/C confidence grades.",
    },
    "T2": {
        "name_en": "Data Scout",
        "name_zh": "数据检索员",
        "tier": "retrieval",
        "independent_from": ["T4", "T5", "T7"],
        "artifacts": ["data/cards.md"],
        "description": "Collects quantitative figures with source year, freshness, and trust level.",
    },
    "T3": {
        "name_en": "Case Scout",
        "name_zh": "案例检索员",
        "tier": "retrieval",
        "independent_from": ["T4", "T5", "T7"],
        "artifacts": ["cases/cards.md"],
        "description": "Documents structured event cases (multi-source) or explicit empty-case marker.",
    },
    "T4": {
        "name_en": "Analyst",
        "name_zh": "分析员",
        "tier": "strong",
        "independent_from": ["T1", "T2", "T3", "T7"],
        "artifacts": ["analysis/outline.md"],
        "description": "Builds claim-to-evidence graph, counter-argument plan, and originality delta.",
    },
    "T5": {
        "name_en": "Writer",
        "name_zh": "写手",
        "tier": "strong",
        "independent_from": ["T7", "T9"],
        "artifacts": ["drafts/draft-vN.md", "drafts/revision-notes-vN.md"],
        "description": "Drafts and revises prose strictly grounded in loaded evidence cards.",
    },
    "T6": {
        "name_en": "Critical Companion",
        "name_zh": "批判伙伴",
        "tier": "audit",
        "independent_from": ["T4", "T5"],
        "artifacts": ["audits/critique-vN.md"],
        "description": "Stress-tests arguments across dimensions C1-C7 before formal audit.",
    },
    "T7": {
        "name_en": "Auditor",
        "name_zh": "审计员",
        "tier": "audit",
        "independent_from": ["T1", "T2", "T3", "T4", "T5"],
        "artifacts": ["audits/audit-report-vN.md", "audits/revision-tasks-vN.md"],
        "description": "Report-only independent auditor evaluating G0-G14 and F1-F9; never edits prose.",
    },
    "T8": {
        "name_en": "Finalizer",
        "name_zh": "终检员",
        "tier": "coordinator",
        "independent_from": ["T5", "T7"],
        "artifacts": ["final/final-article.md", "final/delivery-notes.md", "final/m-gate-report.json"],
        "description": "Executed by T0 coordinator without spawning; packages final deliverables and adjudications.",
    },
    "T9": {
        "name_en": "Peer Reviewer",
        "name_zh": "同行评审",
        "tier": "audit",
        "independent_from": ["T4", "T5", "T7"],
        "artifacts": ["audits/peer-review-vN.md"],
        "description": "Simulates 1-perspective or 3-perspective pre-submission peer review and journal fit.",
    },
}

STAGES: list[dict[str, Any]] = [
    {"id": "topic_auth", "phase": "S1", "label": "Topic & Consent", "roles": ["T0"], "checkpoint": "P0"},
    {"id": "retrieval", "phase": "S2", "label": "Parallel Retrieval", "roles": ["T1", "T2", "T3"], "gate": None},
    {"id": "gap_fill", "phase": "S2", "label": "Gap Fill (Optional)", "roles": ["T1", "T2"], "gate": "T2.5"},
    {"id": "analysis", "phase": "S3", "label": "Analysis Outline", "roles": ["T4"], "gate": None},
    {"id": "outline_checkpoint", "phase": "S3", "label": "Outline Review", "roles": ["T0"], "checkpoint": "P2.5"},
    {"id": "drafting", "phase": "S4", "label": "Drafting v1", "roles": ["T5"], "gate": None},
    {"id": "insight_checkpoint", "phase": "S4", "label": "First-Hand Insight", "roles": ["T0"], "checkpoint": "P3.5"},
    {"id": "critique", "phase": "S4", "label": "Critical Review (C1-C7)", "roles": ["T6"], "gate": None},
    {"id": "audit", "phase": "S5", "label": "Independent Audit (G0-G14)", "roles": ["T7"], "gate": None},
    {"id": "revision", "phase": "S5", "label": "Revision Loop", "roles": ["T5"], "gate": None},
    {"id": "figures", "phase": "S5", "label": "SVG Figure Preparation", "roles": ["T0"], "gate": None},
    {"id": "style_gate", "phase": "S5", "label": "G14 Anti-AI-Style Gate", "roles": ["T0"], "gate": "G14"},
    {"id": "peer_review", "phase": "S5", "label": "Peer Review (T9)", "roles": ["T9"], "gate": "T7.5"},
    {"id": "finalize", "phase": "S6", "label": "Final Packaging (T8)", "roles": ["T8"], "checkpoint": "P5"},
    {"id": "delivered", "phase": "S6", "label": "Delivered", "roles": ["T0"], "gate": None},
]

STAGE_INDEX: dict[str, int] = {item["id"]: idx for idx, item in enumerate(STAGES)}

# Valid forward edges plus explicit loops (revision <-> audit, style_gate -> revision)
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "topic_auth": {"retrieval"},
    "retrieval": {"gap_fill", "analysis"},
    "gap_fill": {"analysis"},
    "analysis": {"outline_checkpoint"},
    "outline_checkpoint": {"drafting", "analysis"},
    "drafting": {"insight_checkpoint", "critique", "audit"},
    "insight_checkpoint": {"critique", "drafting", "audit"},
    "critique": {"audit", "revision"},
    "audit": {"revision", "figures", "style_gate"},
    "revision": {"audit", "style_gate", "figures"},
    "figures": {"style_gate"},
    "style_gate": {"revision", "peer_review", "finalize"},
    "peer_review": {"revision", "finalize"},
    "finalize": {"delivered"},
    "delivered": set(),
}

GENRE_PROFILES: dict[str, dict[str, Any]] = {
    "kaiti": {
        "scene": "Thesis/journal proposal report",
        "citation_mode": "numbered",
        "citation_standard": "GB/T 7714",
        "structure": "kaiti-nine",
        "qlt_enabled": False,
        "style_register": "restrained",
        "trailing_sections": 3,
        "t9_perspective": "single",
        "t9_policy": "optional_off",
        "t9_disposition": "advisory_only",
        "journal_matching": False,
        "min_literature": 10,
        "floor_mode": "hard",
        "gate_na": ["M-Form-2", "M-Form-7", "M-Exist-12"],
        "na_reason": {
            "M-Form-2": "Proposal reports use 3 trailing source sections instead of the 5-section bundle.",
            "M-Form-7": "5-section trailing order assertion does not apply to proposals.",
            "M-Exist-12": "Proposals do not require a finalized contribution statement section.",
        },
    },
    "academic-cn": {
        "scene": "Social science empirical journal paper",
        "citation_mode": "numbered",
        "citation_standard": "GB/T 7714",
        "structure": "imrad",
        "qlt_enabled": True,
        "style_register": "restrained",
        "trailing_sections": 9,
        "t9_perspective": "triple",
        "t9_policy": "required",
        "t9_disposition": "track_b",
        "journal_matching": True,
        "min_literature": 3,
        "floor_mode": "hard",
        "gate_na": [],
        "na_reason": {},
    },
    "academic-hum": {
        "scene": "Humanities/theoretical journal paper",
        "citation_mode": "numbered",
        "citation_standard": "GB/T 7714",
        "structure": "imrad-alternate",
        "qlt_enabled": True,
        "style_register": "restrained",
        "trailing_sections": 9,
        "t9_perspective": "triple",
        "t9_policy": "required",
        "t9_disposition": "track_b",
        "journal_matching": True,
        "min_literature": 15,
        "floor_mode": "hard",
        "gate_na": [],
        "na_reason": {},
    },
    "academic-case": {
        "scene": "Case-study / qualitative paper",
        "citation_mode": "numbered",
        "citation_standard": "GB/T 7714",
        "structure": "imrad-identification",
        "qlt_enabled": True,
        "style_register": "restrained",
        "trailing_sections": 9,
        "t9_perspective": "triple",
        "t9_policy": "required",
        "t9_disposition": "track_b",
        "journal_matching": True,
        "min_literature": 3,
        "floor_mode": "hard",
        "gate_na": [],
        "na_reason": {},
    },
    "course": {
        "scene": "Course essay or dissertation chapter",
        "citation_mode": "numbered",
        "citation_standard": "GB/T 7714 / APA",
        "structure": "imrad",
        "qlt_enabled": False,
        "style_register": "restrained",
        "trailing_sections": 9,
        "t9_perspective": "single",
        "t9_policy": "optional_off",
        "t9_disposition": "advisory_only",
        "journal_matching": False,
        "min_literature": 3,
        "floor_mode": "hard",
        "gate_na": [],
        "na_reason": {},
    },
    "lit-review": {
        "scene": "Literature review / annual survey",
        "citation_mode": "numbered",
        "citation_standard": "GB/T 7714 / APA",
        "structure": "imrad-alternate",
        "qlt_enabled": True,
        "style_register": "neutral",
        "trailing_sections": 9,
        "t9_perspective": "triple",
        "t9_policy": "optional_on",
        "t9_disposition": "track_b",
        "journal_matching": False,
        "min_literature": 15,
        "floor_mode": "hard",
        "gate_na": [],
        "na_reason": {},
    },
    "book-review": {
        "scene": "Long-form academic book review",
        "citation_mode": "numbered",
        "citation_standard": "GB/T 7714 / inline",
        "structure": "alternate-or-off",
        "qlt_enabled": False,
        "style_register": "neutral",
        "trailing_sections": 5,
        "t9_perspective": "single",
        "t9_policy": "optional_off",
        "t9_disposition": "advisory_only",
        "journal_matching": False,
        "min_literature": 2,
        "floor_mode": "hard",
        "gate_na": ["M-Form-8"],
        "na_reason": {
            "M-Form-8": "Book reviews may waive per-section triangulation when no multi-source structure gate applies.",
        },
    },
    "policy": {
        "scene": "Policy analysis / advisory brief",
        "citation_mode": "inline",
        "citation_standard": "GB/T 7714 / simplified inline",
        "structure": "imrad-alternate",
        "qlt_enabled": False,
        "style_register": "neutral",
        "trailing_sections": 5,
        "t9_perspective": "single",
        "t9_policy": "optional_off",
        "t9_disposition": "advisory_only",
        "journal_matching": False,
        "min_literature": 2,
        "floor_mode": "soft",
        "gate_na": [],
        "na_reason": {},
    },
    "report-3rd": {
        "scene": "Independent white paper / 3rd-party report",
        "citation_mode": "inline",
        "citation_standard": "inline",
        "structure": "off",
        "qlt_enabled": False,
        "style_register": "neutral",
        "trailing_sections": 5,
        "t9_perspective": "single",
        "t9_policy": "optional_off",
        "t9_disposition": "advisory_only",
        "journal_matching": False,
        "min_literature": 1,
        "floor_mode": "soft",
        "gate_na": ["M-Form-8", "M-Exist-12"],
        "na_reason": {
            "M-Form-8": "Structure gate is off for 3rd-party reports; per-section triangulation is N/A.",
            "M-Exist-12": "Academic contribution statement is not required for non-academic reports.",
        },
    },
    "biz-review": {
        "scene": "Business / cultural / social commentary",
        "citation_mode": "inline",
        "citation_standard": "inline",
        "structure": "off",
        "qlt_enabled": False,
        "style_register": "neutral",
        "trailing_sections": 5,
        "t9_perspective": "single",
        "t9_policy": "optional_off",
        "t9_disposition": "advisory_only",
        "journal_matching": False,
        "min_literature": 1,
        "floor_mode": "soft",
        "gate_na": ["M-Form-8", "M-Exist-12"],
        "na_reason": {
            "M-Form-8": "Structure gate is off for commentary columns.",
            "M-Exist-12": "Academic contribution statement is not required for commentary.",
        },
    },
    "industry": {
        "scene": "Industry analysis deep-dive",
        "citation_mode": "inline",
        "citation_standard": "inline",
        "structure": "off",
        "qlt_enabled": False,
        "style_register": "neutral",
        "trailing_sections": 5,
        "t9_perspective": "single",
        "t9_policy": "optional_off",
        "t9_disposition": "advisory_only",
        "journal_matching": False,
        "min_literature": 2,
        "floor_mode": "soft",
        "gate_na": ["M-Form-8", "M-Exist-12"],
        "na_reason": {
            "M-Form-8": "Structure gate is off for industry analysis articles.",
            "M-Exist-12": "Academic contribution statement is not required for industry analysis.",
        },
    },
    "wechat": {
        "scene": "Long-form social article",
        "citation_mode": "inline",
        "citation_standard": "inline",
        "structure": "off",
        "qlt_enabled": False,
        "style_register": "vivid",
        "trailing_sections": 5,
        "t9_perspective": "single",
        "t9_policy": "optional_off",
        "t9_disposition": "advisory_only",
        "journal_matching": False,
        "min_literature": 1,
        "floor_mode": "soft",
        "gate_na": ["M-Form-8", "M-Exist-12"],
        "na_reason": {
            "M-Form-8": "Structure gate is off for social long-form articles.",
            "M-Exist-12": "Academic contribution statement is not required for social articles.",
        },
    },
}

ENTRY_TRACKS: dict[str, set[str]] = {
    "quick_draft": {"report-3rd", "biz-review", "industry", "wechat"},
    "standard_article": {"report-3rd", "biz-review", "industry", "wechat", "policy", "book-review"},
    "academic_submission": {"academic-cn", "academic-hum", "academic-case", "kaiti", "lit-review", "course"},
}

FAILURE_MODES: dict[str, dict[str, str]] = {
    "F1": {"name": "Hallucinated Citation", "controls": "G1, G0.5, M-Exist-1"},
    "F2": {"name": "Hallucinated / Stale Data", "controls": "G2, G11, M-Fact-1"},
    "F3": {"name": "Early Framework Lock-in", "controls": "G0.5, P3.5, M-Exist-11"},
    "F4": {"name": "Self-Consistent Logic Trap", "controls": "G3, T4 Claim-Evidence Map"},
    "F5": {"name": "Patchwork Section Breaks", "controls": "G4, G8, M-Form-7"},
    "F6": {"name": "Over-Defensive Tone", "controls": "G0.5, G6"},
    "F7": {"name": "Author Voice Drift", "controls": "G0.5, G14-G"},
    "F8": {"name": "Data Trust Mixing", "controls": "G12, M-Form-6, M-Exist-3, T2.5"},
    "F9": {"name": "Weak Argument Strength", "controls": "T6 C2-C5, M-Form-8 overload"},
}

M_GATES: dict[str, dict[str, str]] = {
    "M-Form-1": {"family": "M-Form", "title": "Citation annotation completeness"},
    "M-Form-2": {"family": "M-Form", "title": "Required trailing sections existence"},
    "M-Form-3": {"family": "M-Form", "title": "Temporary placeholder residue"},
    "M-Form-4": {"family": "M-Form", "title": "Internal role metadata leakage"},
    "M-Form-5": {"family": "M-Form", "title": "Process language residue"},
    "M-Form-6": {"family": "M-Form", "title": "Data trust level declaration"},
    "M-Form-7": {"family": "M-Form", "title": "Trailing section whitelist and order"},
    "M-Form-8": {"family": "M-Form", "title": "Triangular evidence coverage & overload"},
    "M-Form-9": {"family": "M-Form", "title": "Figure slot to SVG reconciliation"},
    "M-Form-10": {"family": "M-Form", "title": "Evidence card index completeness"},
    "M-Form-11": {"family": "M-Form", "title": "On-demand material loading closure"},
    "M-Exist-1": {"family": "M-Exist", "title": "Bidirectional citation vs bibliography check"},
    "M-Exist-2": {"family": "M-Exist", "title": "Evidence bundle manifest integrity"},
    "M-Exist-3": {"family": "M-Exist", "title": "Cross-artifact reference closure"},
    "M-Exist-4": {"family": "M-Exist", "title": "Audit finding closure"},
    "M-Exist-5": {"family": "M-Exist", "title": "Stage gate record tables"},
    "M-Exist-6": {"family": "M-Exist", "title": "Peer review & journal-fit math check"},
    "M-Exist-7": {"family": "M-Exist", "title": "Delivery note required fields"},
    "M-Exist-8": {"family": "M-Exist", "title": "Critique report C1-C7 coverage"},
    "M-Exist-9": {"family": "M-Exist", "title": "Audit report G0-G14 coverage"},
    "M-Exist-10": {"family": "M-Exist", "title": "Outline summary six-element block"},
    "M-Exist-11": {"family": "M-Exist", "title": "Counter-argument closure"},
    "M-Exist-12": {"family": "M-Exist", "title": "Contribution statement (academic)"},
    "M-Integrity-1": {"family": "M-Integrity", "title": "T2.5 gate completeness"},
    "M-Integrity-2": {"family": "M-Integrity", "title": "Manual cross-file judgment (human)"},
    "M-Fact-1": {"family": "M-Fact", "title": "Cross-section numeric fact consistency"},
}

TRAILING_SECTION_TITLES = [
    "参考文献",
    "数据来源",
    "案例来源",
    "先行者文献",
    "AI 使用声明",
    "AI使用声明",
    "致谢",
    "基金项目",
    "作者贡献声明",
    "利益冲突声明",
    "伦理声明",
    "数据可用性声明",
]

REQUIRED_FIVE_TRAILING = ["参考文献", "数据来源", "案例来源", "先行者文献", "AI 使用声明"]

# Clean-room Chinese anti-AI-style lexicons (G14)
G14_A_TEMPLATES = [
    "综上所述",
    "笔者认为",
    "本文认为",
    "值得关注的是",
    "不容忽视",
    "在新时代背景下",
    "具有重要的理论与现实意义",
]

G14_C_BUZZWORDS = [
    "赋能",
    "抓手",
    "底层逻辑",
    "范式",
    "迭代",
    "路径",
]

G14_H_SLOGANS = [
    "重要讲话精神",
    "重要指示",
    "根本遵循",
    "高质量发展新格局",
]

PLACEHOLDER_PATTERNS = [
    re.compile(r"\[待补[^\]]*\]"),
    re.compile(r"\bTBD\b", re.IGNORECASE),
    re.compile(r"\bTODO\b", re.IGNORECASE),
    re.compile(r"<[…\.]{1,3}>"),
    re.compile(r"\?{3,}"),
]

METADATA_LEAK_PATTERNS = [
    re.compile(r"\bT[0-9]\s*(?:主控|写手|审计|检索|分析|终检|审稿|批判)"),
    re.compile(r"(?:输入材料|内部草稿|未定稿说明|仅限内部审核)"),
]

PROCESS_LANGUAGE_PATTERNS = [
    re.compile(r"本次审计发现"),
    re.compile(r"经过检查"),
    re.compile(r"我们决定"),
    re.compile(r"下一步将"),
    re.compile(r"已按要求修改"),
]

CITATION_TOKEN_RE = re.compile(r"\[((?:L|D|C|S|P|先)\d{1,3})\]")
H2_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
FIGURE_SLOT_RE = re.compile(r"\[图(\d+)[：:]\s*([^\]]+)\]")
REBUTTAL_RE = re.compile(r"(?:反方|反驳|局限|然而|但是|质疑|回应|反对意见)")
CONTRIBUTION_RE = re.compile(r"(?:边际贡献|核心贡献|创新点|本文贡献|理论贡献)")


def count_han_chars(text: str) -> int:
    """Count CJK Unified Ideographs (U+4E00..U+9FFF)."""
    return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")


def _split_h2_sections(markdown_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Split markdown into preamble and H2 sections preserving line offsets."""
    lines = markdown_text.splitlines()
    preamble_lines: list[str] = []
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for lineno, line in enumerate(lines, start=1):
        match = re.match(r"^##\s+(.+?)\s*$", line)
        if match:
            if current is not None:
                current["body"] = "\n".join(current["lines"])
                sections.append(current)
            current = {"title": match.group(1).strip(), "start_line": lineno, "lines": []}
        elif current is not None:
            current["lines"].append(line)
        else:
            preamble_lines.append(line)

    if current is not None:
        current["body"] = "\n".join(current["lines"])
        sections.append(current)

    return "\n".join(preamble_lines), sections


def _is_trailing_section(title: str) -> bool:
    normalized = title.replace(" ", "")
    return any(normalized.startswith(t.replace(" ", "")) for t in TRAILING_SECTION_TITLES)


def _extract_body_without_trailing(markdown_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Return body text excluding trailing bibliography/declaration sections."""
    preamble, sections = _split_h2_sections(markdown_text)
    body_parts = [preamble] if preamble.strip() else []
    body_sections: list[dict[str, Any]] = []
    for sec in sections:
        if _is_trailing_section(sec["title"]):
            continue
        body_sections.append(sec)
        body_parts.append(f"## {sec['title']}\n{sec['body']}")
    return "\n\n".join(body_parts), body_sections


def _classify_citation_id(cid: str) -> str:
    if cid.startswith(("L", "先", "P")):
        return "literature"
    if cid.startswith("D"):
        return "data"
    if cid.startswith("C"):
        return "case"
    if cid.startswith("S"):
        return "source"
    return "other"


def _severity_exit_code(severities: list[str]) -> int:
    if "P0" in severities:
        return 2
    if "P1" in severities:
        return 1
    if "P2" in severities or "SKIP" in severities:
        return 3
    return 0


def select_genre_profile(
    genre: str | None = None,
    target_chars: int = 5000,
    entry_track: str | None = None,
) -> dict[str, Any]:
    """Resolve genre profile, word-count tier, T9 branch, and applicable gates."""
    code = (genre or "academic-cn").strip()
    if code not in GENRE_PROFILES:
        valid = ", ".join(sorted(GENRE_PROFILES.keys()))
        raise ValueError(f"Unknown genre '{code}'. Valid options: {valid}")

    profile = copy.deepcopy(GENRE_PROFILES[code])
    if target_chars < 2000:
        tier = "short_direct"
        tier_note = "Simplified 2-role drafting (T0 + T5)."
    elif target_chars < 3000:
        tier = "light"
        tier_note = "T1/T2 required, T3 empty-card protocol allowed, T6 optional skip."
    elif target_chars < 5000:
        tier = "standard"
        tier_note = "Full pipeline; T3 required; T6 optional; T9 follows genre policy."
    elif target_chars < 20000:
        tier = "full"
        tier_note = "Full 9-role pipeline with T6/T7 and revision loop (A-track <= 2)."
    else:
        tier = "split_chapters_recommended"
        tier_note = ">=20,000 chars should be split into chapter projects sharing an evidence pool."

    track_warning = None
    if entry_track is not None:
        if entry_track not in ENTRY_TRACKS:
            raise ValueError(f"Unknown entry_track '{entry_track}'. Valid: {sorted(ENTRY_TRACKS)}")
        if code not in ENTRY_TRACKS[entry_track]:
            track_warning = (
                f"Genre '{code}' is outside the standard candidate set for entry track '{entry_track}'."
            )

    return {
        "genre": code,
        "profile": profile,
        "target_chars": target_chars,
        "word_count_tier": tier,
        "tier_note": tier_note,
        "entry_track": entry_track,
        "track_warning": track_warning,
        "total_registered_gates": len(M_GATES),
        "active_mechanical_gates": [
            gid for gid in M_GATES if gid not in profile["gate_na"] and gid != "M-Integrity-2"
        ],
    }


def plan_pipeline(
    topic: str,
    genre: str = "academic-cn",
    target_chars: int = 5000,
    full_human_review: bool = False,
    enable_style_gate: bool = True,
    enable_t9: bool | None = None,
    external_consent: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Create a T0-T9 pipeline execution plan and state machine snapshot."""
    clean_topic = (topic or "").strip()
    if not clean_topic:
        raise ValueError("topic must be a non-empty string")

    genre_info = select_genre_profile(genre=genre, target_chars=target_chars)
    t9_policy = genre_info["profile"]["t9_policy"]
    if t9_policy == "required":
        t9_active = True
    elif enable_t9 is not None:
        t9_active = bool(enable_t9)
    else:
        t9_active = t9_policy == "optional_on"

    consent = external_consent or {}
    consent_complete = all(bool(str(consent.get(k, "")).strip()) for k in ("search", "inference", "sanitization"))

    checkpoints = {
        "P0": {"mode": "blocking", "confirmed": False, "consent_complete": consent_complete},
        "P2.5": {"mode": "blocking" if full_human_review else "notify", "confirmed": False},
        "P3.5": {"mode": "blocking" if full_human_review else "notify", "confirmed": False},
        "P5": {"mode": "blocking", "confirmed": False},
    }

    skipped_stages: list[str] = []
    if not enable_style_gate:
        skipped_stages.append("style_gate")
    if not t9_active:
        skipped_stages.append("peer_review")

    return {
        "plugin_id": PLUGIN_ID,
        "topic": clean_topic,
        "genre": genre,
        "target_chars": target_chars,
        "word_count_tier": genre_info["word_count_tier"],
        "current_stage": "topic_auth",
        "status": "initialized",
        "full_human_review": full_human_review,
        "enable_style_gate": enable_style_gate,
        "t9_active": t9_active,
        "skipped_stages": skipped_stages,
        "external_consent": {
            "search": str(consent.get("search", "")).strip(),
            "inference": str(consent.get("inference", "")).strip(),
            "sanitization": str(consent.get("sanitization", "")).strip(),
        },
        "checkpoints": checkpoints,
        "revision_budgets": {
            "track_a_used": 0,
            "track_a_max": 2,
            "track_b_used": 0,
            "track_b_max": 1,
            "track_g_used": 0,
            "track_g_max": 2,
        },
        "history": [
            {"from_stage": None, "to_stage": "topic_auth", "actor": "T0", "note": "Pipeline initialized"}
        ],
    }


def advance_stage(
    state: dict[str, Any],
    target_stage: str,
    actor: str = "T0",
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and perform a state transition inside the T0-T9 pipeline."""
    if not isinstance(state, dict) or "current_stage" not in state:
        raise ValueError("state must be a pipeline state dictionary created by plan_pipeline")
    if target_stage not in STAGE_INDEX:
        raise ValueError(f"Unknown target_stage '{target_stage}'. Valid: {list(STAGE_INDEX)}")
    if actor not in ROLES:
        raise ValueError(f"Unknown actor '{actor}'. Valid: {list(ROLES)}")

    updated = copy.deepcopy(state)
    current = updated["current_stage"]
    ev = evidence or {}

    if target_stage not in ALLOWED_TRANSITIONS.get(current, set()):
        return {
            "ok": False,
            "error": f"Illegal transition from '{current}' to '{target_stage}'.",
            "allowed_next": sorted(ALLOWED_TRANSITIONS.get(current, set())),
            "state": updated,
        }

    # Independence guards
    if target_stage in {"drafting", "revision"} and actor == "T7":
        return {"ok": False, "error": "Role independence violation: T7 auditor cannot write or revise drafts.", "state": updated}
    if target_stage == "audit" and actor == "T5":
        return {"ok": False, "error": "Role independence violation: T5 writer cannot perform independent audit.", "state": updated}
    if target_stage == "finalize" and actor not in {"T0", "T8"}:
        return {"ok": False, "error": "T8 finalization must be executed by T0/T8 coordinator identity.", "state": updated}

    # P0 consent gate before leaving topic_auth
    if current == "topic_auth" and target_stage == "retrieval":
        consent = updated.get("external_consent", {})
        if ev.get("external_consent") and isinstance(ev["external_consent"], dict):
            for k in ("search", "inference", "sanitization"):
                if k in ev["external_consent"]:
                    consent[k] = str(ev["external_consent"][k]).strip()
            updated["external_consent"] = consent
        missing = [k for k in ("search", "inference", "sanitization") if not str(consent.get(k, "")).strip()]
        if missing:
            return {
                "ok": False,
                "error": f"P0 checkpoint blocked: missing external consent fields {missing}.",
                "state": updated,
            }
        updated["checkpoints"]["P0"]["confirmed"] = True
        updated["checkpoints"]["P0"]["consent_complete"] = True

    # T2.5 gate before entering analysis
    if target_stage == "analysis" and current in {"retrieval", "gap_fill"}:
        if ev.get("trust_levels_complete") is False:
            return {"ok": False, "error": "Gate T2.5 failed: data card trust levels incomplete.", "state": updated}
        genre_info = select_genre_profile(updated.get("genre", "academic-cn"), updated.get("target_chars", 5000))
        min_lit = genre_info["profile"]["min_literature"]
        lit_count = ev.get("literature_count")
        if lit_count is not None and int(lit_count) < min_lit and not ev.get("accepted_gap"):
            return {
                "ok": False,
                "error": f"Gate T2.5 failed: literature_count={lit_count} < required min_literature={min_lit}.",
                "state": updated,
            }

    # Revision loop budget checks
    if target_stage == "revision":
        track = str(ev.get("track", "A")).upper()
        budgets = updated["revision_budgets"]
        if track == "A":
            if budgets["track_a_used"] >= budgets["track_a_max"]:
                return {
                    "ok": False,
                    "error": "A-track revision budget exhausted (max 2 rounds); escalate to coordinator/human.",
                    "state": updated,
                }
            budgets["track_a_used"] += 1
        elif track == "B":
            if budgets["track_b_used"] >= budgets["track_b_max"]:
                return {
                    "ok": False,
                    "error": "B-track revision budget exhausted (max 1 deepening round).",
                    "state": updated,
                }
            budgets["track_b_used"] += 1
        elif track == "G":
            if budgets["track_g_used"] >= budgets["track_g_max"]:
                return {
                    "ok": False,
                    "error": "G-ring anti-AI-style revision budget exhausted (max 2 rounds); manual polish required.",
                    "state": updated,
                }
            budgets["track_g_used"] += 1
        else:
            return {"ok": False, "error": f"Unknown revision track '{track}'. Expected A, B, or G.", "state": updated}

    # Checkpoint confirmations
    if current == "outline_checkpoint":
        if updated["checkpoints"]["P2.5"]["mode"] == "blocking" and not ev.get("human_confirmed"):
            return {"ok": False, "error": "P2.5 outline checkpoint requires human_confirmed=true in full-review mode.", "state": updated}
        updated["checkpoints"]["P2.5"]["confirmed"] = True
    if current == "insight_checkpoint":
        if updated["checkpoints"]["P3.5"]["mode"] == "blocking" and not ev.get("human_confirmed"):
            return {"ok": False, "error": "P3.5 insight checkpoint requires human_confirmed=true in full-review mode.", "state": updated}
        updated["checkpoints"]["P3.5"]["confirmed"] = True

    # T7.5 gate before finalize
    if target_stage == "finalize":
        m_exit = ev.get("m_gate_exit", 0)
        p0_open = int(ev.get("p0_open", 0))
        adjudicated = bool(ev.get("adjudicated", False))
        if p0_open > 0:
            return {"ok": False, "error": f"Gate T7.5 blocked: {p0_open} open P0 finding(s) remain.", "state": updated}
        if int(m_exit) != 0 and not adjudicated:
            return {
                "ok": False,
                "error": f"Gate T7.5 blocked: m_gate_exit={m_exit} without documented adjudication.",
                "state": updated,
            }

    if target_stage == "delivered":
        if not ev.get("human_confirmed") and not ev.get("full_auto_authorized"):
            return {
                "ok": False,
                "error": "P5 delivery checkpoint requires human_confirmed=true or full_auto_authorized=true.",
                "state": updated,
            }
        updated["checkpoints"]["P5"]["confirmed"] = True
        updated["status"] = "completed"
    else:
        updated["status"] = "in_progress"

    updated["current_stage"] = target_stage
    updated["history"].append(
        {
            "from_stage": current,
            "to_stage": target_stage,
            "actor": actor,
            "note": str(ev.get("note", "transition ok")),
        }
    )
    return {"ok": True, "state": updated}


def check_triangulation(
    markdown_text: str,
    accepted_gaps: list[str] | None = None,
    min_literature: int = 3,
) -> dict[str, Any]:
    """Check H2 substantive sections for triangular [L]/[D]/[C]/[S]/[P] evidence."""
    gaps = {g.strip() for g in (accepted_gaps or []) if str(g).strip()}
    _, body_sections = _extract_body_without_trailing(markdown_text)

    all_ids: list[str] = []
    section_results: list[dict[str, Any]] = []
    id_section_counts: dict[str, int] = {}
    findings: list[dict[str, Any]] = []

    for sec in body_sections:
        tokens = CITATION_TOKEN_RE.findall(sec["body"])
        unique_ids = sorted(set(tokens))
        all_ids.extend(unique_ids)
        categories = sorted({_classify_citation_id(cid) for cid in unique_ids})
        has_lit = "literature" in categories
        for cid in unique_ids:
            id_section_counts[cid] = id_section_counts.get(cid, 0) + 1

        is_exempt = sec["title"] in gaps
        if is_exempt:
            severity = "EXEMPT"
            note = "Listed in accepted_gaps"
        elif len(categories) == 0:
            severity = "P0"
            note = "Zero evidence categories cited in substantive section"
        elif len(categories) == 1:
            severity = "P1"
            note = f"Only one evidence category ({categories[0]}) cited"
        elif not has_lit:
            severity = "P2"
            note = "Multiple categories cited but missing literature anchor ([Lxx]/[先NN])"
        else:
            severity = "PASS"
            note = "Triangulated with literature anchor"

        if severity in {"P0", "P1", "P2"}:
            findings.append({"section": sec["title"], "severity": severity, "detail": note})

        section_results.append(
            {
                "title": sec["title"],
                "start_line": sec["start_line"],
                "citation_ids": unique_ids,
                "categories": categories,
                "category_count": len(categories),
                "has_literature": has_lit,
                "severity": severity,
                "note": note,
            }
        )

    overloaded = sorted(cid for cid, count in id_section_counts.items() if count >= 3)
    for cid in overloaded:
        findings.append(
            {
                "section": "ALL",
                "severity": "P1",
                "detail": f"Evidence load-bearing warning: [{cid}] anchors {id_section_counts[cid]} sections (>=3).",
            }
        )

    unique_all = sorted(set(all_ids))
    unique_lit = [cid for cid in unique_all if _classify_citation_id(cid) == "literature"]
    unique_data = [cid for cid in unique_all if _classify_citation_id(cid) == "data"]
    unique_case = [cid for cid in unique_all if _classify_citation_id(cid) == "case"]

    lit_shortfall = len(unique_lit) < min_literature
    if lit_shortfall:
        findings.append(
            {
                "section": "ALL",
                "severity": "P1",
                "detail": f"Unique literature count {len(unique_lit)} < required min_literature {min_literature}.",
            }
        )

    severities = [f["severity"] for f in findings]
    overall = "P0" if "P0" in severities else ("P1" if "P1" in severities else ("P2" if "P2" in severities else "PASS"))
    return {
        "gate": "M-Form-8",
        "overall_status": overall,
        "section_count": len(section_results),
        "sections": section_results,
        "unique_counts": {
            "literature": len(unique_lit),
            "data": len(unique_data),
            "case": len(unique_case),
            "total": len(unique_all),
        },
        "overloaded_evidence": overloaded,
        "min_literature": min_literature,
        "literature_shortfall": lit_shortfall,
        "accepted_gaps": sorted(gaps),
        "findings": findings,
    }


def run_mechanical_gates(
    markdown_text: str,
    genre: str = "academic-cn",
    metadata: dict[str, Any] | None = None,
    target_chars: int | None = None,
) -> dict[str, Any]:
    """Run mechanical M-gate verification checks on markdown prose and optional metadata."""
    meta = metadata or {}
    genre_info = select_genre_profile(genre=genre, target_chars=target_chars or 5000)
    profile = genre_info["profile"]
    gate_na = set(profile["gate_na"])
    na_reason = profile["na_reason"]

    body_text, _ = _extract_body_without_trailing(markdown_text)
    _, all_sections = _split_h2_sections(markdown_text)
    trailing_sections = [s for s in all_sections if _is_trailing_section(s["title"])]
    trailing_titles = [s["title"].replace(" ", "") for s in trailing_sections]
    trailing_text = "\n".join(f"## {s['title']}\n{s['body']}" for s in trailing_sections)

    results: list[dict[str, Any]] = []

    def add_gate(gate_id: str, passed: bool | str, severity: str, detail: str, failure_mode: str = "") -> None:
        results.append(
            {
                "gate": gate_id,
                "status": "SKIP" if passed == "SKIP" else ("NA" if passed == "NA" else ("PASS" if passed else "FAIL")),
                "severity": severity,
                "detail": detail,
                "failure_mode": failure_mode,
            }
        )

    # M-Form-1: Citation annotation completeness
    body_cites = sorted(set(CITATION_TOKEN_RE.findall(body_text)))
    body_lit = [c for c in body_cites if _classify_citation_id(c) == "literature"]
    if not body_cites:
        add_gate("M-Form-1", False, "P0", "No citation tokens ([Lxx]/[Dxx]/[Cxx]) found in body.", "F1")
    elif len(body_lit) < profile["min_literature"]:
        add_gate(
            "M-Form-1",
            False,
            "P1",
            f"Literature citations {len(body_lit)} < genre min_literature {profile['min_literature']}.",
            "F1",
        )
    else:
        add_gate("M-Form-1", True, "PASS", f"Found {len(body_cites)} citations ({len(body_lit)} literature).")

    # M-Form-2: Required trailing sections
    if "M-Form-2" in gate_na:
        add_gate("M-Form-2", "NA", "NA", na_reason["M-Form-2"])
    else:
        missing_sec = [t for t in REQUIRED_FIVE_TRAILING if t.replace(" ", "") not in trailing_titles]
        if missing_sec:
            add_gate("M-Form-2", False, "P0", f"Missing required trailing sections: {missing_sec}.", "F5")
        else:
            add_gate("M-Form-2", True, "PASS", "All 5 required trailing sections present.")

    # M-Form-3: Temporary placeholder residue
    ph_hits = sum(len(pat.findall(body_text)) for pat in PLACEHOLDER_PATTERNS)
    if ph_hits >= 3:
        add_gate("M-Form-3", False, "P0", f"Found {ph_hits} placeholder residues (>=3).", "F5")
    elif ph_hits > 0:
        add_gate("M-Form-3", False, "P1", f"Found {ph_hits} placeholder residue(s).", "F5")
    else:
        add_gate("M-Form-3", True, "PASS", "No placeholder residue detected.")

    # M-Form-4: Internal metadata leakage
    leak_hits = sum(len(pat.findall(markdown_text)) for pat in METADATA_LEAK_PATTERNS)
    if leak_hits > 0:
        add_gate("M-Form-4", False, "P0", f"Detected {leak_hits} internal role/metadata leak(s).", "F5")
    else:
        add_gate("M-Form-4", True, "PASS", "No internal metadata leakage detected.")

    # M-Form-5: Process language residue
    proc_hits = sum(len(pat.findall(body_text)) for pat in PROCESS_LANGUAGE_PATTERNS)
    if proc_hits > 10:
        add_gate("M-Form-5", False, "P0", f"Found {proc_hits} process-language residues (>10).", "F6")
    elif proc_hits > 0:
        add_gate("M-Form-5", False, "P2", f"Found {proc_hits} process-language phrase(s).", "F6")
    else:
        add_gate("M-Form-5", True, "PASS", "No process language residue detected.")

    # M-Form-6: Trust level declarations
    data_cards = meta.get("data_cards")
    if isinstance(data_cards, list) and data_cards:
        missing_trust = [
            c.get("id", "unknown") for c in data_cards if not str(c.get("trust_level", "")).strip()
        ]
        if missing_trust:
            add_gate("M-Form-6", False, "P1", f"Data cards missing trust_level: {missing_trust}.", "F8")
        else:
            add_gate("M-Form-6", True, "PASS", f"All {len(data_cards)} data cards declare trust_level.")
    else:
        add_gate("M-Form-6", "SKIP", "SKIP", "No data_cards metadata supplied for trust-level check.", "F8")

    # M-Form-7: Trailing section order
    if "M-Form-7" in gate_na:
        add_gate("M-Form-7", "NA", "NA", na_reason["M-Form-7"])
    else:
        req_positions = [
            trailing_titles.index(t.replace(" ", ""))
            for t in REQUIRED_FIVE_TRAILING
            if t.replace(" ", "") in trailing_titles
        ]
        if len(req_positions) < 2:
            add_gate("M-Form-7", "SKIP", "SKIP", "Insufficient trailing sections to assert order.", "F5")
        elif req_positions != sorted(req_positions):
            add_gate("M-Form-7", False, "P1", "Trailing required sections are out of canonical order.", "F5")
        else:
            add_gate("M-Form-7", True, "PASS", "Trailing section order matches whitelist.")

    # M-Form-8: Triangulation check
    if "M-Form-8" in gate_na:
        add_gate("M-Form-8", "NA", "NA", na_reason["M-Form-8"])
    else:
        tri = check_triangulation(
            markdown_text,
            accepted_gaps=meta.get("accepted_gaps"),
            min_literature=profile["min_literature"],
        )
        tri_ok = tri["overall_status"] == "PASS"
        add_gate(
            "M-Form-8",
            tri_ok,
            tri["overall_status"],
            f"{len(tri['findings'])} triangulation/overload finding(s) across {tri['section_count']} section(s).",
            "F9",
        )

    # M-Form-9: Figure slot reconciliation
    slots = [m.group(1) for m in FIGURE_SLOT_RE.finditer(markdown_text)]
    supplied_figs = [str(x) for x in meta.get("figures", [])] if "figures" in meta else None
    if not slots:
        add_gate("M-Form-9", "NA", "NA", "No figure slots declared in manuscript.")
    elif supplied_figs is None:
        add_gate("M-Form-9", "SKIP", "SKIP", f"Found {len(slots)} figure slot(s) but no figures list provided.")
    else:
        missing_figs = [s for s in slots if not any(f.startswith(f"图{s}_") or f == s for f in supplied_figs)]
        if missing_figs:
            sev = "P0" if len(missing_figs) == len(slots) else "P1"
            add_gate("M-Form-9", False, sev, f"Missing SVG figure file(s) for slot(s): {missing_figs}.", "F5")
        else:
            add_gate("M-Form-9", True, "PASS", f"All {len(slots)} figure slot(s) matched.")

    # M-Form-11: Material loading closure
    loaded_refs = meta.get("loaded_refs")
    if isinstance(loaded_refs, list):
        loaded_set = {str(x).strip("[]") for x in loaded_refs}
        unloaded = [c for c in body_cites if c not in loaded_set]
        if unloaded:
            add_gate("M-Form-11", False, "P1", f"Cited IDs absent from loaded_refs: {unloaded}.", "F1")
        else:
            add_gate("M-Form-11", True, "PASS", "All body citations belong to loaded_refs.")
    else:
        add_gate("M-Form-11", "SKIP", "SKIP", "No loaded_refs manifest provided.")

    # M-Exist-1: Bidirectional citation vs trailing bibliography
    trailing_cites = sorted(set(CITATION_TOKEN_RE.findall(trailing_text)))
    if not trailing_sections:
        add_gate("M-Exist-1", "SKIP", "SKIP", "Trailing source sections missing; M-Form-2 takes precedence.", "F1")
    else:
        missing_in_bib = sorted(set(body_cites) - set(trailing_cites))
        orphan_in_bib = sorted(set(trailing_cites) - set(body_cites))
        if missing_in_bib:
            add_gate("M-Exist-1", False, "P0", f"Body citations missing from trailing sections: {missing_in_bib}.", "F1")
        elif orphan_in_bib:
            add_gate("M-Exist-1", False, "P2", f"Unused trailing citations (orphans): {orphan_in_bib}.", "F1")
        else:
            add_gate("M-Exist-1", True, "PASS", "Body and trailing citations match bidirectionally.")

    # M-Exist-11: Counter-argument / rebuttal balance
    if REBUTTAL_RE.search(body_text):
        add_gate("M-Exist-11", True, "PASS", "Counter-argument / limitation language detected.")
    else:
        add_gate("M-Exist-11", False, "P1", "No counter-argument or rebuttal markers detected in body.", "F3")

    # M-Exist-12: Contribution statement (academic genres)
    if "M-Exist-12" in gate_na:
        add_gate("M-Exist-12", "NA", "NA", na_reason["M-Exist-12"])
    elif CONTRIBUTION_RE.search(body_text):
        add_gate("M-Exist-12", True, "PASS", "Contribution statement detected.")
    else:
        add_gate("M-Exist-12", False, "P1", "Academic genre missing explicit contribution statement.", "F4")

    # M-Integrity-1: T2.5 gate record
    if "t25_passed" in meta:
        if meta["t25_passed"]:
            add_gate("M-Integrity-1", True, "PASS", "T2.5 gate record verified.")
        else:
            add_gate("M-Integrity-1", False, "P0", "T2.5 gate record failed or incomplete.", "F8")
    else:
        add_gate("M-Integrity-1", "SKIP", "SKIP", "No t25_passed flag supplied.", "F8")

    # M-Fact-1: Simple cross-section repeated percentage consistency
    pct_by_label: dict[str, set[str]] = {}
    for label, pct in re.findall(r"([\u4e00-\u9fff]{2,3})(?:约为|达到|占比|为)\s*(\d+(?:\.\d+)?%)", body_text):
        pct_by_label.setdefault(label, set()).add(pct)
    conflicts = {k: sorted(v) for k, v in pct_by_label.items() if len(v) > 1}
    if conflicts:
        add_gate("M-Fact-1", False, "P1", f"Potential cross-section numeric conflicts: {conflicts}.", "F2")
    else:
        add_gate("M-Fact-1", True, "PASS", "No conflicting labeled percentages detected.")

    # Optional G8 word count deviation check
    han_chars = count_han_chars(body_text)
    word_count_report: dict[str, Any] = {"han_chars": han_chars, "target_chars": target_chars, "status": "NA"}
    if target_chars and target_chars > 0:
        ratio = (han_chars - target_chars) / target_chars
        if ratio < -0.10:
            sev = "P0" if profile["floor_mode"] == "hard" else "P2"
            word_count_report = {"han_chars": han_chars, "target_chars": target_chars, "ratio": round(ratio, 4), "status": sev}
            add_gate("G8-CharCount", False, sev, f"Under target by {abs(ratio)*100:.1f}% (floor_mode={profile['floor_mode']}).", "F5")
        elif ratio > 0.05:
            word_count_report = {"han_chars": han_chars, "target_chars": target_chars, "ratio": round(ratio, 4), "status": "P1"}
            add_gate("G8-CharCount", False, "P1", f"Over target by {ratio*100:.1f}% (>5%).", "F5")
        elif ratio > 0.0:
            word_count_report = {"han_chars": han_chars, "target_chars": target_chars, "ratio": round(ratio, 4), "status": "P2"}
            add_gate("G8-CharCount", True, "P2", f"Slightly over target by {ratio*100:.1f}% (<=5% buffer).")
        else:
            word_count_report = {"han_chars": han_chars, "target_chars": target_chars, "ratio": round(ratio, 4), "status": "PASS"}
            add_gate("G8-CharCount", True, "PASS", f"Within target length ({han_chars}/{target_chars} Han chars).")

    active_severities = [g["severity"] for g in results if g["severity"] not in {"PASS", "NA"}]
    raw_exit = _severity_exit_code(active_severities)

    return {
        "plugin_id": PLUGIN_ID,
        "genre": genre,
        "script_exit_raw": raw_exit,
        "exit": raw_exit,
        "counts": {
            "total_evaluated": len(results),
            "p0": sum(1 for g in results if g["severity"] == "P0"),
            "p1": sum(1 for g in results if g["severity"] == "P1"),
            "p2": sum(1 for g in results if g["severity"] == "P2"),
            "skip": sum(1 for g in results if g["severity"] == "SKIP"),
            "na": sum(1 for g in results if g["severity"] == "NA"),
            "pass": sum(1 for g in results if g["severity"] == "PASS"),
        },
        "word_count": word_count_report,
        "gates": results,
    }


def _paragraph_opening_skeleton(paragraph: str) -> str:
    """Normalize a paragraph opening into a template skeleton for G14-B detection."""
    stripped = paragraph.strip()
    if not stripped or stripped.startswith(("#", "-", "*", ">", "|", "[图")):
        return ""
    if re.match(r"^(?:第[一二三四五六七八九十0-9]+|首先|其次|再次|最后|一方面|另一方面)", stripped):
        if stripped.startswith("第"):
            return "ENUM_DI"
        if stripped.startswith(("首先", "其次", "再次", "最后")):
            return "ENUM_SHOU"
        return "ENUM_YIFANG"
    han_only = "".join(ch for ch in stripped if "\u4e00" <= ch <= "\u9fff")
    return han_only[:3] if len(han_only) >= 3 else ""


def check_anti_ai_style(
    markdown_text: str,
    concept_terms: list[str] | None = None,
    has_style_baseline: bool = False,
    style_baseline_matched: bool | None = None,
    exempt_intro_conclusion: bool = True,
) -> dict[str, Any]:
    """Run the 8-dimension Chinese anti-AI-style gate (G14-A through G14-H)."""
    exempt_terms = {t.strip() for t in (concept_terms or []) if str(t).strip()}
    body_text, body_sections = _extract_body_without_trailing(markdown_text)
    body_lines = body_text.splitlines()
    han_total = count_han_chars(body_text)

    # Identify intro/conclusion sections if exemption is active
    exempt_text = ""
    if exempt_intro_conclusion:
        for sec in body_sections:
            if any(k in sec["title"] for k in ("引言", "导言", "结论", "结语")):
                exempt_text += "\n" + sec["body"]

    # G14-A: Academic template phrases
    a_counts: dict[str, int] = {}
    a_triggered: dict[str, int] = {}
    for phrase in G14_A_TEMPLATES:
        total = body_text.count(phrase)
        if exempt_intro_conclusion and phrase in {"本文认为", "笔者认为"} and exempt_text:
            total = max(0, total - exempt_text.count(phrase))
        a_counts[phrase] = total
        if total >= 3:
            a_triggered[phrase] = total
    g14_a_hit = bool(a_triggered)

    # G14-B: Consecutive paragraph opening homogeneity (>=3 consecutive paragraphs)
    paragraphs = [p for p in re.split(r"\n\s*\n", body_text) if p.strip()]
    max_run = 0
    best_skeleton = ""
    cur_run = 0
    prev_skel = ""
    for para in paragraphs:
        skel = _paragraph_opening_skeleton(para)
        if not skel:
            cur_run = 0
            prev_skel = ""
            continue
        if skel == prev_skel:
            cur_run += 1
        else:
            prev_skel = skel
            cur_run = 1
        if cur_run > max_run:
            max_run = cur_run
            best_skeleton = skel
    g14_b_hit = max_run >= 3

    # G14-C: Buzzword frequency with 3-tier accounting (total / exempt / counted)
    c_total_hits: list[dict[str, Any]] = []
    c_exempt_hits: list[dict[str, Any]] = []
    c_counted_hits: list[dict[str, Any]] = []
    for lineno, line in enumerate(body_lines, start=1):
        for term in G14_C_BUZZWORDS:
            for match in re.finditer(re.escape(term), line):
                entry = {"line": lineno, "term": term, "snippet": line.strip()[:60]}
                c_total_hits.append(entry)
                if term in exempt_terms:
                    c_exempt_hits.append({**entry, "reason": "CONCEPT-TERMS whitelist"})
                else:
                    c_counted_hits.append(entry)
    g14_c_hit = len(c_counted_hits) >= 5

    # G14-D: Em-dash overuse (paired U+2014 * 2 / Han chars > 3%)
    em_dash_pairs = body_text.count("\u2014\u2014")
    em_dash_ratio = ((em_dash_pairs * 2) / han_total) if han_total > 0 else 0.0
    g14_d_hit = em_dash_ratio > 0.03

    # G14-E: Non-argumentative three-item parallelism (A、B、C)
    triplet_re = re.compile(r"([\u4e00-\u9fff]{2,8})、([\u4e00-\u9fff]{2,8})、([\u4e00-\u9fff]{2,8})")
    e_hits: list[dict[str, Any]] = []
    for lineno, line in enumerate(body_lines, start=1):
        stripped = line.strip()
        if re.match(r"^(?:[-*]|\d+[.)、]|第[一二三四五六七八九十]+[、.：:])", stripped):
            continue
        for match in triplet_re.finditer(stripped):
            e_hits.append({"line": lineno, "match": match.group(0)})
    g14_e_hit = len(e_hits) >= 3

    # G14-F: First-person pronoun overuse ('我' / Han chars > 1%)
    first_person_count = body_text.count("我")
    first_person_ratio = (first_person_count / han_total) if han_total > 0 else 0.0
    g14_f_hit = first_person_ratio > 0.01

    # G14-G: Personal voice baseline (degrades gracefully if no baseline provided)
    if not has_style_baseline:
        g14_g_status = "DEGRADED_NA"
        g14_g_hit = False
    else:
        g14_g_hit = style_baseline_matched is False
        g14_g_status = "HIT" if g14_g_hit else "PASS"

    # G14-H: Formulaic boilerplate piling (>=3 occurrences)
    h_counts = {phrase: body_text.count(phrase) for phrase in G14_H_SLOGANS}
    h_total = sum(h_counts.values())
    g14_h_hit = h_total >= 3

    dimensions = {
        "G14-A": {"hit": g14_a_hit, "label": "Academic template phrases", "counts": a_counts, "triggered": a_triggered},
        "G14-B": {"hit": g14_b_hit, "label": "Opening homogeneity", "max_consecutive_run": max_run, "skeleton": best_skeleton},
        "G14-C": {
            "hit": g14_c_hit,
            "label": "Buzzword density",
            "total_count": len(c_total_hits),
            "exempt_count": len(c_exempt_hits),
            "counted_count": len(c_counted_hits),
            "counted_hits": c_counted_hits,
            "exempt_hits": c_exempt_hits,
        },
        "G14-D": {"hit": g14_d_hit, "label": "Em-dash overuse", "pair_count": em_dash_pairs, "ratio": round(em_dash_ratio, 4)},
        "G14-E": {"hit": g14_e_hit, "label": "Decorative triads", "counted_count": len(e_hits), "hits": e_hits},
        "G14-F": {"hit": g14_f_hit, "label": "First-person overuse", "count": first_person_count, "ratio": round(first_person_ratio, 4)},
        "G14-G": {"hit": g14_g_hit, "label": "Personal voice baseline", "status": g14_g_status},
        "G14-H": {"hit": g14_h_hit, "label": "Boilerplate slogan piling", "total_count": h_total, "counts": h_counts},
    }

    hit_count = sum(1 for d in dimensions.values() if d["hit"])
    if hit_count <= 2:
        verdict = "Pass"
        g_ring_rounds = 0
        action = "Freeze body and proceed to T9/T8."
    elif hit_count <= 4:
        verdict = "Warning"
        g_ring_rounds = 1
        action = "Enter G-ring revision (1 round; does not consume A/B track budgets)."
    else:
        verdict = "Fail"
        g_ring_rounds = 2
        action = "Enter G-ring revision (up to 2 rounds); escalate to manual polish if still failing."

    return {
        "gate": "G14",
        "scope": "body_excluding_trailing_sections",
        "han_chars": han_total,
        "hit_dimensions": hit_count,
        "verdict": verdict,
        "g_ring_rounds": g_ring_rounds,
        "recommended_action": action,
        "dimensions": dimensions,
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "article_select_genre",
        "description": "Resolve one of 12 genre profiles, T9 decision rule, floor severity, word-count tier, and N/A gates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "genre": {"type": "string", "description": "Genre profile code (e.g. academic-cn, industry, wechat)."},
                "target_chars": {"type": "integer", "default": 5000},
                "entry_track": {"type": "string", "enum": ["quick_draft", "standard_article", "academic_submission"]},
            },
        },
    },
    {
        "name": "article_plan_pipeline",
        "description": "Initialize a T0-T9 long-form article pipeline state machine with human checkpoints and revision budgets.",
        "inputSchema": {
            "type": "object",
            "required": ["topic"],
            "properties": {
                "topic": {"type": "string"},
                "genre": {"type": "string", "default": "academic-cn"},
                "target_chars": {"type": "integer", "default": 5000},
                "full_human_review": {"type": "boolean", "default": False},
                "enable_style_gate": {"type": "boolean", "default": True},
                "enable_t9": {"type": "boolean"},
                "external_consent": {"type": "object"},
            },
        },
    },
    {
        "name": "article_advance_stage",
        "description": "Advance a T0-T9 pipeline state while enforcing role independence, checkpoints, gates, and loop caps.",
        "inputSchema": {
            "type": "object",
            "required": ["state", "target_stage"],
            "properties": {
                "state": {"type": "object"},
                "target_stage": {"type": "string"},
                "actor": {"type": "string", "default": "T0"},
                "evidence": {"type": "object"},
            },
        },
    },
    {
        "name": "article_check_triangulation",
        "description": "Check substantive H2 sections for triangular [L]/[D]/[C]/[S]/[P] evidence coverage and overload.",
        "inputSchema": {
            "type": "object",
            "required": ["markdown_text"],
            "properties": {
                "markdown_text": {"type": "string"},
                "accepted_gaps": {"type": "array", "items": {"type": "string"}},
                "min_literature": {"type": "integer", "default": 3},
            },
        },
    },
    {
        "name": "article_run_m_gates",
        "description": "Run mechanical M-gate checks on markdown prose and optional metadata, returning exit code and findings.",
        "inputSchema": {
            "type": "object",
            "required": ["markdown_text"],
            "properties": {
                "markdown_text": {"type": "string"},
                "genre": {"type": "string", "default": "academic-cn"},
                "metadata": {"type": "object"},
                "target_chars": {"type": "integer"},
            },
        },
    },
    {
        "name": "article_check_anti_ai_style",
        "description": "Evaluate 8-dimension Chinese anti-AI-style gate (G14-A..H) with concept-term exemptions.",
        "inputSchema": {
            "type": "object",
            "required": ["markdown_text"],
            "properties": {
                "markdown_text": {"type": "string"},
                "concept_terms": {"type": "array", "items": {"type": "string"}},
                "has_style_baseline": {"type": "boolean", "default": False},
                "style_baseline_matched": {"type": "boolean"},
                "exempt_intro_conclusion": {"type": "boolean", "default": True},
            },
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments or {}
    if name == "article_select_genre":
        return select_genre_profile(
            genre=args.get("genre"),
            target_chars=int(args.get("target_chars", 5000)),
            entry_track=args.get("entry_track"),
        )
    if name == "article_plan_pipeline":
        return plan_pipeline(
            topic=args["topic"],
            genre=args.get("genre", "academic-cn"),
            target_chars=int(args.get("target_chars", 5000)),
            full_human_review=bool(args.get("full_human_review", False)),
            enable_style_gate=bool(args.get("enable_style_gate", True)),
            enable_t9=args.get("enable_t9"),
            external_consent=args.get("external_consent"),
        )
    if name == "article_advance_stage":
        return advance_stage(
            state=args["state"],
            target_stage=args["target_stage"],
            actor=args.get("actor", "T0"),
            evidence=args.get("evidence"),
        )
    if name == "article_check_triangulation":
        return check_triangulation(
            markdown_text=args["markdown_text"],
            accepted_gaps=args.get("accepted_gaps"),
            min_literature=int(args.get("min_literature", 3)),
        )
    if name == "article_run_m_gates":
        return run_mechanical_gates(
            markdown_text=args["markdown_text"],
            genre=args.get("genre", "academic-cn"),
            metadata=args.get("metadata"),
            target_chars=args.get("target_chars"),
        )
    if name == "article_check_anti_ai_style":
        return check_anti_ai_style(
            markdown_text=args["markdown_text"],
            concept_terms=args.get("concept_terms"),
            has_style_baseline=bool(args.get("has_style_baseline", False)),
            style_baseline_matched=args.get("style_baseline_matched"),
            exempt_intro_conclusion=bool(args.get("exempt_intro_conclusion", True)),
        )
    raise ValueError(f"Unknown tool: {name}")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(description="SuperAI Article Pipeline CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Tool name to execute.")
    parser.add_argument("--args", type=str, default="{}", help="JSON string of tool arguments.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps(TOOL_SPEC, ensure_ascii=False, indent=2))
        return 0
    if ns.tool:
        try:
            payload = json.loads(ns.args)
            if not isinstance(payload, dict):
                raise ValueError("--args must decode to a JSON object")
            result = handle_tool(ns.tool, payload)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
