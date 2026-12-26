"""SuperAI Memory Graph — Pure stdlib constellation & timeline engine.

Maps structured Markdown memory archives (chapters and entries) into a
deterministic constellation graph and daily journals into a chronological
timeline ribbon. Strictly read-only: archive files are never modified.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

PLUGIN_ID = "superai-memory-graph"
PLUGIN_VERSION = "1.0.0"

MAX_ARCHIVE_FILES = 500
MAX_FILE_BYTES = 1_048_576
DEFAULT_MAX_BRIDGES = 250
DEFAULT_RECENCY_HALF_LIFE_DAYS = 90.0

SKIP_DIR_NAMES = frozenset(
    {
        "backup",
        "bak",
        "backups",
        "archive",
        "old",
        "history",
        "attachments",
        "images",
        "media",
        "assets",
        "__pycache__",
        "node_modules",
        ".git",
        "备份",
        "旧版",
        "历史",
        "归档",
        "素材",
        "附件",
        "图片",
    }
)

CHAPTER_NUMERAL_MAP = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

DEFAULT_CHAPTER_LABELS = {
    1: "Core Identity",
    2: "Principles",
    3: "Collaborators",
    4: "Preferences",
    5: "Milestones",
    6: "Projects",
    7: "Decisions",
    8: "Open Questions",
}

LATIN_STOPWORDS = frozenset(
    {
        "this",
        "that",
        "with",
        "from",
        "into",
        "about",
        "their",
        "there",
        "where",
        "which",
        "while",
        "would",
        "could",
        "should",
        "have",
        "been",
        "were",
        "will",
        "your",
        "ours",
        "they",
        "them",
        "then",
        "than",
        "also",
        "just",
        "very",
        "more",
        "some",
        "such",
        "each",
        "only",
        "note",
        "notes",
        "item",
        "chapter",
        "section",
        "journal",
        "daily",
        "memory",
        "card",
        "cards",
        "entry",
        "entries",
        "today",
        "week",
        "month",
        "year",
    }
)

CJK_STOPWORDS = frozenset(
    {
        "我们",
        "你们",
        "他们",
        "自己",
        "可以",
        "需要",
        "因为",
        "所以",
        "但是",
        "如果",
        "已经",
        "还是",
        "这个",
        "那个",
        "一个",
        "一些",
        "没有",
        "不是",
        "就是",
        "进行",
        "相关",
        "关于",
        "以及",
        "然后",
        "或者",
        "什么",
        "怎么",
        "时候",
        "记录",
        "日记",
        "这一章",
    }
)

_FULL_DATE_RE = re.compile(r"(?<!\d)(20\d{2})[-_./年](\d{1,2})[-_./月](\d{1,2})(?:日)?(?!\d)")
_MONTH_DAY_RE = re.compile(r"(?<![\d\-])(\d{1,2})[-_./月](\d{1,2})(?:[日号]|(?![\d]))")
_MONTH_HEADING_RE = re.compile(r"^##\s+(20\d{2})-(\d{2})\s*$", re.MULTILINE)
_DIARY_BULLET_RE = re.compile(r"^-\s*\*\*(\d{2})-(\d{2})([^*]*)\*\*\s*(?:[：:]\s*|\s+\[([^\]]+)\]\s*)(.*)$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_CJK_CHAPTER_RE = re.compile(r"^([一二三四五六七八九十])\s*[、.．｜|·:：\-—]\s*(.*)$")
_NUM_CHAPTER_RE = re.compile(r"^(?:chapter|ch\.?|第)?\s*(\d{1,2})(?:章)?\s*[、.．｜|·:：\-—]\s*(.*)$", re.IGNORECASE)
_SECTION_NUM_RE = re.compile(r"^(\d+\.\d+[a-z]?)\s*(.*)$", re.IGNORECASE)
_BULLET_START_RE = re.compile(r"^\s*(?:[-*]\s+|\*\*\d+[.．]|\d+[.．]\s+)")
_DATE_RANGE_RE = re.compile(r"(?:to|until|through|到|至|[~～—–])\s*(?:20\d{2}[-/.年])?\d{1,2}[-/.月]\d{1,2}", re.IGNORECASE)
_EVENT_LINE_DATE_RE = re.compile(
    r"^(?:[-*]\s*)?(?:\*\*)?(20\d{2})-(\d{1,2})-(\d{1,2})(?:\*\*)?(?=\s|[：:，,、]|$)(.*)$"
)
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_LATIN_TOKEN_RE = re.compile(r"[a-z][a-z0-9_-]{3,}")
_STRIP_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)


SAMPLE_DOCUMENTS: list[dict[str, str]] = [
    {
        "path": "memory_card.md",
        "content": (
            "# Workspace Memory Archive\n\n"
            "## 1 | Core Identity\n"
            "Long-lived architecture assistant focused on calm, verifiable engineering, "
            "deterministic knowledge graphs, and transparent Markdown records. "
            "Prefers concise summaries, explicit citations, and zero-trust local tooling.\n\n"
            "## 2 | Principles\n"
            "- **2026-08-03** Keep memory archives plain UTF-8 Markdown so humans and tools share one source of truth.\n"
            "- **2026-08-14** Recency dims old stars visually instead of deleting historical context or decisions.\n"
            "- **2026-09-02** Never invent dates; prefer single-day explicit event headers over inferred timestamps.\n\n"
            "## 3 | Collaborators\n"
            "- **2026-08-09** Design team prefers minimalist monochrome constellation maps with high contrast typography.\n"
            "- **2026-08-22** Reliability crew tracks quarterly latency budgets and clean-room dependency audits.\n\n"
            "## 4 | Preferences\n"
            "- **2026-08-19** Structured tables for MCP tool contracts and short bilingual documentation.\n"
            "- **2026-09-11** Offline self-contained SVG interfaces with zero external font or script dependencies.\n\n"
            "## 5 | Milestones\n"
            "- **2026-08-28** Completed schema v2 validation spec; linked notes with diary 08-28 review.\n"
            "- **2026-09-18** Shipped timeline ribbon prototype connecting weekly retrospectives and milestone stars.\n"
            "- **2026-10-05** Passed zero-trust static audit on the first pure-stdlib engine release.\n\n"
            "## 6 | Projects\n"
            "- **2026-09-07** Observatory search index: bigram similarity paired with rare shared-term bridges across chapters.\n"
            "- **2026-09-25** Archive exporter supporting JSON snapshots, Markdown digests, and Mermaid diagrams.\n"
            "- **2026-10-12** Constellation layout engine placing chapter sectors around the core anchor star.\n\n"
            "## 7 | Decisions\n"
            "- **2026-09-14** Chose read-only scanning for safety; editing always belongs to the author workflow.\n"
            "- **2026-10-01** Adopted deterministic FNV-1a radial jitter so node coordinates stay stable across reloads.\n\n"
            "## 8 | Open Questions\n"
            "- **2026-10-19** Evaluate semantic vector overlays as an optional layer beyond lexical bigram similarity.\n"
            "- **2026-10-26** Benchmark SVG viewport culling once archives exceed 2,000 stars.\n"
        ),
    },
    {
        "path": "journal/2026-08-28.md",
        "content": (
            "# 2026-08-28\n\n"
            "Finalized the schema v2 manifest contract with the design team and reliability crew. "
            "Confirmed monochrome palette tokens and recorded all validation rules in the milestone chapter.\n"
        ),
    },
    {
        "path": "journal/2026-09-07.md",
        "content": (
            "# 2026-09-07\n\n"
            "Tested rare shared-term bridges on a bilingual Markdown archive. "
            "Bigram similarity caught closely worded entries while rare bridges surfaced cross-chapter links "
            "such as observatory search index and latency budgets.\n"
        ),
    },
    {
        "path": "journal/2026-09-18.md",
        "content": (
            "# 2026-09-18\n\n"
            "Reviewed the timeline ribbon prototype. Clicking a date now highlights every memory card "
            "referencing that day and opens the read-only excerpt drawer without leaving the SVG canvas.\n"
        ),
    },
    {
        "path": "journal/2026-10-05.md",
        "content": (
            "# 2026-10-05\n\n"
            "Zero-trust static audit passed with zero red findings. Confirmed the engine stays strictly "
            "read-only and offline with zero external dependencies.\n"
        ),
    },
    {
        "path": "journal/2026-10-19.md",
        "content": (
            "# 2026-10-19\n\n"
            "Sketched future benchmarks for archives over 2,000 stars and compared deterministic FNV-1a "
            "constellation layout stability across repeated builds. Follow-up from 10-05 audit review.\n"
        ),
    },
]


@dataclass
class StarNode:
    """Single star representing either a memory card entry or a journal day."""

    id: str
    kind: str  # "card" | "diary"
    chapter: int
    chapter_name: str
    title: str
    order: int
    date: str
    event_date: str
    doc: str
    text: str
    x: float = 0.0
    y: float = 0.0
    recency: float = 1.0
    is_anchor: bool = False
    degree: int = 0
    subtitles: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _valid_iso_date(year: int, month: int, day: int) -> str:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


def detect_date(text: str) -> str:
    """Extract an ISO YYYY-MM-DD date or --MM-DD partial date from text."""
    if not text:
        return ""
    match = _FULL_DATE_RE.search(text)
    if match:
        iso = _valid_iso_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if iso:
            return iso
    short = _MONTH_DAY_RE.search(text)
    if short:
        month, day = int(short.group(1)), int(short.group(2))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"--{month:02d}-{day:02d}"
    return ""


def _strip_heading_marks(text: str) -> str:
    return re.sub(r"[*`>]", "", re.sub(r"^#+\s*", "", text or "")).strip()


def _first_title_line(content: str) -> str:
    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        cleaned = _strip_heading_marks(line)
        return cleaned if line.startswith("#") else cleaned[:48]
    return ""


def _detect_event_date(node: StarNode) -> str:
    """Extract a single unambiguous YYYY-MM-DD event date from a card entry."""
    if node.kind != "card":
        return ""
    candidates: set[str] = set()
    for raw in [node.title, *node.text.splitlines()]:
        line = raw.strip()
        if not line:
            continue
        match = _EVENT_LINE_DATE_RE.match(line)
        if not match:
            continue
        trailing = match.group(4) or ""
        if _DATE_RANGE_RE.search(trailing[:36]):
            continue
        iso = _valid_iso_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if iso:
            candidates.add(iso)
    return next(iter(candidates)) if len(candidates) == 1 else ""


def _fnv1a_32(value: str) -> int:
    h = 2166136261
    for byte in value.encode("utf-8"):
        h ^= byte
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def _parse_monthly_diary(content: str, doc_key: str, file_date: str) -> list[StarNode]:
    """Parse monthly journal format: '## YYYY-MM' followed by '- **MM-DD**: ...'."""
    by_day: dict[str, StarNode] = {}
    current_year = file_date[:4] if len(file_date) >= 4 and file_date[:4].isdigit() else ""
    for line in content.splitlines():
        m_head = _MONTH_HEADING_RE.match(line)
        if m_head:
            current_year = m_head.group(1)
            continue
        m_item = _DIARY_BULLET_RE.match(line)
        if not m_item:
            continue
        mm, dd = m_item.group(1), m_item.group(2)
        tag = (m_item.group(3) or m_item.group(4) or "").strip()
        body = (m_item.group(5) or "").strip()
        if current_year:
            iso = _valid_iso_date(int(current_year), int(mm), int(dd))
            key = iso or f"--{mm}-{dd}"
        else:
            key = f"--{mm}-{dd}"
        star = by_day.get(key)
        is_weekday = bool(re.match(r"^(?:周[一二三四五六日天]|Mon|Tue|Wed|Thu|Fri|Sat|Sun)$", tag, re.IGNORECASE))
        if star is None:
            title = f"{mm}-{dd} {tag}".strip() if is_weekday and tag else f"{mm}-{dd}"
            star = StarNode(
                id=f"s:{doc_key}#d{key}",
                kind="diary",
                chapter=0,
                chapter_name="Journal",
                title=title,
                order=0,
                date=key,
                event_date="",
                doc=doc_key,
                text="",
            )
            by_day[key] = star
        if tag and not is_weekday:
            star.subtitles.append(tag)
            if body:
                prefix = "\n\n" if star.text else ""
                star.text += f"{prefix}[{tag}] {body}"
        elif body:
            prefix = "\n\n" if star.text else ""
            star.text += f"{prefix}{body}"
    return sorted(by_day.values(), key=lambda s: s.date)


def _split_card_bullets(stars: list[StarNode], is_diary_file: bool) -> list[StarNode]:
    """Split multi-bullet card sections into individual stars while keeping chapter 1 cohesive."""
    if is_diary_file:
        return stars
    output: list[StarNode] = []
    for star in stars:
        if star.chapter == 1:
            output.append(star)
            continue
        lines = star.text.splitlines()
        starts = [i for i, ln in enumerate(lines) if _BULLET_START_RE.match(ln)]
        if len(starts) < 2:
            output.append(star)
            continue
        intro = "\n".join(lines[: starts[0]]).strip()
        if len(intro) > 60 and not intro.startswith(">"):
            output.append(
                StarNode(
                    id="",
                    kind=star.kind,
                    chapter=star.chapter,
                    chapter_name=star.chapter_name,
                    title=star.title[:36],
                    order=star.order,
                    date=star.date,
                    event_date="",
                    doc=star.doc,
                    text=intro,
                )
            )
        for idx, start in enumerate(starts):
            end = starts[idx + 1] if idx + 1 < len(starts) else len(lines)
            chunk = "\n".join(lines[start:end]).strip()
            if len(chunk) < 8:
                continue
            plain = re.sub(r"^\s*(?:[-*]\s+|\*\*\d+[.．]\s*|\d+[.．]\s+)", "", chunk)
            plain = re.sub(r"[*_`>#]", "", plain)
            plain = re.sub(r"\s+", " ", plain).strip()
            output.append(
                StarNode(
                    id="",
                    kind=star.kind,
                    chapter=star.chapter,
                    chapter_name=star.chapter_name,
                    title=plain[:42] or star.title,
                    order=star.order + idx,
                    date=star.date,
                    event_date="",
                    doc=star.doc,
                    text=chunk,
                )
            )
    return output


def parse_markdown_document(content: str, doc_path: str) -> list[StarNode]:
    """Parse one Markdown document into card or diary StarNodes."""
    normalized = doc_path.replace("\\", "/").lstrip("/")
    stem = Path(normalized).stem
    doc_key = normalized[:-3] if normalized.lower().endswith(".md") else normalized
    file_date = detect_date(stem)
    is_diary_file = bool(re.match(r"^20\d{2}-\d{2}-\d{2}$", file_date))

    if _MONTH_HEADING_RE.search(content) and re.search(r"-\s*\*\*\d{2}-\d{2}[^*]*\*\*\s*(?:[：:]|\[[^\]]+\])", content):
        diary_nodes = _parse_monthly_diary(content, doc_key, file_date)
        if diary_nodes:
            return diary_nodes

    stars: list[StarNode] = []
    chapter = 0
    chapter_name = ""
    current: StarNode | None = None
    is_chapter_container = False
    saw_h1 = False

    def flush() -> None:
        nonlocal current, is_chapter_container
        if current is None:
            return
        current.text = current.text.strip()
        if is_chapter_container:
            is_empty = not current.text
            is_short_intro = current.text.startswith(">") and len(current.text) < 100
            if is_empty or is_short_intro:
                current = None
                is_chapter_container = False
                return
        stars.append(current)
        current = None
        is_chapter_container = False

    for line in content.splitlines():
        h_match = _HEADING_RE.match(line)
        if h_match:
            level = len(h_match.group(1))
            heading = _strip_heading_marks(h_match.group(2))
            if level == 1:
                if not stars and current is None:
                    saw_h1 = True
                continue
            if level in (2, 3, 4):
                flush()
                cjk_ch = _CJK_CHAPTER_RE.match(heading)
                num_ch = _NUM_CHAPTER_RE.match(heading) if not cjk_ch else None
                sec_num = _SECTION_NUM_RE.match(heading) if not (cjk_ch or num_ch) else None
                if cjk_ch:
                    chapter = CHAPTER_NUMERAL_MAP.get(cjk_ch.group(1), chapter)
                    chapter_name = cjk_ch.group(2).strip() or DEFAULT_CHAPTER_LABELS.get(chapter, f"Chapter {chapter}")
                    title = chapter_name
                    is_chapter_container = True
                elif num_ch and level == 2:
                    ch_val = int(num_ch.group(1))
                    if 1 <= ch_val <= 12:
                        chapter = ch_val
                        chapter_name = num_ch.group(2).strip() or DEFAULT_CHAPTER_LABELS.get(chapter, f"Chapter {chapter}")
                        title = chapter_name
                        is_chapter_container = True
                    else:
                        title = heading
                elif sec_num:
                    title = sec_num.group(2).strip() or heading
                else:
                    title = heading
                order_val = 0
                if sec_num:
                    parts = sec_num.group(1).split(".")
                    digits = re.match(r"\d+", parts[1]) if len(parts) > 1 else None
                    order_val = int(digits.group(0)) if digits else 0
                current = StarNode(
                    id="",
                    kind="diary" if is_diary_file else "card",
                    chapter=0 if is_diary_file else chapter,
                    chapter_name="Journal" if is_diary_file else (chapter_name or doc_key),
                    title=title or doc_key,
                    order=order_val,
                    date=file_date if is_diary_file else "",
                    event_date="",
                    doc=doc_key,
                    text="",
                )
                continue
        if current is not None:
            if re.match(r"^\s*这一章讲什么", line):
                continue
            current.text += line + "\n"

    flush()

    if not stars:
        fallback_title = _first_title_line(content) if saw_h1 else stem
        stars.append(
            StarNode(
                id="",
                kind="diary" if is_diary_file else "card",
                chapter=0,
                chapter_name="Journal" if is_diary_file else (Path(doc_key).parent.name or "Archive"),
                title=fallback_title or stem,
                order=0,
                date=file_date if is_diary_file else "",
                event_date="",
                doc=doc_key,
                text=content.strip(),
            )
        )

    expanded = _split_card_bullets(stars, is_diary_file=is_diary_file)
    for idx, star in enumerate(expanded):
        if not star.id:
            star.id = f"s:{doc_key}#{idx}"
        if not star.date and is_diary_file:
            star.date = file_date
        if star.kind == "card" and not star.event_date:
            star.event_date = _detect_event_date(star)
    return expanded


def _bigrams(text: str) -> set[str]:
    clean = _STRIP_PUNCT_RE.sub("", text.lower())
    return {clean[i : i + 2] for i in range(max(0, len(clean) - 1))}


def _extract_rare_terms(text: str) -> set[str]:
    terms: set[str] = set()
    lower = text.lower()
    for match in _LATIN_TOKEN_RE.findall(lower):
        if match not in LATIN_STOPWORDS and len(match) >= 5:
            terms.add(match)
    for run in _CJK_RUN_RE.findall(text):
        if len(run) < 3:
            continue
        for width in (3, 4):
            for i in range(len(run) - width + 1):
                gram = run[i : i + width]
                if gram not in CJK_STOPWORDS:
                    terms.add(gram)
    return terms


def _similarity_score(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    shared = len(a & b)
    if shared < 6:
        return 0.0
    return shared / min(len(a), len(b))


def build_edges(stars: list[StarNode], max_bridges: int = DEFAULT_MAX_BRIDGES) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Construct typed graph edges (chapter, day, ref, similar) and rare shared-term bridges."""
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add_edge(src: str, dst: str, edge_type: str, weight: float = 1.0, label: str = "") -> None:
        if not src or not dst or src == dst:
            return
        a, b = (src, dst) if src < dst else (dst, src)
        key = (a, b, edge_type)
        if key in seen:
            return
        seen.add(key)
        item: dict[str, Any] = {"source": a, "target": b, "type": edge_type, "weight": round(weight, 3)}
        if label:
            item["label"] = label
        edges.append(item)

    # 1. Intra-chapter constellation chains
    by_chapter: dict[int, list[StarNode]] = defaultdict(list)
    for star in stars:
        if star.kind == "card" and star.chapter > 0:
            by_chapter[star.chapter].append(star)
    for members in by_chapter.values():
        members.sort(key=lambda s: (s.order, s.id))
        for i in range(1, len(members)):
            add_edge(members[i - 1].id, members[i].id, "chapter", weight=0.9)

    # 2. Chronological timeline ribbon chain
    diaries = sorted((s for s in stars if s.kind == "diary" and re.match(r"^20\d{2}-", s.date)), key=lambda s: s.date)
    for i in range(1, len(diaries)):
        add_edge(diaries[i - 1].id, diaries[i].id, "day", weight=1.0)

    # 3. Cross-reference links when text cites a journal date (MM-DD)
    diary_by_md = {s.date[5:]: s.id for s in diaries if len(s.date) >= 10}
    for star in stars:
        if not star.text:
            continue
        refs: list[str] = []
        for match in _MONTH_DAY_RE.finditer(star.text):
            md = f"{int(match.group(1)):02d}-{int(match.group(2)):02d}"
            if md not in refs:
                refs.append(md)
        count = 0
        for md in refs:
            target_id = diary_by_md.get(md)
            if target_id and target_id != star.id:
                add_edge(star.id, target_id, "ref", weight=0.85, label=md)
                count += 1
                if count >= 4:
                    break

    # 4. Top-2 bigram similarity links
    eligible = [s for s in stars if len(s.text) >= 24]
    gram_map = {s.id: _bigrams(s.title + " " + s.text) for s in eligible}
    candidates: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for i in range(len(eligible)):
        s1 = eligible[i]
        g1 = gram_map[s1.id]
        for j in range(i + 1, len(eligible)):
            s2 = eligible[j]
            score = _similarity_score(g1, gram_map[s2.id])
            if score >= 0.22:
                candidates[s1.id].append((score, s2.id))
                candidates[s2.id].append((score, s1.id))
    for src_id, ranked in candidates.items():
        ranked.sort(key=lambda pair: (-pair[0], pair[1]))
        for score, dst_id in ranked[:2]:
            add_edge(src_id, dst_id, "similar", weight=score)

    # 5. Rare shared-term bridges across cards and diaries
    term_index: dict[str, list[StarNode]] = defaultdict(list)
    for star in stars:
        terms = _extract_rare_terms(star.title + " " + star.text)
        for term in terms:
            term_index[term].append(star)

    rare_terms = sorted(
        ((term, nodes) for term, nodes in term_index.items() if 2 <= len(nodes) <= 5),
        key=lambda item: (len(item[1]), -len(item[0]), item[0]),
    )
    bridges: list[dict[str, Any]] = []
    bridged_pairs: set[tuple[str, str]] = set()
    for term, nodes in rare_terms:
        for i in range(len(nodes)):
            for j in range(i + 1, len(nodes)):
                a, b = (nodes[i].id, nodes[j].id) if nodes[i].id < nodes[j].id else (nodes[j].id, nodes[i].id)
                if a == b or (a, b) in bridged_pairs:
                    continue
                # Prioritize cross-chapter / cross-kind bridges for discovery value
                if nodes[i].kind == nodes[j].kind and nodes[i].chapter == nodes[j].chapter and nodes[i].chapter > 0:
                    continue
                bridged_pairs.add((a, b))
                bridge_record = {"source": a, "target": b, "term": term, "df": len(nodes)}
                bridges.append(bridge_record)
                add_edge(a, b, "bridge", weight=round(1.0 / len(nodes), 3), label=term)
                if len(bridges) >= max_bridges:
                    return edges, bridges

    return edges, bridges


def _compute_recency(stars: list[StarNode], half_life_days: float = DEFAULT_RECENCY_HALF_LIFE_DAYS) -> None:
    """Assign visual recency score in [0.22, 1.0] without removing old stars."""
    parsed_dates: dict[str, date] = {}
    for star in stars:
        candidate = star.event_date or (star.date if re.match(r"^20\d{2}-\d{2}-\d{2}$", star.date) else "")
        if candidate:
            try:
                parsed_dates[star.id] = date.fromisoformat(candidate)
            except ValueError:
                continue
    if not parsed_dates:
        for star in stars:
            star.recency = 0.85
        return
    latest = max(parsed_dates.values())
    lam = math.log(2.0) / max(1.0, half_life_days)
    for star in stars:
        d = parsed_dates.get(star.id)
        if d is None:
            star.recency = 0.68
        else:
            age_days = max(0, (latest - d).days)
            score = math.exp(-lam * age_days)
            star.recency = round(max(0.22, min(1.0, score)), 3)


def _select_anchor(stars: list[StarNode]) -> StarNode | None:
    for star in stars:
        if star.kind == "card" and star.chapter == 1:
            return star
    for star in stars:
        if star.kind == "card":
            return star
    return stars[0] if stars else None


def compute_constellation_layout(stars: list[StarNode], edges: list[dict[str, Any]]) -> None:
    """Compute deterministic 2D coordinates: radial chapter sectors + timeline ribbon."""
    if not stars:
        return

    degree_map: Counter[str] = Counter()
    for edge in edges:
        degree_map[edge["source"]] += 1
        degree_map[edge["target"]] += 1
    for star in stars:
        star.degree = degree_map[star.id]

    anchor = _select_anchor(stars)
    if anchor is not None:
        anchor.is_anchor = True
        anchor.x = 0.0
        anchor.y = 0.0

    # Arrange non-anchor card nodes into deterministic chapter sectors
    card_groups: dict[int, list[StarNode]] = defaultdict(list)
    for star in stars:
        if star.kind == "card" and not star.is_anchor:
            card_groups[star.chapter].append(star)

    sector_keys = sorted(card_groups.keys())
    num_sectors = max(1, len(sector_keys))
    for s_idx, ch in enumerate(sector_keys):
        members = sorted(card_groups[ch], key=lambda s: (s.order, s.id))
        base_angle = -math.pi / 2 + (2 * math.pi * s_idx) / num_sectors
        span = min(0.68, (2 * math.pi / num_sectors) * 0.72)
        for m_idx, star in enumerate(members):
            seed = _fnv1a_32(star.id)
            jitter_r = ((seed & 0xFF) / 255.0 - 0.5) * 44.0
            jitter_a = (((seed >> 8) & 0xFF) / 255.0 - 0.5) * 0.14
            frac = (m_idx + 0.5) / max(1, len(members)) - 0.5
            angle = base_angle + frac * span + jitter_a
            ring_layer = m_idx // 3
            radius = 155.0 + ring_layer * 78.0 + (m_idx % 3) * 26.0 + jitter_r
            star.x = round(math.cos(angle) * radius, 2)
            star.y = round(math.sin(angle) * radius * 0.78 - 30.0, 2)

    # Arrange diary nodes along a clean chronological timeline ribbon below the constellation
    diaries = sorted((s for s in stars if s.kind == "diary"), key=lambda s: (s.date or "9999", s.id))
    if diaries:
        ribbon_width = min(760.0, max(320.0, (len(diaries) - 1) * 140.0))
        start_x = -ribbon_width / 2.0
        step = ribbon_width / max(1, len(diaries) - 1) if len(diaries) > 1 else 0.0
        for idx, star in enumerate(diaries):
            x = start_x + idx * step if len(diaries) > 1 else 0.0
            arc_offset = math.cos((idx / max(1, len(diaries) - 1) - 0.5) * math.pi) * 18.0 if len(diaries) > 1 else 0.0
            star.x = round(x, 2)
            star.y = round(355.0 + arc_offset, 2)


def _connected_components(stars: list[StarNode], edges: list[dict[str, Any]]) -> list[list[str]]:
    adj: dict[str, set[str]] = {s.id: set() for s in stars}
    for edge in edges:
        if edge["source"] in adj and edge["target"] in adj:
            adj[edge["source"]].add(edge["target"])
            adj[edge["target"]].add(edge["source"])
    visited: set[str] = set()
    components: list[list[str]] = []
    for star in stars:
        if star.id in visited:
            continue
        comp: list[str] = []
        queue: deque[str] = deque([star.id])
        visited.add(star.id)
        while queue:
            cur = queue.popleft()
            comp.append(cur)
            for nxt in sorted(adj[cur]):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        components.append(sorted(comp))
    components.sort(key=lambda c: (-len(c), c[0]))
    return components


def _load_archive_documents(archive_dir: str) -> tuple[list[dict[str, str]], list[str]]:
    """Read Markdown files safely (read-only, bounded depth/count/size)."""
    warnings: list[str] = []
    base = Path(archive_dir).expanduser()
    if not base.exists():
        return [], [f"Archive directory not found: {archive_dir}"]
    if not base.is_dir():
        return [], [f"Archive path is not a directory: {archive_dir}"]

    resolved_base = base.resolve()
    docs: list[dict[str, str]] = []
    stack: list[tuple[Path, int]] = [(resolved_base, 0)]
    while stack and len(docs) < MAX_ARCHIVE_FILES:
        current, depth = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            warnings.append(f"Unreadable directory skipped ({current.name}): {exc}")
            continue
        for entry in entries:
            if len(docs) >= MAX_ARCHIVE_FILES:
                warnings.append(f"Reached max archive file limit ({MAX_ARCHIVE_FILES}).")
                break
            name = entry.name
            if name.startswith("."):
                continue
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if depth < 3 and name.lower() not in SKIP_DIR_NAMES:
                    stack.append((entry, depth + 1))
                continue
            if not entry.is_file() or entry.suffix.lower() not in {".md", ".markdown"}:
                continue
            try:
                resolved_file = entry.resolve()
                resolved_file.relative_to(resolved_base)
                size = resolved_file.stat().st_size
                if size > MAX_FILE_BYTES:
                    warnings.append(f"Skipped oversized file (>1MB): {entry.name}")
                    continue
                content = resolved_file.read_text(encoding="utf-8", errors="replace")
            except (OSError, ValueError) as exc:
                warnings.append(f"Skipped unreadable file ({entry.name}): {exc}")
                continue
            rel = resolved_file.relative_to(resolved_base).as_posix()
            docs.append({"path": rel, "content": content})
    docs.sort(key=lambda d: d["path"])
    return docs, warnings


def _resolve_documents(
    archive_dir: str | None = None,
    documents: list[dict[str, str]] | None = None,
    use_sample: bool = False,
) -> tuple[list[dict[str, str]], str, list[str]]:
    if documents is not None:
        cleaned = [
            {"path": str(item.get("path") or f"doc_{i}.md"), "content": str(item.get("content") or "")}
            for i, item in enumerate(documents)
            if isinstance(item, dict)
        ]
        return cleaned, "inline", []
    if archive_dir:
        docs, warnings = _load_archive_documents(archive_dir)
        return docs, "archive", warnings
    if use_sample or (archive_dir is None and documents is None):
        return SAMPLE_DOCUMENTS, "sample", []
    return [], "empty", []


def build_graph(
    archive_dir: str | None = None,
    documents: list[dict[str, str]] | None = None,
    use_sample: bool = False,
    max_bridges: int = DEFAULT_MAX_BRIDGES,
    half_life_days: float = DEFAULT_RECENCY_HALF_LIFE_DAYS,
) -> dict[str, Any]:
    """Build the full constellation and timeline ribbon graph payload."""
    docs, source_mode, warnings = _resolve_documents(archive_dir=archive_dir, documents=documents, use_sample=use_sample)
    stars: list[StarNode] = []
    for doc in docs:
        stars.extend(parse_markdown_document(doc["content"], doc["path"]))

    # Ensure unique IDs even if two files share stem patterns
    used_ids: set[str] = set()
    for idx, star in enumerate(stars):
        if not star.id or star.id in used_ids:
            star.id = f"{star.id or 'star'}-{idx}"
        used_ids.add(star.id)

    edges, bridges = build_edges(stars, max_bridges=max(0, min(1000, int(max_bridges))))
    _compute_recency(stars, half_life_days=half_life_days)
    compute_constellation_layout(stars, edges)

    diaries = sorted((s for s in stars if s.kind == "diary" and s.date), key=lambda s: s.date)
    edge_counts = Counter(e["type"] for e in edges)
    chapter_map: dict[int, dict[str, Any]] = {}
    for star in stars:
        if star.kind != "card":
            continue
        bucket = chapter_map.setdefault(
            star.chapter,
            {
                "chapter": star.chapter,
                "name": star.chapter_name or DEFAULT_CHAPTER_LABELS.get(star.chapter, "Archive"),
                "count": 0,
            },
        )
        bucket["count"] += 1

    components = _connected_components(stars, edges)
    digest_basis = json.dumps([s.id for s in stars] + [f"{e['source']}>{e['target']}:{e['type']}" for e in edges], ensure_ascii=False)
    graph_hash = hashlib.sha256(digest_basis.encode("utf-8")).hexdigest()[:12]

    return {
        "plugin": PLUGIN_ID,
        "version": PLUGIN_VERSION,
        "source_mode": source_mode,
        "graph_hash": graph_hash,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "read_only": True,
        "warnings": warnings,
        "stars": [s.to_dict() for s in stars],
        "edges": edges,
        "bridges": bridges,
        "chapters": [chapter_map[k] for k in sorted(chapter_map.keys())],
        "stats": {
            "files": len(docs),
            "stars": len(stars),
            "cards": sum(1 for s in stars if s.kind == "card"),
            "journals": len(diaries),
            "edges": len(edges),
            "bridges": len(bridges),
            "components": len(components),
            "edge_counts": dict(edge_counts),
            "first_date": diaries[0].date if diaries else "",
            "last_date": diaries[-1].date if diaries else "",
        },
    }


def _excerpt(text: str, query: str = "", radius: int = 90) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if not compact:
        return ""
    if not query:
        return compact[: radius * 2] + ("..." if len(compact) > radius * 2 else "")
    idx = compact.lower().find(query.lower())
    if idx < 0:
        return compact[: radius * 2] + ("..." if len(compact) > radius * 2 else "")
    start = max(0, idx - radius)
    end = min(len(compact), idx + len(query) + radius)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(compact) else ""
    return f"{prefix}{compact[start:end]}{suffix}"


def search_graph(
    query: str,
    limit: int = 12,
    archive_dir: str | None = None,
    documents: list[dict[str, str]] | None = None,
    use_sample: bool = False,
) -> dict[str, Any]:
    """Full-text keyword search across all stars with relevance ranking and excerpts."""
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return {"ok": False, "error": "Query must be a non-empty string.", "results": []}

    graph = build_graph(archive_dir=archive_dir, documents=documents, use_sample=use_sample)
    tokens = [tok.lower() for tok in re.split(r"\s+", cleaned_query) if tok]
    q_lower = cleaned_query.lower()
    hits: list[dict[str, Any]] = []

    for star in graph["stars"]:
        title_l = star["title"].lower()
        text_l = star["text"].lower()
        score = 0
        if q_lower in title_l:
            score += 6
        if q_lower in text_l:
            score += text_l.count(q_lower) * 2
        for tok in tokens:
            if tok in title_l:
                score += 3
            if tok in text_l:
                score += 1
        if score <= 0:
            continue
        hits.append(
            {
                "id": star["id"],
                "kind": star["kind"],
                "chapter": star["chapter"],
                "chapter_name": star["chapter_name"],
                "title": star["title"],
                "date": star["event_date"] or star["date"],
                "doc": star["doc"],
                "score": score,
                "degree": star["degree"],
                "recency": star["recency"],
                "excerpt": _excerpt(star["text"], cleaned_query),
            }
        )

    hits.sort(key=lambda item: (-item["score"], -item["recency"], item["id"]))
    capped = hits[: max(1, min(100, int(limit)))]
    return {
        "ok": True,
        "query": cleaned_query,
        "total_hits": len(hits),
        "returned": len(capped),
        "results": capped,
    }


def summarize_timeline(
    start_date: str = "",
    end_date: str = "",
    exact_date: str = "",
    archive_dir: str | None = None,
    documents: list[dict[str, str]] | None = None,
    use_sample: bool = False,
) -> dict[str, Any]:
    """Return the chronological timeline ribbon grouped by month and cross-referenced cards."""
    graph = build_graph(archive_dir=archive_dir, documents=documents, use_sample=use_sample)
    stars_by_id = {s["id"]: s for s in graph["stars"]}

    ref_cards: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in graph["edges"]:
        if edge["type"] != "ref":
            continue
        src = stars_by_id.get(edge["source"])
        dst = stars_by_id.get(edge["target"])
        if not src or not dst:
            continue
        if src["kind"] == "diary" and dst["kind"] == "card":
            ref_cards[src["id"]].append({"id": dst["id"], "title": dst["title"], "chapter": dst["chapter"]})
        elif dst["kind"] == "diary" and src["kind"] == "card":
            ref_cards[dst["id"]].append({"id": src["id"], "title": src["title"], "chapter": src["chapter"]})

    diaries = sorted((s for s in graph["stars"] if s["kind"] == "diary" and s["date"]), key=lambda s: s["date"])
    if exact_date:
        exact = exact_date.strip()
        diaries = [s for s in diaries if s["date"] == exact or s["date"].endswith(exact)]
    else:
        if start_date:
            diaries = [s for s in diaries if s["date"] >= start_date.strip()]
        if end_date:
            diaries = [s for s in diaries if s["date"] <= end_date.strip()]

    months: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for day in diaries:
        month_key = day["date"][:7] if len(day["date"]) >= 7 and day["date"][0].isdigit() else "undated"
        months[month_key].append(
            {
                "id": day["id"],
                "date": day["date"],
                "title": day["title"],
                "doc": day["doc"],
                "recency": day["recency"],
                "excerpt": _excerpt(day["text"], radius=110),
                "referenced_by_cards": ref_cards.get(day["id"], []),
            }
        )

    return {
        "ok": True,
        "count": len(diaries),
        "first_date": graph["stats"]["first_date"],
        "last_date": graph["stats"]["last_date"],
        "months": [{"month": m, "days": months[m]} for m in sorted(months.keys())],
    }


def inspect_star(
    star_id: str,
    archive_dir: str | None = None,
    documents: list[dict[str, str]] | None = None,
    use_sample: bool = False,
) -> dict[str, Any]:
    """Inspect a single star by exact ID or title match with all linked neighbors."""
    target_key = (star_id or "").strip()
    if not target_key:
        return {"ok": False, "error": "star_id must be a non-empty string."}

    graph = build_graph(archive_dir=archive_dir, documents=documents, use_sample=use_sample)
    stars_by_id = {s["id"]: s for s in graph["stars"]}
    found = stars_by_id.get(target_key)
    if found is None:
        key_l = target_key.lower()
        found = next((s for s in graph["stars"] if key_l in s["title"].lower() or key_l in s["id"].lower()), None)
    if found is None:
        return {"ok": False, "error": f"Star not found: {target_key}"}

    neighbors: list[dict[str, Any]] = []
    for edge in graph["edges"]:
        if edge["source"] == found["id"]:
            other = stars_by_id.get(edge["target"])
        elif edge["target"] == found["id"]:
            other = stars_by_id.get(edge["source"])
        else:
            continue
        if other is None:
            continue
        neighbors.append(
            {
                "id": other["id"],
                "title": other["title"],
                "kind": other["kind"],
                "chapter": other["chapter"],
                "date": other["event_date"] or other["date"],
                "edge_type": edge["type"],
                "weight": edge["weight"],
                "label": edge.get("label", ""),
            }
        )
    neighbors.sort(key=lambda n: (n["edge_type"], -n["weight"], n["id"]))

    return {
        "ok": True,
        "star": found,
        "neighbor_count": len(neighbors),
        "neighbors": neighbors,
    }


def summarize_clusters(
    top_hubs: int = 8,
    archive_dir: str | None = None,
    documents: list[dict[str, str]] | None = None,
    use_sample: bool = False,
) -> dict[str, Any]:
    """Summarize chapter constellations, connected components, rare bridges, and hub stars."""
    graph = build_graph(archive_dir=archive_dir, documents=documents, use_sample=use_sample)
    star_objs = [
        StarNode(
            id=s["id"],
            kind=s["kind"],
            chapter=s["chapter"],
            chapter_name=s["chapter_name"],
            title=s["title"],
            order=s["order"],
            date=s["date"],
            event_date=s["event_date"],
            doc=s["doc"],
            text=s["text"],
            x=s["x"],
            y=s["y"],
            recency=s["recency"],
            is_anchor=s["is_anchor"],
            degree=s["degree"],
            subtitles=s["subtitles"],
        )
        for s in graph["stars"]
    ]
    components = _connected_components(star_objs, graph["edges"])
    isolated = [comp[0] for comp in components if len(comp) == 1]
    hubs = sorted(graph["stars"], key=lambda s: (-s["degree"], -s["recency"], s["id"]))[: max(1, min(50, int(top_hubs)))]
    return {
        "ok": True,
        "clusters": graph["chapters"],
        "component_count": len(components),
        "largest_component_size": len(components[0]) if components else 0,
        "isolated_stars": isolated,
        "top_hubs": [
            {
                "id": h["id"],
                "title": h["title"],
                "kind": h["kind"],
                "chapter": h["chapter"],
                "degree": h["degree"],
                "is_anchor": h["is_anchor"],
            }
            for h in hubs
        ],
        "bridge_count": len(graph["bridges"]),
        "sample_bridges": graph["bridges"][:15],
    }


def export_graph(
    fmt: str = "markdown",
    archive_dir: str | None = None,
    documents: list[dict[str, str]] | None = None,
    use_sample: bool = False,
) -> dict[str, Any]:
    """Export the memory graph as JSON, Markdown digest, or Mermaid graph syntax."""
    graph = build_graph(archive_dir=archive_dir, documents=documents, use_sample=use_sample)
    norm_fmt = (fmt or "markdown").strip().lower()

    if norm_fmt == "json":
        return {"ok": True, "format": "json", "content": json.dumps(graph, ensure_ascii=False, indent=2)}

    if norm_fmt == "mermaid":
        lines = ["flowchart LR"]
        id_map = {s["id"]: f"N{idx}" for idx, s in enumerate(graph["stars"])}
        for s in graph["stars"]:
            safe_title = s["title"].replace('"', "'").replace("\n", " ")[:32]
            node_id = id_map[s["id"]]
            lines.append(f'    {node_id}["{safe_title}"]')
        for e in graph["edges"][:80]:
            src = id_map.get(e["source"])
            dst = id_map.get(e["target"])
            if src and dst:
                lines.append(f'    {src} -->|"{e["type"]}"| {dst}')
        return {"ok": True, "format": "mermaid", "content": "\n".join(lines)}

    if norm_fmt == "markdown":
        stats = graph["stats"]
        lines = [
            f"# SuperAI Memory Graph Digest ({graph['graph_hash']})",
            "",
            f"- Stars: **{stats['stars']}** ({stats['cards']} cards, {stats['journals']} journals)",
            f"- Links: **{stats['edges']}** ({stats['bridges']} rare-term bridges)",
            f"- Timeline: `{stats['first_date'] or 'n/a'}` -> `{stats['last_date'] or 'n/a'}`",
            "",
            "## Chapter Constellations",
            "",
        ]
        for ch in graph["chapters"]:
            lines.append(f"- **Ch {ch['chapter']} · {ch['name']}**: {ch['count']} stars")
        if graph["bridges"]:
            lines.extend(["", "## Rare Shared-Term Bridges", ""])
            for br in graph["bridges"][:12]:
                lines.append(f"- `{br['term']}` ({br['df']} stars): `{br['source']}` <-> `{br['target']}`")
        return {"ok": True, "format": "markdown", "content": "\n".join(lines)}

    return {"ok": False, "error": f"Unsupported export format: {fmt}. Use json, markdown, or mermaid."}


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "graph_build",
        "description": "Parse a read-only Markdown memory archive (or inline/sample docs) into a constellation graph and timeline ribbon.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "archive_dir": {"type": "string", "description": "Optional path to a read-only Markdown archive directory."},
                "documents": {
                    "type": "array",
                    "description": "Optional inline list of {path, content} Markdown documents.",
                    "items": {"type": "object"},
                },
                "use_sample": {"type": "boolean", "description": "Use the built-in demonstration memory archive."},
                "max_bridges": {"type": "integer", "description": "Maximum rare shared-term bridges to generate (0-1000)."},
                "half_life_days": {"type": "number", "description": "Visual recency half-life in days."},
            },
        },
    },
    {
        "name": "graph_search",
        "description": "Full-text keyword search across memory cards and journal entries with ranked excerpts.",
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "description": "Search keyword or phrase."},
                "limit": {"type": "integer", "description": "Maximum hits to return (default 12)."},
                "archive_dir": {"type": "string"},
                "documents": {"type": "array", "items": {"type": "object"}},
                "use_sample": {"type": "boolean"},
            },
        },
    },
    {
        "name": "graph_timeline",
        "description": "Return the chronological timeline ribbon grouped by month with cross-referenced memory cards.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "exact_date": {"type": "string", "description": "Exact YYYY-MM-DD or MM-DD date filter."},
                "start_date": {"type": "string", "description": "Inclusive start ISO date YYYY-MM-DD."},
                "end_date": {"type": "string", "description": "Inclusive end ISO date YYYY-MM-DD."},
                "archive_dir": {"type": "string"},
                "documents": {"type": "array", "items": {"type": "object"}},
                "use_sample": {"type": "boolean"},
            },
        },
    },
    {
        "name": "graph_inspect",
        "description": "Inspect one star node by ID or title substring, including full excerpt and typed neighbor links.",
        "inputSchema": {
            "type": "object",
            "required": ["star_id"],
            "properties": {
                "star_id": {"type": "string", "description": "Exact star ID or partial title."},
                "archive_dir": {"type": "string"},
                "documents": {"type": "array", "items": {"type": "object"}},
                "use_sample": {"type": "boolean"},
            },
        },
    },
    {
        "name": "graph_clusters",
        "description": "Analyze chapter constellations, connected components, isolated stars, bridges, and hub nodes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "top_hubs": {"type": "integer", "description": "Number of highest-degree hub stars to return."},
                "archive_dir": {"type": "string"},
                "documents": {"type": "array", "items": {"type": "object"}},
                "use_sample": {"type": "boolean"},
            },
        },
    },
    {
        "name": "graph_export",
        "description": "Export the memory constellation graph as JSON, Markdown digest, or Mermaid flowchart syntax.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["json", "markdown", "mermaid"]},
                "archive_dir": {"type": "string"},
                "documents": {"type": "array", "items": {"type": "object"}},
                "use_sample": {"type": "boolean"},
            },
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool invocation by name."""
    args = arguments if isinstance(arguments, dict) else {}
    common = {
        "archive_dir": args.get("archive_dir"),
        "documents": args.get("documents"),
        "use_sample": bool(args.get("use_sample", False)),
    }
    if name == "graph_build":
        return build_graph(
            max_bridges=int(args.get("max_bridges", DEFAULT_MAX_BRIDGES)),
            half_life_days=float(args.get("half_life_days", DEFAULT_RECENCY_HALF_LIFE_DAYS)),
            **common,
        )
    if name == "graph_search":
        return search_graph(
            query=str(args.get("query", "")),
            limit=int(args.get("limit", 12)),
            **common,
        )
    if name == "graph_timeline":
        return summarize_timeline(
            start_date=str(args.get("start_date", "")),
            end_date=str(args.get("end_date", "")),
            exact_date=str(args.get("exact_date", "")),
            **common,
        )
    if name == "graph_inspect":
        return inspect_star(star_id=str(args.get("star_id", "")), **common)
    if name == "graph_clusters":
        return summarize_clusters(top_hubs=int(args.get("top_hubs", 8)), **common)
    if name == "graph_export":
        return export_graph(fmt=str(args.get("format", "markdown")), **common)
    return {"ok": False, "error": f"Unknown tool: {name}", "available_tools": [t["name"] for t in TOOL_SPEC]}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Memory Graph CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP tool specifications as JSON.")
    parser.add_argument("--tool", type=str, help="Invoke a named tool.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of tool arguments.")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin": PLUGIN_ID, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0

    if parsed.tool:
        try:
            payload = json.loads(parsed.args or "{}")
            if not isinstance(payload, dict):
                raise ValueError("--args must decode to a JSON object.")
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 2
        result = handle_tool(parsed.tool, payload)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok", True) else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
