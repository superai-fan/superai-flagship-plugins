"""Pure-stdlib SuperAI Plugin Market engine (23-category catalog, SemVer & lifecycle).

Clean-room Python 3.12 implementation providing:
- Full 23 official Chinese marketplace category index.
- Bilingual plugin discovery, filtering, and intent-tag search.
- SemVer 2.0.0 parsing, comparison, channel set resolution, and forwards-only update checks.
- Host-contract compatibility range evaluation with directional verdicts.
- Transactional install / update / uninstall / enable / disable state machine with dry-run plans.
- Named plugin group management with single-active-theme exclusivity.
- MCP-style TOOL_SPEC, handle_tool(name, arguments), and CLI main(argv).
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLUGIN_ID = "superai-plugin-market"
PLUGIN_VERSION = "1.0.0"
DEFAULT_HOST_VERSION = "1.0.0"
DEFAULT_HOMEPAGE = "https://superai.fan/plugins/superai-plugin-market"
THEME_CATEGORY = "主题与外观"

EXECUTION_MODES: tuple[str, ...] = ("cloud_mcp", "local_bridge", "hybrid", "skill_md")
CHANNELS: tuple[str, ...] = ("stable", "beta", "dev")
CHANNEL_SETS: dict[str, tuple[str, ...]] = {
    "stable": ("latest",),
    "beta": ("latest", "beta"),
    "dev": ("latest", "beta", "dev"),
}
LIFECYCLE_ACTIONS: tuple[str, ...] = ("install", "update", "uninstall", "enable", "disable")
SORT_KEYS: tuple[str, ...] = ("stars", "downloads", "updated", "name")

OFFICIAL_CATEGORIES: tuple[str, ...] = (
    "安全与权限",
    "插件市场与管理",
    "工具与能力",
    "工作流与自动化",
    "会话与消息",
    "记忆",
    "技能包",
    "开发与运行时",
    "浏览器与网页",
    "模型与账号接入",
    "身份与通信",
    "视觉与多模态",
    "通知与集成",
    "文档与渲染",
    "用量与计费",
    "娱乐",
    "语音与音频",
    "远程与移动端",
    "主题与外观",
    "AGI 架构探索",
    "Git 与代码评审",
    "UI 增强",
    "WSL 与 Windows 互操作",
)

CATEGORY_ENGLISH: dict[str, str] = {
    "安全与权限": "Security & Permissions",
    "插件市场与管理": "Marketplace & Management",
    "工具与能力": "Tools & Capabilities",
    "工作流与自动化": "Workflow & Automation",
    "会话与消息": "Sessions & Messaging",
    "记忆": "Memory",
    "技能包": "Skill Packs",
    "开发与运行时": "Dev & Runtime",
    "浏览器与网页": "Browser & Web",
    "模型与账号接入": "Models & Accounts",
    "身份与通信": "Identity & Comms",
    "视觉与多模态": "Vision & Multimodal",
    "通知与集成": "Notifications & Integrations",
    "文档与渲染": "Docs & Rendering",
    "用量与计费": "Usage & Billing",
    "娱乐": "Entertainment",
    "语音与音频": "Voice & Audio",
    "远程与移动端": "Remote & Mobile",
    "主题与外观": "Themes & Appearance",
    "AGI 架构探索": "AGI Architecture",
    "Git 与代码评审": "Git & Code Review",
    "UI 增强": "UI Enhancements",
    "WSL 与 Windows 互操作": "WSL & Windows Interop",
}

_SEMVER_RE = re.compile(
    r"^(?P<major>0|[1-9][0-9]*)\.(?P<minor>0|[1-9][0-9]*)\.(?P<patch>0|[1-9][0-9]*)"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+(?P<build>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_COMP_RE = re.compile(r"^(>=|<=|>|<|=|\^|~)?\s*(.+)$")


def _entry(
    pid: str,
    name_en: str,
    name_zh: str,
    category: str,
    mode: str,
    version: str,
    latest: str,
    summary_en: str,
    summary_zh: str,
    tags: list[str],
    *,
    host_range: str = ">=0.8.0 <3.0.0",
    beta: str | None = None,
    dev: str | None = None,
    installed: bool = False,
    enabled: bool = False,
    stars: int = 120,
    downloads: int = 1800,
    updated_at: str = "2026-12-20",
    capabilities: list[str] | None = None,
    dependencies: list[str] | None = None,
    conflicts_with: list[str] | None = None,
    protected: bool = False,
) -> dict[str, Any]:
    channels: dict[str, str] = {"latest": latest}
    if beta:
        channels["beta"] = beta
    if dev:
        channels["dev"] = dev
    return {
        "id": pid,
        "slug": pid,
        "name_en": name_en,
        "name_zh": name_zh,
        "version": version,
        "latest_version": latest,
        "channel_versions": channels,
        "category": category,
        "execution_mode": mode,
        "compat": ["superai", "mcp", "dsh"],
        "license": "MIT",
        "intent_tags": tags,
        "summary_en": summary_en,
        "summary_zh": summary_zh,
        "homepage": f"https://superai.fan/plugins/{pid}",
        "host_range": host_range,
        "zero_trust_verified": True,
        "capabilities": capabilities if capabilities is not None else ["read-state"],
        "dependencies": dependencies if dependencies is not None else [],
        "conflicts_with": conflicts_with if conflicts_with is not None else [],
        "installed": installed,
        "enabled": enabled if installed else False,
        "protected": protected,
        "stars": stars,
        "downloads_30d": downloads,
        "updated_at": updated_at,
    }


BUILTIN_CATALOG: tuple[dict[str, Any], ...] = (
    _entry("superai-zero-trust-guard", "Zero-Trust Guard", "零信任守卫", "安全与权限", "local_bridge", "1.0.0", "1.1.0",
           "Static policy gate and permission boundary verifier for plugin manifests.", "插件清单静态策略门禁与权限边界校验。",
           ["security", "安全", "policy", "zero-trust", "零信任"], installed=True, enabled=True, stars=420, downloads=9100, updated_at="2026-12-25"),
    _entry("superai-plugin-market", "SuperAI Plugin Market", "SuperAI 插件市场", "插件市场与管理", "hybrid", "1.0.0", "1.0.0",
           "Visual 23-category plugin marketplace with SemVer updates and dry-run lifecycle engine.", "覆盖 23 大分类的可视化插件市场与演练装卸引擎。",
           ["marketplace", "插件市场", "semver", "更新", "管理"], beta="1.1.0-beta.2", dev="1.2.0-dev.1",
           installed=True, enabled=True, protected=True, stars=680, downloads=15400, updated_at="2026-12-26"),
    _entry("superai-media-toolkit", "Media Toolkit", "多媒体工具箱", "工具与能力", "local_bridge", "1.2.0", "1.3.1",
           "Structured media inspection, transcoding plans, and frame extraction helpers.", "媒体元数据检查、转码计划与抽帧辅助工具。",
           ["media", "工具", "video", "audio", "transcode"], installed=True, enabled=True, stars=310, downloads=6200, updated_at="2026-12-22"),
    _entry("superai-flow-orchestrator", "Flow Orchestrator", "工作流编排器", "工作流与自动化", "hybrid", "2.0.0", "2.0.0",
           "Deterministic multi-step workflow graph runner with dry-run checkpoints.", "支持演练检查点的确定性多步工作流编排引擎。",
           ["workflow", "工作流", "automation", "自动化", "pipeline"], host_range=">=1.0.0 <3.0.0", stars=510, downloads=11200, updated_at="2026-12-24"),
    _entry("superai-story-pipeline", "Story Pipeline", "剧作流水线", "工作流与自动化", "cloud_mcp", "0.9.2", "1.0.0",
           "Multi-stage script outlining, scene continuity checks, and storyboard exports.", "分阶段剧本大纲、场次连贯性检查与分镜导出。",
           ["story", "剧作", "pipeline", "creative", "工作流"], host_range="^0.9.0", stars=190, downloads=2900, updated_at="2026-12-18"),
    _entry("superai-session-compass", "Session Compass", "会话罗盘", "会话与消息", "hybrid", "1.0.0", "1.2.0",
           "Long-context window compression, topic threading, and conversation indexing.", "长上下文窗口压缩、主题线索整理与会话索引。",
           ["session", "会话", "context", "消息", "threading"], installed=True, enabled=True, stars=395, downloads=8700, updated_at="2026-12-23"),
    _entry("superai-cognitive-memory", "Cognitive Memory", "认知记忆图谱", "记忆", "hybrid", "1.0.0", "1.0.0",
           "Long-term cognitive graph nodes, reflective edges, and knowledge flywheel.", "长期认知图谱节点、反思边与知识飞轮引擎。",
           ["memory", "记忆", "knowledge-graph", "reflection", "认知"], installed=True, enabled=True, stars=590, downloads=13100, updated_at="2026-12-26"),
    _entry("superai-layered-memory", "Layered Memory", "分层上下文记忆", "记忆", "hybrid", "1.0.0", "1.1.0-beta.1",
           "Composable context views spanning working, episodic, semantic, and procedural layers.", "支持工作/情景/语义/程序四层的可组合上下文视图。",
           ["memory", "记忆", "layered", "context-view", "skill"], beta="1.1.0-beta.1", stars=460, downloads=9800, updated_at="2026-12-25"),
    _entry("superai-skill-atlas", "Skill Atlas", "技能图鉴", "技能包", "skill_md", "1.0.0", "1.0.1",
           "Curated declarative Markdown skill packs with intent routing metadata.", "附带意图路由元数据的声明式 Markdown 技能包集合。",
           ["skill", "技能包", "markdown", "prompt", "routing"], stars=275, downloads=5600, updated_at="2026-12-21"),
    _entry("superai-runtime-doctor", "Runtime Doctor", "运行时诊断", "开发与运行时", "local_bridge", "1.4.0", "1.5.0",
           "Dependency graph checks, loader conflict detection, and safe recovery hints.", "依赖图检查、加载冲突检测与安全恢复建议。",
           ["runtime", "运行时", "diagnostics", "诊断", "dev"], host_range=">=1.0.0 <2.0.0", stars=340, downloads=7300, updated_at="2026-12-22"),
    _entry("superai-web-inspector", "Web Inspector", "网页巡检器", "浏览器与网页", "cloud_mcp", "1.1.0", "1.1.0",
           "Structured DOM snapshots, accessibility tree summaries, and page diffs.", "结构化页面快照、无障碍树摘要与变更对比。",
           ["browser", "浏览器", "web", "网页", "snapshot"], stars=290, downloads=6100, updated_at="2026-12-19"),
    _entry("superai-model-router", "Model Router", "模型路由网关", "模型与账号接入", "cloud_mcp", "1.3.0", "1.4.2",
           "Policy-driven model selection, latency budgets, and quota-aware fallback rules.", "策略驱动的模型选择、延迟预算与配额回退规则。",
           ["models", "模型", "routing", "accounts", "账号"], installed=True, enabled=True, stars=540, downloads=12300, updated_at="2026-12-25"),
    _entry("superai-identity-relay", "Identity Relay", "身份通信中继", "身份与通信", "hybrid", "1.0.0", "1.0.0",
           "Signed agent identity envelopes and topic-scoped message routing.", "签名智能体身份信封与主题域消息路由。",
           ["identity", "身份", "comms", "通信", "routing"], stars=165, downloads=2400, updated_at="2026-12-17"),
    _entry("superai-vision-lens", "Vision Lens", "视觉解析透镜", "视觉与多模态", "cloud_mcp", "1.5.0", "1.6.0",
           "Layout extraction, OCR block structuring, and diagram semantics reporting.", "版面提取、OCR 块结构化与图表语义报告。",
           ["vision", "视觉", "multimodal", "多模态", "ocr"], stars=480, downloads=10600, updated_at="2026-12-24"),
    _entry("superai-notify-hub", "Notify Hub", "通知集成中心", "通知与集成", "cloud_mcp", "1.0.0", "1.1.0",
           "Rule-based event digests, quiet hours, and multi-channel delivery templates.", "规则化事件摘要、免打扰时段与多渠道投递模板。",
           ["notify", "通知", "integration", "集成", "digest"], stars=230, downloads=4100, updated_at="2026-12-20"),
    _entry("superai-doc-renderer", "Doc Renderer", "文档渲染工坊", "文档与渲染", "local_bridge", "1.2.1", "1.2.1",
           "Clean Markdown, slide deck, and structured report rendering pipelines.", "清晰的 Markdown、演示文稿与结构化报告渲染。",
           ["docs", "文档", "render", "渲染", "markdown"], stars=305, downloads=6700, updated_at="2026-12-21"),
    _entry("superai-usage-ledger", "Usage Ledger", "用量账本", "用量与计费", "hybrid", "1.0.0", "1.2.0",
           "Token accounting, budget alerts, and per-plugin cost attribution reports.", "Token 核算、预算告警与按插件成本归因报表。",
           ["usage", "用量", "billing", "计费", "budget"], installed=True, enabled=False, stars=360, downloads=7900, updated_at="2026-12-23"),
    _entry("superai-arcade-mini", "Arcade Mini", "轻量游乐场", "娱乐", "skill_md", "0.8.0", "0.8.1",
           "Text puzzles, logic riddles, and interactive break-time challenges.", "文字谜题、逻辑推理与轻松互动小游戏。",
           ["entertainment", "娱乐", "puzzle", "game", "休息"], stars=145, downloads=2100, updated_at="2026-12-15"),
    _entry("superai-voice-studio", "Voice Studio", "语音工作台", "语音与音频", "hybrid", "1.1.0", "1.1.0",
           "Transcript alignment, speaker diarization schemas, and audio QA metrics.", "转写对齐、说话人分段模式与音频质检指标。",
           ["voice", "语音", "audio", "音频", "transcript"], stars=265, downloads=4800, updated_at="2026-12-22"),
    _entry("superai-mobile-bridge", "Mobile Bridge", "远程移动桥接", "远程与移动端", "hybrid", "1.0.0", "1.0.2",
           "Approval-gated mobile status cards and compact remote command summaries.", "需审批的移动端状态卡片与精简远程指令摘要。",
           ["remote", "远程", "mobile", "移动端", "status"], host_range=">=1.0.0 <2.0.0", stars=220, downloads=3900, updated_at="2026-12-20"),
    _entry("superai-theme-mono", "Mono Daylight Theme", "极简黑白主题", "主题与外观", "hybrid", "1.0.0", "1.0.0",
           "High-contrast minimalist black-and-white surface theme with crisp green metrics.", "高对比极简黑白表面主题与翠绿指标强调色。",
           ["theme", "主题", "appearance", "外观", "minimal"], installed=True, enabled=True, conflicts_with=["superai-theme-slate"], stars=410, downloads=9300, updated_at="2026-12-24"),
    _entry("superai-theme-slate", "Slate Night Theme", "深岩夜幕主题", "主题与外观", "hybrid", "1.0.0", "1.1.0",
           "Low-glare charcoal surface preset tuned for extended code review sessions.", "适合长时间代码评审的低眩光深岩护眼主题。",
           ["theme", "主题", "dark", "外观", "slate"], conflicts_with=["superai-theme-mono"], stars=330, downloads=7100, updated_at="2026-12-23"),
    _entry("superai-agi-sandbox", "AGI Planner Lab", "AGI 规划实验室", "AGI 架构探索", "cloud_mcp", "0.9.0", "1.0.0",
           "Experimental hierarchical planning trees, reflection loops, and critique graphs.", "实验性分层规划树、反思循环与评审图谱。",
           ["agi", "架构", "planning", "reflection", "探索"], host_range=">=1.0.0", stars=445, downloads=8200, updated_at="2026-12-24"),
    _entry("superai-git-reviewer", "Git Code Reviewer", "Git 代码评审官", "Git 与代码评审", "local_bridge", "1.3.0", "1.3.0",
           "Diff risk triage, review checklist templates, and commit hygiene reports.", "变更风险分诊、评审清单模板与提交规范报告。",
           ["git", "code-review", "代码评审", "diff", "checklist"], stars=380, downloads=8400, updated_at="2026-12-22"),
    _entry("superai-ui-commandbar", "UI Command Bar", "UI 增强命令栏", "UI 增强", "hybrid", "1.0.0", "1.1.0",
           "Keyboard-first quick switcher, panel layout presets, and focus mode toggle.", "键盘优先的快速切换器、面板布局预设与专注模式。",
           ["ui", "界面增强", "command", "shortcut", "layout"], stars=295, downloads=6300, updated_at="2026-12-21"),
    _entry("superai-wsl-interop", "WSL Path Bridge", "WSL 路径互操作桥", "WSL 与 Windows 互操作", "local_bridge", "1.0.0", "1.0.3",
           "Pure-logic Windows/POSIX path translation and line-ending normalization utilities.", "纯逻辑 Windows/POSIX 路径转换与换行符规范化工具。",
           ["wsl", "windows", "interop", "互操作", "path"], stars=215, downloads=3600, updated_at="2026-12-19"),
)


@dataclass(frozen=True, order=False)
class SemVer:
    """Parsed SemVer 2.0.0 value object."""

    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()
    build: tuple[str, ...] = ()


def parse_semver(version: str | None) -> SemVer | None:
    """Parse a strict SemVer 2.0.0 string, stripping an optional leading 'v'."""
    if not isinstance(version, str):
        return None
    text = version.strip()
    if text.startswith("v"):
        text = text[1:]
    match = _SEMVER_RE.match(text)
    if not match:
        return None
    pre = tuple(match.group("pre").split(".")) if match.group("pre") else ()
    build = tuple(match.group("build").split(".")) if match.group("build") else ()
    return SemVer(
        major=int(match.group("major")),
        minor=int(match.group("minor")),
        patch=int(match.group("patch")),
        prerelease=pre,
        build=build,
    )


def _compare_pre_id(left: str, right: str) -> int:
    left_num = left.isdigit()
    right_num = right.isdigit()
    if left_num and right_num:
        return (int(left) > int(right)) - (int(left) < int(right))
    if left_num != right_num:
        return -1 if left_num else 1
    return (left > right) - (left < right)


def compare_semver(left: str | None, right: str | None) -> int | None:
    """Compare two SemVer strings; returns -1, 0, 1, or None if either is invalid."""
    a = parse_semver(left)
    b = parse_semver(right)
    if a is None or b is None:
        return None
    core_a = (a.major, a.minor, a.patch)
    core_b = (b.major, b.minor, b.patch)
    if core_a != core_b:
        return -1 if core_a < core_b else 1
    if a.prerelease == b.prerelease:
        return 0
    if not a.prerelease:
        return 1
    if not b.prerelease:
        return -1
    for pa, pb in zip(a.prerelease, b.prerelease):
        diff = _compare_pre_id(pa, pb)
        if diff != 0:
            return diff
    return -1 if len(a.prerelease) < len(b.prerelease) else 1


def is_upgrade(installed: str | None, candidate: str | None) -> bool:
    """Return True only when candidate is strictly newer than installed."""
    diff = compare_semver(installed, candidate)
    return diff is not None and diff < 0


def _tuple_cmp(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return (a > b) - (a < b)


def _eval_comparator(ver: SemVer, token: str) -> tuple[bool, bool] | None:
    """Evaluate one range comparator. Returns (matched, explicit_upper_or_exact)."""
    token = token.strip()
    if not token or token == "*":
        return (True, False)
    match = _COMP_RE.match(token)
    if not match:
        return None
    op = match.group(1) or "="
    target = parse_semver(match.group(2))
    if target is None:
        return None
    core_cmp = _tuple_cmp((ver.major, ver.minor, ver.patch), (target.major, target.minor, target.patch))
    full_cmp = compare_semver(
        f"{ver.major}.{ver.minor}.{ver.patch}" + (f"-{'.'.join(ver.prerelease)}" if ver.prerelease else ""),
        f"{target.major}.{target.minor}.{target.patch}" + (f"-{'.'.join(target.prerelease)}" if target.prerelease else ""),
    )
    if full_cmp is None:
        return None
    if op == "=":
        return (full_cmp == 0, True)
    if op == ">":
        return (full_cmp > 0, False)
    if op == ">=":
        return (full_cmp >= 0, False)
    if op == "<":
        return (full_cmp < 0, True)
    if op == "<=":
        return (full_cmp <= 0, True)
    if op == "~":
        if full_cmp < 0:
            return (False, False)
        upper = (target.major, target.minor + 1, 0)
        return (_tuple_cmp((ver.major, ver.minor, ver.patch), upper) < 0, False)
    if op == "^":
        if full_cmp < 0:
            return (False, False)
        if target.major > 0:
            upper = (target.major + 1, 0, 0)
        elif target.minor > 0:
            upper = (0, target.minor + 1, 0)
        else:
            upper = (0, 0, target.patch + 1)
        return (_tuple_cmp((ver.major, ver.minor, ver.patch), upper) < 0, False)
    return None


def satisfies_range(version: str | None, range_expr: str | None) -> bool | None:
    """Evaluate a SemVer range expression. Returns None if version or range is invalid."""
    ver = parse_semver(version)
    if ver is None or not isinstance(range_expr, str) or not range_expr.strip():
        return None
    alternatives = [alt.strip() for alt in range_expr.split("||")]
    saw_invalid = False
    for alt in alternatives:
        if not alt:
            saw_invalid = True
            continue
        # Join operator-separated space like ">= 1.0.0" into ">=1.0.0"
        normalized = re.sub(r"(>=|<=|>|<|=|\^|~)\s+", r"\1", alt)
        tokens = normalized.split()
        alt_ok = True
        alt_invalid = False
        for token in tokens:
            res = _eval_comparator(ver, token)
            if res is None:
                alt_invalid = True
                break
            if not res[0]:
                alt_ok = False
                break
        if alt_invalid:
            saw_invalid = True
            continue
        if alt_ok:
            return True
    return None if saw_invalid else False


def assess_host_compatibility(plugin: dict[str, Any], host_version: str = DEFAULT_HOST_VERSION) -> dict[str, Any]:
    """Compute directional host compatibility verdict for a plugin record."""
    host_range = plugin.get("host_range")
    parsed_host = parse_semver(host_version)
    if parsed_host is None or not isinstance(host_range, str) or not host_range.strip():
        return {
            "status": "unknown",
            "reason": "invalid_or_missing_declaration",
            "host_version": host_version,
            "required_range": host_range,
            "direction": None,
        }
    verdict = satisfies_range(host_version, host_range)
    if verdict is None:
        return {
            "status": "unknown",
            "reason": "unparseable_range",
            "host_version": host_version,
            "required_range": host_range,
            "direction": None,
        }
    if verdict:
        return {
            "status": "compatible",
            "reason": "range_satisfied",
            "host_version": host_version,
            "required_range": host_range,
            "direction": None,
        }
    # Determine directional hint (belowMin vs aboveMax) from the first token.
    first_match = _COMP_RE.match(re.sub(r"(>=|<=|>|<|=|\^|~)\s+", r"\1", host_range.split("||")[0]).split()[0])
    direction = "mismatch"
    if first_match:
        target = parse_semver(first_match.group(2))
        if target is not None:
            cmp_val = _tuple_cmp(
                (parsed_host.major, parsed_host.minor, parsed_host.patch),
                (target.major, target.minor, target.patch),
            )
            direction = "belowMin" if cmp_val < 0 else "aboveMax"
    return {
        "status": "incompatible",
        "reason": "host_version_out_of_range",
        "host_version": host_version,
        "required_range": host_range,
        "direction": direction,
    }


def resolve_channel_candidate(plugin: dict[str, Any], channel: str = "stable") -> dict[str, Any]:
    """Select the newest release allowed by a nested release channel set."""
    if channel not in CHANNEL_SETS:
        raise ValueError(f"Unsupported channel '{channel}'. Expected one of: {', '.join(CHANNELS)}")
    allowed_tags = CHANNEL_SETS[channel]
    versions_map = plugin.get("channel_versions") or {}
    candidates: list[tuple[str, str]] = []
    for tag in allowed_tags:
        ver = versions_map.get(tag)
        if ver and parse_semver(ver) is not None:
            candidates.append((tag, ver))
    if not candidates and plugin.get("latest_version"):
        candidates.append(("latest", str(plugin["latest_version"])))
    if not candidates:
        return {"channel": channel, "target_version": None, "tag": None, "update_available": False, "channel_switch": None}
    best_tag, best_ver = candidates[0]
    for tag, ver in candidates[1:]:
        diff = compare_semver(best_ver, ver)
        if diff is not None and diff < 0:
            best_tag, best_ver = tag, ver
    installed_ver = plugin.get("version")
    upgrade = is_upgrade(installed_ver, best_ver)
    cmp_cur = compare_semver(installed_ver, best_ver)
    switch_ver = best_ver if (cmp_cur is not None and cmp_cur > 0) else None
    return {
        "channel": channel,
        "tag": best_tag,
        "target_version": best_ver,
        "update_available": upgrade,
        "channel_switch": switch_ver,
    }


class PluginMarketEngine:
    """Stateful clean-room marketplace engine with dry-run lifecycle planning."""

    def __init__(self, catalog: list[dict[str, Any]] | None = None, state_path: Path | None = None) -> None:
        source = catalog if catalog is not None else BUILTIN_CATALOG
        self._plugins: dict[str, dict[str, Any]] = {
            item["id"]: copy.deepcopy(item) for item in source
        }
        self._groups: dict[str, list[str]] = {
            "core-essential": ["superai-zero-trust-guard", "superai-plugin-market", "superai-cognitive-memory"],
        }
        self._journal: list[dict[str, Any]] = []
        self._state_path = state_path
        if self._state_path and self._state_path.exists():
            self._load_state()

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _load_state(self) -> None:
        if not self._state_path:
            return
        data = json.loads(self._state_path.read_text(encoding="utf-8"))
        for pid, patch in data.get("installed_state", {}).items():
            if pid in self._plugins:
                self._plugins[pid]["installed"] = bool(patch.get("installed", False))
                self._plugins[pid]["enabled"] = bool(patch.get("enabled", False))
                if patch.get("version"):
                    self._plugins[pid]["version"] = str(patch["version"])
        if isinstance(data.get("groups"), dict):
            self._groups = {str(k): list(v) for k, v in data["groups"].items() if isinstance(v, list)}

    def _save_state(self) -> None:
        if not self._state_path:
            return
        payload = {
            "updated_at": self._now_iso(),
            "installed_state": {
                pid: {
                    "installed": p["installed"],
                    "enabled": p["enabled"],
                    "version": p["version"],
                }
                for pid, p in self._plugins.items()
            },
            "groups": self._groups,
        }
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _enrich(self, plugin: dict[str, Any], host_version: str, channel: str = "stable") -> dict[str, Any]:
        out = copy.deepcopy(plugin)
        out["compatibility"] = assess_host_compatibility(plugin, host_version)
        out["update"] = resolve_channel_candidate(plugin, channel)
        out["state"] = (
            "installed_enabled" if plugin["installed"] and plugin["enabled"]
            else "installed_disabled" if plugin["installed"]
            else "available"
        )
        return out

    def list_categories(self, only_populated: bool = False) -> dict[str, Any]:
        """Return the official 23 Chinese marketplace categories with counts."""
        items: list[dict[str, Any]] = []
        for idx, cat in enumerate(OFFICIAL_CATEGORIES, start=1):
            members = [p for p in self._plugins.values() if p["category"] == cat]
            if only_populated and not members:
                continue
            items.append({
                "index": idx,
                "category": cat,
                "name_en": CATEGORY_ENGLISH.get(cat, cat),
                "total": len(members),
                "installed": sum(1 for p in members if p["installed"]),
            })
        return {
            "total_categories": len(OFFICIAL_CATEGORIES),
            "returned": len(items),
            "total_plugins": len(self._plugins),
            "categories": items,
        }

    def search_plugins(
        self,
        query: str = "",
        category: str = "",
        execution_mode: str = "",
        compatibility: str = "",
        host_version: str = DEFAULT_HOST_VERSION,
        channel: str = "stable",
        installed_only: bool = False,
        sort_by: str = "stars",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Search and filter plugins across all 23 categories."""
        if execution_mode and execution_mode not in EXECUTION_MODES:
            raise ValueError(f"Unsupported execution_mode '{execution_mode}'.")
        if category and category not in OFFICIAL_CATEGORIES:
            raise ValueError(f"Unknown category '{category}'.")
        if sort_by not in SORT_KEYS:
            raise ValueError(f"Unsupported sort_by '{sort_by}'.")
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200.")
        if offset < 0:
            raise ValueError("offset must be >= 0.")

        q = query.strip().lower()
        results: list[dict[str, Any]] = []
        for plugin in self._plugins.values():
            if category and plugin["category"] != category:
                continue
            if execution_mode and plugin["execution_mode"] != execution_mode:
                continue
            if installed_only and not plugin["installed"]:
                continue
            if q:
                haystack = " ".join([
                    plugin["id"],
                    plugin["name_en"],
                    plugin["name_zh"],
                    plugin["summary_en"],
                    plugin["summary_zh"],
                    plugin["category"],
                    " ".join(plugin["intent_tags"]),
                ]).lower()
                if q not in haystack:
                    continue
            enriched = self._enrich(plugin, host_version, channel)
            if compatibility and enriched["compatibility"]["status"] != compatibility:
                continue
            results.append(enriched)

        if sort_by == "stars":
            results.sort(key=lambda p: (-p["stars"], p["id"]))
        elif sort_by == "downloads":
            results.sort(key=lambda p: (-p["downloads_30d"], p["id"]))
        elif sort_by == "updated":
            results.sort(key=lambda p: (p["updated_at"], p["id"]), reverse=True)
        else:
            results.sort(key=lambda p: p["id"])

        sliced = results[offset : offset + limit]
        return {
            "total": len(results),
            "offset": offset,
            "limit": limit,
            "host_version": host_version,
            "channel": channel,
            "items": sliced,
        }

    def check_updates(
        self,
        plugin_ids: list[str] | None = None,
        host_version: str = DEFAULT_HOST_VERSION,
        channel: str = "stable",
    ) -> dict[str, Any]:
        """Run SemVer 2.0.0 update checks for installed or selected plugins."""
        if channel not in CHANNELS:
            raise ValueError(f"Unsupported channel '{channel}'.")
        targets = (
            [pid for pid in plugin_ids]
            if plugin_ids is not None
            else [pid for pid, p in self._plugins.items() if p["installed"]]
        )
        rows: list[dict[str, Any]] = []
        updates_found = 0
        for pid in targets:
            plugin = self._plugins.get(pid)
            if plugin is None:
                rows.append({"id": pid, "status": "not_found", "update_available": False})
                continue
            if not plugin["installed"]:
                rows.append({"id": pid, "status": "not_installed", "update_available": False})
                continue
            update = resolve_channel_candidate(plugin, channel)
            compat = assess_host_compatibility(plugin, host_version)
            if update["update_available"]:
                updates_found += 1
            rows.append({
                "id": pid,
                "name_zh": plugin["name_zh"],
                "installed_version": plugin["version"],
                "target_version": update["target_version"],
                "channel": channel,
                "tag": update["tag"],
                "update_available": update["update_available"],
                "channel_switch": update["channel_switch"],
                "compatibility": compat["status"],
                "status": "update_available" if update["update_available"] else "up_to_date",
            })
        return {
            "channel": channel,
            "host_version": host_version,
            "checked": len(rows),
            "updates_available": updates_found,
            "results": rows,
        }

    def check_compatibility(self, plugin_id: str, host_version: str = DEFAULT_HOST_VERSION) -> dict[str, Any]:
        """Run host-contract compatibility and conflict preflight for a single plugin."""
        plugin = self._plugins.get(plugin_id)
        if plugin is None:
            raise KeyError(f"Plugin '{plugin_id}' not found.")
        compat = assess_host_compatibility(plugin, host_version)
        active_conflicts = [
            cid for cid in plugin["conflicts_with"]
            if cid in self._plugins and self._plugins[cid]["installed"] and self._plugins[cid]["enabled"]
        ]
        missing_deps = [
            did for did in plugin["dependencies"]
            if did not in self._plugins or not self._plugins[did]["installed"]
        ]
        return {
            "id": plugin_id,
            "name_en": plugin["name_en"],
            "name_zh": plugin["name_zh"],
            "version": plugin["version"],
            "category": plugin["category"],
            "execution_mode": plugin["execution_mode"],
            "zero_trust_verified": plugin["zero_trust_verified"],
            "compatibility": compat,
            "active_conflicts": active_conflicts,
            "missing_dependencies": missing_deps,
            "capabilities": list(plugin["capabilities"]),
        }

    def plan_lifecycle(
        self,
        action: str,
        plugin_id: str,
        target_version: str | None = None,
        host_version: str = DEFAULT_HOST_VERSION,
        channel: str = "stable",
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Plan (dry-run) or execute a plugin lifecycle state-machine transition."""
        if action not in LIFECYCLE_ACTIONS:
            raise ValueError(f"Unsupported action '{action}'. Expected one of: {', '.join(LIFECYCLE_ACTIONS)}")
        plugin = self._plugins.get(plugin_id)
        if plugin is None:
            raise KeyError(f"Plugin '{plugin_id}' not found.")

        cur_state = (
            "installed_enabled" if plugin["installed"] and plugin["enabled"]
            else "installed_disabled" if plugin["installed"]
            else "available"
        )
        compat = assess_host_compatibility(plugin, host_version)
        update_info = resolve_channel_candidate(plugin, channel)
        resolved_ver = target_version or update_info["target_version"] or plugin["version"]
        if parse_semver(resolved_ver) is None:
            raise ValueError(f"Invalid SemVer target_version '{resolved_ver}'.")

        blockers: list[str] = []
        warnings: list[str] = []
        steps: list[str] = []
        next_state = cur_state

        active_conflicts = [
            cid for cid in plugin["conflicts_with"]
            if cid in self._plugins and self._plugins[cid]["installed"] and self._plugins[cid]["enabled"]
        ]

        if action == "install":
            if plugin["installed"]:
                blockers.append("already_installed")
            if compat["status"] == "incompatible":
                blockers.append(f"host_incompatible:{compat['direction']}")
            if active_conflicts:
                warnings.append(f"active_conflicts:{','.join(active_conflicts)}")
            next_state = "installed_enabled"
            steps = [
                f"verify_zero_trust_manifest({plugin_id}@{resolved_ver})",
                f"check_host_contract({host_version})",
                f"stage_bundle({plugin_id}@{resolved_ver})",
                f"transition_state({cur_state} -> {next_state})",
            ]
        elif action == "update":
            if not plugin["installed"]:
                blockers.append("not_installed")
            elif not is_upgrade(plugin["version"], resolved_ver):
                blockers.append("not_an_upgrade")
            if compat["status"] == "incompatible":
                blockers.append(f"host_incompatible:{compat['direction']}")
            next_state = cur_state
            steps = [
                f"snapshot_rollback({plugin_id}@{plugin['version']})",
                f"verify_zero_trust_manifest({plugin_id}@{resolved_ver})",
                f"swap_bundle({plugin['version']} -> {resolved_ver})",
                "invalidate_update_cache()",
            ]
        elif action == "uninstall":
            if not plugin["installed"]:
                blockers.append("not_installed")
            if plugin.get("protected"):
                blockers.append("protected_core_plugin")
            if not dry_run and not confirm:
                blockers.append("confirmation_required")
            next_state = "available"
            steps = [
                f"snapshot_rollback({plugin_id}@{plugin['version']})",
                f"detach_from_groups({plugin_id})",
                f"remove_bundle({plugin_id})",
                f"transition_state({cur_state} -> {next_state})",
            ]
        elif action == "enable":
            if not plugin["installed"]:
                blockers.append("not_installed")
            elif plugin["enabled"]:
                blockers.append("already_enabled")
            if active_conflicts:
                warnings.append(f"will_conflict_with:{','.join(active_conflicts)}")
            next_state = "installed_enabled"
            steps = [
                f"check_conflicts({plugin_id})",
                f"toggle_patch({plugin_id}, disabled=false)",
                f"transition_state({cur_state} -> {next_state})",
            ]
        elif action == "disable":
            if not plugin["installed"]:
                blockers.append("not_installed")
            elif not plugin["enabled"]:
                blockers.append("already_disabled")
            if plugin.get("protected"):
                warnings.append("disabling_market_ui_plugin")
            next_state = "installed_disabled"
            steps = [
                f"toggle_patch({plugin_id}, disabled=true)",
                f"transition_state({cur_state} -> {next_state})",
            ]

        rollback = {
            "plugin_id": plugin_id,
            "restore_state": cur_state,
            "restore_version": plugin["version"],
        }
        applied = False
        if not dry_run and not blockers:
            if action == "install":
                plugin["installed"] = True
                plugin["enabled"] = True
                plugin["version"] = resolved_ver
            elif action == "update":
                plugin["version"] = resolved_ver
            elif action == "uninstall":
                plugin["installed"] = False
                plugin["enabled"] = False
                for g_members in self._groups.values():
                    if plugin_id in g_members:
                        g_members.remove(plugin_id)
            elif action == "enable":
                plugin["enabled"] = True
            elif action == "disable":
                plugin["enabled"] = False
            applied = True
            self._save_state()
            self._journal.append({
                "at": self._now_iso(),
                "action": action,
                "plugin_id": plugin_id,
                "from_state": cur_state,
                "to_state": next_state,
                "version": plugin["version"],
            })

        return {
            "ok": len(blockers) == 0,
            "dry_run": dry_run,
            "applied": applied,
            "action": action,
            "plugin_id": plugin_id,
            "current_version": plugin["version"],
            "target_version": resolved_ver,
            "from_state": cur_state,
            "to_state": next_state if len(blockers) == 0 else cur_state,
            "compatibility": compat,
            "blockers": blockers,
            "warnings": warnings,
            "steps": steps,
            "rollback": rollback,
        }

    def manage_groups(
        self,
        action: str,
        name: str = "",
        members: list[str] | None = None,
        new_name: str = "",
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        """CRUD and batch toggle for named installed-plugin groups."""
        if action == "list":
            summary = []
            for gname, gmembers in self._groups.items():
                states = [self._plugins[m]["enabled"] for m in gmembers if m in self._plugins and self._plugins[m]["installed"]]
                switch_state = "all_on" if states and all(states) else "all_off" if states and not any(states) else "mixed" if states else "empty"
                summary.append({"name": gname, "members": list(gmembers), "state": switch_state})
            return {"ok": True, "groups": summary}

        gname = name.strip()
        if not gname:
            raise ValueError("Group name is required.")

        if action == "create":
            if gname in self._groups:
                return {"ok": False, "error": "group_exists"}
            self._groups[gname] = []
        elif action == "rename":
            target = new_name.strip()
            if gname not in self._groups:
                return {"ok": False, "error": "group_not_found"}
            if not target or target in self._groups:
                return {"ok": False, "error": "invalid_new_name"}
            self._groups[target] = self._groups.pop(gname)
            gname = target
        elif action == "delete":
            if gname not in self._groups:
                return {"ok": False, "error": "group_not_found"}
            del self._groups[gname]
            self._save_state()
            return {"ok": True, "deleted": gname}
        elif action == "set_members":
            if gname not in self._groups:
                return {"ok": False, "error": "group_not_found"}
            cleaned: list[str] = []
            theme_count = 0
            for pid in members or []:
                plugin = self._plugins.get(pid)
                if not plugin or not plugin["installed"] or pid in cleaned:
                    continue
                if plugin["category"] == THEME_CATEGORY:
                    theme_count += 1
                    if theme_count > 1:
                        return {"ok": False, "error": "at_most_one_theme_per_group"}
                cleaned.append(pid)
            self._groups[gname] = cleaned
        elif action == "toggle":
            if gname not in self._groups:
                return {"ok": False, "error": "group_not_found"}
            if enabled is None:
                raise ValueError("enabled boolean is required for toggle.")
            for pid in self._groups[gname]:
                plugin = self._plugins.get(pid)
                if plugin and plugin["installed"]:
                    plugin["enabled"] = bool(enabled)
        else:
            raise ValueError(f"Unsupported group action '{action}'.")

        self._save_state()
        return {"ok": True, "group": gname, "members": list(self._groups.get(gname, []))}


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "market_list_categories",
        "description": "List all 23 official Chinese plugin marketplace categories with plugin and install counts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "only_populated": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "market_search_plugins",
        "description": "Search and filter plugins across all 23 categories by bilingual keywords, execution mode, compatibility, and install state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "category": {"type": "string", "default": ""},
                "execution_mode": {"type": "string", "enum": ["", *EXECUTION_MODES], "default": ""},
                "compatibility": {"type": "string", "enum": ["", "compatible", "incompatible", "unknown"], "default": ""},
                "host_version": {"type": "string", "default": DEFAULT_HOST_VERSION},
                "channel": {"type": "string", "enum": list(CHANNELS), "default": "stable"},
                "installed_only": {"type": "boolean", "default": False},
                "sort_by": {"type": "string", "enum": list(SORT_KEYS), "default": "stars"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "market_check_updates",
        "description": "Run forwards-only SemVer 2.0.0 update checks across installed or specified plugins for a release channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plugin_ids": {"type": "array", "items": {"type": "string"}},
                "host_version": {"type": "string", "default": DEFAULT_HOST_VERSION},
                "channel": {"type": "string", "enum": list(CHANNELS), "default": "stable"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "market_check_compatibility",
        "description": "Run host-contract compatibility and conflict preflight checks for a plugin.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plugin_id": {"type": "string"},
                "host_version": {"type": "string", "default": DEFAULT_HOST_VERSION},
            },
            "required": ["plugin_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "market_plan_lifecycle",
        "description": "Preview (dry-run) or apply a plugin lifecycle transition (install, update, uninstall, enable, disable).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(LIFECYCLE_ACTIONS)},
                "plugin_id": {"type": "string"},
                "target_version": {"type": "string"},
                "host_version": {"type": "string", "default": DEFAULT_HOST_VERSION},
                "channel": {"type": "string", "enum": list(CHANNELS), "default": "stable"},
                "dry_run": {"type": "boolean", "default": True},
                "confirm": {"type": "boolean", "default": False},
            },
            "required": ["action", "plugin_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "market_manage_groups",
        "description": "Create, rename, delete, assign members (max one active theme), or batch-toggle named plugin groups.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "create", "rename", "delete", "set_members", "toggle"]},
                "name": {"type": "string", "default": ""},
                "new_name": {"type": "string", "default": ""},
                "members": {"type": "array", "items": {"type": "string"}},
                "enabled": {"type": "boolean"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
]

_DEFAULT_ENGINE = PluginMarketEngine()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the default PluginMarketEngine."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "market_list_categories":
        return _DEFAULT_ENGINE.list_categories(only_populated=bool(args.get("only_populated", False)))
    if name == "market_search_plugins":
        return _DEFAULT_ENGINE.search_plugins(
            query=str(args.get("query", "")),
            category=str(args.get("category", "")),
            execution_mode=str(args.get("execution_mode", "")),
            compatibility=str(args.get("compatibility", "")),
            host_version=str(args.get("host_version", DEFAULT_HOST_VERSION)),
            channel=str(args.get("channel", "stable")),
            installed_only=bool(args.get("installed_only", False)),
            sort_by=str(args.get("sort_by", "stars")),
            limit=int(args.get("limit", 50)),
            offset=int(args.get("offset", 0)),
        )
    if name == "market_check_updates":
        pids = args.get("plugin_ids")
        return _DEFAULT_ENGINE.check_updates(
            plugin_ids=list(pids) if isinstance(pids, list) else None,
            host_version=str(args.get("host_version", DEFAULT_HOST_VERSION)),
            channel=str(args.get("channel", "stable")),
        )
    if name == "market_check_compatibility":
        return _DEFAULT_ENGINE.check_compatibility(
            plugin_id=str(args.get("plugin_id", "")),
            host_version=str(args.get("host_version", DEFAULT_HOST_VERSION)),
        )
    if name == "market_plan_lifecycle":
        return _DEFAULT_ENGINE.plan_lifecycle(
            action=str(args.get("action", "")),
            plugin_id=str(args.get("plugin_id", "")),
            target_version=str(args["target_version"]) if args.get("target_version") else None,
            host_version=str(args.get("host_version", DEFAULT_HOST_VERSION)),
            channel=str(args.get("channel", "stable")),
            dry_run=bool(args.get("dry_run", True)),
            confirm=bool(args.get("confirm", False)),
        )
    if name == "market_manage_groups":
        members = args.get("members")
        enabled = args.get("enabled")
        return _DEFAULT_ENGINE.manage_groups(
            action=str(args.get("action", "list")),
            name=str(args.get("name", "")),
            members=list(members) if isinstance(members, list) else None,
            new_name=str(args.get("new_name", "")),
            enabled=bool(enabled) if enabled is not None else None,
        )
    raise ValueError(f"Unknown tool '{name}'.")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Plugin Market CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON")
    parser.add_argument("--tool", type=str, default="", help="Tool name to invoke")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0
    if not parsed.tool:
        parser.print_help(sys.stderr)
        return 2
    try:
        args_obj = json.loads(parsed.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"invalid_json_args: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2
    if not isinstance(args_obj, dict):
        print(json.dumps({"error": "args_must_be_json_object"}, ensure_ascii=False), file=sys.stderr)
        return 2
    try:
        result = handle_tool(parsed.tool, args_obj)
    except (KeyError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
