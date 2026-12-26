"""Independent multi-lens code review engine for unified diffs.

Pure Python 3.12 standard library implementation featuring unified diff parsing,
hunk line mapping, flexible scope validation, five independent review lenses
(security, logic, perf, style, tests), deduplication, P0-P3 severity triage,
and bilingual EN/ZH Markdown report rendering.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
import re
import sys
from typing import Any
from urllib.parse import quote

PLUGIN_ID = "superai-code-review"
PLUGIN_VERSION = "1.0.0"

ALL_LENSES: tuple[str, ...] = ("security", "logic", "perf", "style", "tests")
SCOPE_MODES: tuple[str, ...] = ("staged", "worktree", "branch", "pr", "commit", "custom")
_PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9._/@~^-]{1,128}$")
_PROD_EXTS = (".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java")
_TEST_HINT_RE = re.compile(r"(?:^|/)(?:tests?|__tests__|spec)(?:/|$)|test_|\.test\.|\.spec\.", re.IGNORECASE)

# Safe semantic patterns without embedding banned runtime/secret literals.
_WEAK_HASH_RE = re.compile(r"\bhashlib\.(?:md5|sha1)\s*\(", re.IGNORECASE)
_VERIFY_FALSE_RE = re.compile(r"\bverify\s*=\s*False\b")
_CHMOD_777_RE = re.compile(r"\b(?:0o777|0777)\b")
_SQL_FORMAT_RE = re.compile(r"""(?:SELECT|INSERT|UPDATE|DELETE)\b[^"'\n]{0,60}(?:\+|%|\.format\(|f["'])""", re.IGNORECASE)
_HARDCODED_ASSIGN_RE = re.compile(
    r"""\b(?:password|passwd|api_secret|access_token|auth_token)\s*=\s*["'][^"'\s]{6,}["']""",
    re.IGNORECASE,
)
_MUTABLE_DEFAULT_RE = re.compile(r"^\s*def\s+[A-Za-z_][A-Za-z0-9_]*\s*\([^)]*=\s*(?:\[\s*\]|\{\s*\})")
_BARE_EXCEPT_RE = re.compile(r"^\s*except\s*:\s*(?:#.*)?$")
_EQ_NONE_RE = re.compile(r"(?:==|!=)\s*None\b")
_LOOP_RE = re.compile(r"^(\s*)(?:for|while)\s+")
_RE_COMPILE_RE = re.compile(r"\bre\.compile\s*\(")
_SLEEP_RE = re.compile(r"\btime\.sleep\s*\(")
_UNBOUNDED_READ_RE = re.compile(r"\.read\s*\(\s*\)")
_DEBUG_PRINT_RE = re.compile(r"^\s*(?:print\s*\(|console\.log\s*\()")
_TODO_RE = re.compile(r"\b(?:TODO|FIXME|HACK|XXX)\b")
_SKIP_TEST_RE = re.compile(r"(?:pytest\.mark\.skip|unittest\.skip|\bit\.skip|\bdescribe\.skip|\bxit\s*\()")


@dataclass
class DiffLine:
    kind: str  # "add" | "del" | "ctx"
    content: str
    old_line: int | None
    new_line: int | None


@dataclass
class DiffHunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    header: str
    lines: list[DiffLine] = field(default_factory=list)


@dataclass
class DiffFile:
    old_path: str
    new_path: str
    status: str = "modified"
    is_binary: bool = False
    additions: int = 0
    deletions: int = 0
    hunks: list[DiffHunk] = field(default_factory=list)

    @property
    def display_path(self) -> str:
        return self.new_path if self.new_path and self.new_path != "/dev/null" else self.old_path

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.display_path,
            "old_path": self.old_path,
            "new_path": self.new_path,
            "status": self.status,
            "is_binary": self.is_binary,
            "additions": self.additions,
            "deletions": self.deletions,
            "hunks": [
                {
                    "old_start": h.old_start,
                    "old_count": h.old_count,
                    "new_start": h.new_start,
                    "new_count": h.new_count,
                    "header": h.header,
                    "lines": [asdict(line) for line in h.lines],
                }
                for h in self.hunks
            ],
        }


def _strip_diff_prefix(raw_path: str) -> str:
    cleaned = raw_path.strip().split("\t", 1)[0]
    if cleaned.startswith(("a/", "b/")):
        return cleaned[2:]
    return cleaned


def _validate_ref(ref: str) -> bool:
    if not isinstance(ref, str) or not ref or ref.startswith("-"):
        return False
    if ".." in ref or "\\" in ref or any(ord(ch) < 32 for ch in ref):
        return False
    return bool(_SAFE_REF_RE.fullmatch(ref))


def build_review_scope(
    mode: str,
    *,
    ref: str | None = None,
    instructions: str = "",
) -> dict[str, Any]:
    """Validate and construct a structured code-review scope descriptor."""
    norm_mode = str(mode or "").strip().lower()
    if norm_mode not in SCOPE_MODES:
        return {"ok": False, "error": f"Unsupported scope mode '{mode}'. Expected one of {list(SCOPE_MODES)}."}

    if norm_mode == "staged":
        return {
            "ok": True,
            "mode": "staged",
            "ref": None,
            "prompt": "Review staged code changes and provide prioritized, actionable findings.",
        }
    if norm_mode == "worktree":
        return {
            "ok": True,
            "mode": "worktree",
            "ref": None,
            "prompt": "Review current staged, unstaged, and untracked changes with prioritized findings.",
        }
    if norm_mode in {"branch", "pr", "commit"}:
        target = str(ref or "").strip()
        if not _validate_ref(target):
            return {"ok": False, "error": f"Invalid reference '{target}' for mode '{norm_mode}'."}
        label = {"branch": "base branch", "pr": "pull request ref", "commit": "commit"}[norm_mode]
        return {
            "ok": True,
            "mode": norm_mode,
            "ref": target,
            "prompt": f"Review code changes introduced relative to {label} '{target}'. Provide prioritized findings.",
        }

    custom_text = str(instructions or "").strip()
    if not custom_text:
        return {"ok": False, "error": "instructions cannot be empty when mode is 'custom'."}
    return {
        "ok": True,
        "mode": "custom",
        "ref": None,
        "instructions": custom_text,
        "prompt": custom_text,
    }


def parse_unified_diff(diff_text: str) -> dict[str, Any]:
    """Parse a unified diff into structured file records, hunks, and line maps."""
    text = str(diff_text or "").replace("\r\n", "\n").replace("\r", "\n")
    files: list[DiffFile] = []
    current_file: DiffFile | None = None
    current_hunk: DiffHunk | None = None
    old_cursor = 0
    new_cursor = 0

    for line in text.split("\n"):
        if line.startswith("diff --git "):
            parts = line.split()
            old_p = _strip_diff_prefix(parts[2]) if len(parts) >= 4 else ""
            new_p = _strip_diff_prefix(parts[3]) if len(parts) >= 4 else ""
            current_file = DiffFile(old_path=old_p, new_path=new_p)
            files.append(current_file)
            current_hunk = None
            continue

        if line.startswith("--- "):
            raw_old = _strip_diff_prefix(line[4:])
            if current_file is None or (current_file.hunks or (current_file.old_path and current_file.old_path != raw_old and raw_old != "/dev/null")):
                if current_file is None:
                    current_file = DiffFile(old_path=raw_old, new_path="")
                    files.append(current_file)
                elif current_file.hunks:
                    current_file = DiffFile(old_path=raw_old, new_path="")
                    files.append(current_file)
            current_file.old_path = raw_old
            if raw_old == "/dev/null":
                current_file.status = "added"
            current_hunk = None
            continue

        if line.startswith("+++ ") and current_file is not None:
            raw_new = _strip_diff_prefix(line[4:])
            current_file.new_path = raw_new
            if raw_new == "/dev/null":
                current_file.status = "deleted"
            elif current_file.old_path and current_file.old_path != "/dev/null" and current_file.old_path != raw_new:
                current_file.status = "renamed"
            continue

        if line.startswith("new file mode ") and current_file is not None:
            current_file.status = "added"
            continue
        if line.startswith("deleted file mode ") and current_file is not None:
            current_file.status = "deleted"
            continue
        if line.startswith("Binary files ") and current_file is not None:
            current_file.is_binary = True
            continue

        hunk_match = _HUNK_RE.match(line)
        if hunk_match and current_file is not None:
            old_start = int(hunk_match.group(1))
            old_count = int(hunk_match.group(2)) if hunk_match.group(2) is not None else 1
            new_start = int(hunk_match.group(3))
            new_count = int(hunk_match.group(4)) if hunk_match.group(4) is not None else 1
            current_hunk = DiffHunk(
                old_start=old_start,
                old_count=old_count,
                new_start=new_start,
                new_count=new_count,
                header=hunk_match.group(5).strip(),
            )
            current_file.hunks.append(current_hunk)
            old_cursor = old_start
            new_cursor = new_start
            continue

        if current_hunk is None or current_file is None:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            current_hunk.lines.append(DiffLine("add", line[1:], None, new_cursor))
            current_file.additions += 1
            new_cursor += 1
        elif line.startswith("-") and not line.startswith("---"):
            current_hunk.lines.append(DiffLine("del", line[1:], old_cursor, None))
            current_file.deletions += 1
            old_cursor += 1
        elif line.startswith(" "):
            current_hunk.lines.append(DiffLine("ctx", line[1:], old_cursor, new_cursor))
            old_cursor += 1
            new_cursor += 1

    total_add = sum(f.additions for f in files)
    total_del = sum(f.deletions for f in files)
    return {
        "ok": True,
        "file_count": len(files),
        "total_additions": total_add,
        "total_deletions": total_del,
        "files": [f.to_dict() for f in files],
    }


def _make_finding(
    *,
    lens: str,
    rule_id: str,
    priority: str,
    path: str,
    line: int,
    title_en: str,
    title_zh: str,
    body_en: str,
    body_zh: str,
    evidence: str,
    confidence: float,
    locale: str,
) -> dict[str, Any]:
    use_zh = str(locale).lower().startswith("zh")
    return {
        "lens": lens,
        "rule_id": rule_id,
        "priority": priority,
        "path": path,
        "start": line,
        "end": line,
        "title": title_zh if use_zh else title_en,
        "body": body_zh if use_zh else body_en,
        "evidence": evidence.strip()[:160],
        "confidence": round(confidence, 2),
        "side": "right",
    }


def _review_file_lines(file_entry: dict[str, Any], active_lenses: set[str], locale: str) -> list[dict[str, Any]]:
    path = str(file_entry.get("path", ""))
    findings: list[dict[str, Any]] = []
    if file_entry.get("is_binary"):
        return findings

    for hunk in file_entry.get("hunks", []):
        loop_indents: list[int] = []
        for entry in hunk.get("lines", []):
            if entry.get("kind") != "add":
                if entry.get("kind") == "ctx":
                    ctx_m = _LOOP_RE.match(str(entry.get("content", "")))
                    if ctx_m:
                        loop_indents.append(len(ctx_m.group(1)))
                continue

            content = str(entry.get("content", ""))
            line_no = int(entry.get("new_line") or 0)
            stripped = content.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("//"):
                continue

            if "security" in active_lenses:
                if _WEAK_HASH_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="security",
                            rule_id="sec_weak_hash",
                            priority="P1",
                            path=path,
                            line=line_no,
                            title_en="Weak cryptographic hash function",
                            title_zh="检测到弱哈希算法",
                            body_en="Prefer SHA-256 or stronger for integrity or security checks.",
                            body_zh="建议在校验或安全场景改用 SHA-256 及以上强哈希算法。",
                            evidence=content,
                            confidence=0.92,
                            locale=locale,
                        )
                    )
                if _VERIFY_FALSE_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="security",
                            rule_id="sec_tls_verify_disabled",
                            priority="P0",
                            path=path,
                            line=line_no,
                            title_en="TLS certificate verification disabled",
                            title_zh="TLS 证书校验被禁用",
                            body_en="Disabling certificate verification exposes traffic to interception.",
                            body_zh="关闭证书校验会使连接暴露于中间人劫持风险。",
                            evidence=content,
                            confidence=0.96,
                            locale=locale,
                        )
                    )
                if _HARDCODED_ASSIGN_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="security",
                            rule_id="sec_hardcoded_secret",
                            priority="P0",
                            path=path,
                            line=line_no,
                            title_en="Possible hardcoded credential assignment",
                            title_zh="疑似硬编码凭据赋值",
                            body_en="Move credential values to runtime configuration or secret storage.",
                            body_zh="请将敏感凭据迁移至运行时安全配置或密钥管理服务。",
                            evidence="*** redacted assignment ***",
                            confidence=0.88,
                            locale=locale,
                        )
                    )
                if _SQL_FORMAT_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="security",
                            rule_id="sec_sql_interpolation",
                            priority="P0",
                            path=path,
                            line=line_no,
                            title_en="Dynamic SQL string interpolation",
                            title_zh="动态拼接 SQL 字符串",
                            body_en="Use parameterized queries to avoid SQL injection.",
                            body_zh="请使用参数化查询防止 SQL 注入。",
                            evidence=content,
                            confidence=0.85,
                            locale=locale,
                        )
                    )
                if _CHMOD_777_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="security",
                            rule_id="sec_overly_permissive_mode",
                            priority="P1",
                            path=path,
                            line=line_no,
                            title_en="Overly permissive file mode",
                            title_zh="文件权限过于宽松",
                            body_en="Avoid world-writable permissions; use least-privilege modes.",
                            body_zh="避免设置全局可写权限，请遵循最小权限原则。",
                            evidence=content,
                            confidence=0.9,
                            locale=locale,
                        )
                    )

            if "logic" in active_lenses:
                if _MUTABLE_DEFAULT_RE.match(content):
                    findings.append(
                        _make_finding(
                            lens="logic",
                            rule_id="logic_mutable_default",
                            priority="P1",
                            path=path,
                            line=line_no,
                            title_en="Mutable default argument",
                            title_zh="存在可变默认参数",
                            body_en="Default list/dict instances are shared across calls; default to None instead.",
                            body_zh="可变默认参数会在多次调用间共享状态，建议默认值改为 None。",
                            evidence=content,
                            confidence=0.95,
                            locale=locale,
                        )
                    )
                if _BARE_EXCEPT_RE.match(content):
                    findings.append(
                        _make_finding(
                            lens="logic",
                            rule_id="logic_bare_except",
                            priority="P1",
                            path=path,
                            line=line_no,
                            title_en="Bare exception handler",
                            title_zh="使用了裸 except 捕获",
                            body_en="Catch explicit exception types to avoid masking interrupts or bugs.",
                            body_zh="请显式指定异常类型，避免吞没系统中断或真实缺陷。",
                            evidence=content,
                            confidence=0.94,
                            locale=locale,
                        )
                    )
                if _EQ_NONE_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="logic",
                            rule_id="logic_none_equality",
                            priority="P2",
                            path=path,
                            line=line_no,
                            title_en="Equality comparison against None",
                            title_zh="使用 ==/!= 与 None 比较",
                            body_en="Use 'is None' or 'is not None' for identity comparison.",
                            body_zh="建议使用 'is None' 或 'is not None' 进行身份比较。",
                            evidence=content,
                            confidence=0.86,
                            locale=locale,
                        )
                    )

            if "perf" in active_lenses:
                leading_spaces = len(content) - len(content.lstrip(" "))
                loop_indents = [indent for indent in loop_indents if indent < leading_spaces]
                if _LOOP_RE.match(content):
                    if loop_indents:
                        findings.append(
                            _make_finding(
                                lens="perf",
                                rule_id="perf_nested_loop",
                                priority="P2",
                                path=path,
                                line=line_no,
                                title_en="Nested loop introduced",
                                title_zh="新增嵌套循环",
                                body_en="Verify time complexity on large inputs; consider indexing with a dict/set.",
                                body_zh="请评估大数据量下的时间复杂度，必要时改用字典或集合索引。",
                                evidence=content,
                                confidence=0.72,
                                locale=locale,
                            )
                        )
                    loop_indents.append(leading_spaces)
                if loop_indents and _RE_COMPILE_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="perf",
                            rule_id="perf_regex_in_loop",
                            priority="P2",
                            path=path,
                            line=line_no,
                            title_en="Regex compilation inside loop",
                            title_zh="在循环内编译正则表达式",
                            body_en="Hoist compiled patterns outside the loop to avoid repeated overhead.",
                            body_zh="建议将正则编译移到循环外部以减少重复开销。",
                            evidence=content,
                            confidence=0.82,
                            locale=locale,
                        )
                    )
                if loop_indents and _SLEEP_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="perf",
                            rule_id="perf_sleep_in_loop",
                            priority="P2",
                            path=path,
                            line=line_no,
                            title_en="Blocking sleep inside loop",
                            title_zh="在循环中调用阻塞休眠",
                            body_en="Confirm backoff and deadline caps so workers cannot stall indefinitely.",
                            body_zh="请确认退避与超时上限，避免阻塞工作线程。",
                            evidence=content,
                            confidence=0.78,
                            locale=locale,
                        )
                    )
                if _UNBOUNDED_READ_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="perf",
                            rule_id="perf_unbounded_read",
                            priority="P2",
                            path=path,
                            line=line_no,
                            title_en="Unbounded read() call",
                            title_zh="存在无大小限制的 read() 调用",
                            body_en="Specify a chunk or max-byte limit to guard memory usage.",
                            body_zh="建议指定分块或最大字节限制以保护内存。",
                            evidence=content,
                            confidence=0.75,
                            locale=locale,
                        )
                    )

            if "style" in active_lenses:
                if len(content) > 120:
                    findings.append(
                        _make_finding(
                            lens="style",
                            rule_id="style_long_line",
                            priority="P3",
                            path=path,
                            line=line_no,
                            title_en="Line exceeds 120 characters",
                            title_zh="代码行超过 120 字符",
                            body_en=f"Line length is {len(content)}; wrap for readability.",
                            body_zh=f"当前行长 {len(content)} 字符，建议折行以提升可读性。",
                            evidence=content[:120],
                            confidence=0.8,
                            locale=locale,
                        )
                    )
                if content.endswith((" ", "\t")):
                    findings.append(
                        _make_finding(
                            lens="style",
                            rule_id="style_trailing_ws",
                            priority="P3",
                            path=path,
                            line=line_no,
                            title_en="Trailing whitespace",
                            title_zh="存在行尾多余空白",
                            body_en="Trim trailing spaces or tabs.",
                            body_zh="请移除行尾多余空格或制表符。",
                            evidence=repr(content[-16:]),
                            confidence=0.9,
                            locale=locale,
                        )
                    )
                if _DEBUG_PRINT_RE.match(content):
                    findings.append(
                        _make_finding(
                            lens="style",
                            rule_id="style_debug_print",
                            priority="P3",
                            path=path,
                            line=line_no,
                            title_en="Debug output left in diff",
                            title_zh="残留调试输出语句",
                            body_en="Replace ad-hoc debug prints with structured logging or remove them.",
                            body_zh="建议移除临时调试输出或改用结构化日志。",
                            evidence=content,
                            confidence=0.84,
                            locale=locale,
                        )
                    )
                if _TODO_RE.search(content):
                    findings.append(
                        _make_finding(
                            lens="style",
                            rule_id="style_todo_marker",
                            priority="P3",
                            path=path,
                            line=line_no,
                            title_en="Unresolved task marker introduced",
                            title_zh="新增未处理的 TODO/FIXME 标记",
                            body_en="Link an issue or resolve before merging.",
                            body_zh="建议关联跟踪任务或在合并前完成处理。",
                            evidence=content,
                            confidence=0.76,
                            locale=locale,
                        )
                    )

            if "tests" in active_lenses and _SKIP_TEST_RE.search(content):
                findings.append(
                    _make_finding(
                        lens="tests",
                        rule_id="tests_skipped_case",
                        priority="P2",
                        path=path,
                        line=line_no,
                        title_en="Skipped test introduced",
                        title_zh="新增被跳过的测试用例",
                        body_en="Avoid committing newly skipped tests without an expiration reason.",
                        body_zh="避免提交无明确恢复计划的跳过测试。",
                        evidence=content,
                        confidence=0.87,
                        locale=locale,
                    )
                )

    return findings


def dedupe_findings(findings: list[dict[str, Any]]) -> dict[str, Any]:
    """Deduplicate findings by (path, start, rule_id) keeping highest priority."""
    best: dict[tuple[str, int, str], dict[str, Any]] = {}
    for item in findings:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", ""))
        line = int(item.get("start") or item.get("line") or 0)
        rule = str(item.get("rule_id") or item.get("title") or "").strip().lower()
        key = (path, line, rule)
        prio = str(item.get("priority", "P3")).upper()
        if prio not in _PRIORITY_ORDER:
            prio = "P3"
        normalized = dict(item)
        normalized["priority"] = prio
        normalized["start"] = line
        normalized["end"] = int(item.get("end") or line)

        prev = best.get(key)
        if prev is None or _PRIORITY_ORDER[prio] < _PRIORITY_ORDER[prev["priority"]]:
            best[key] = normalized
        elif _PRIORITY_ORDER[prio] == _PRIORITY_ORDER[prev["priority"]]:
            if float(normalized.get("confidence", 0.0)) > float(prev.get("confidence", 0.0)):
                best[key] = normalized

    ordered = sorted(
        best.values(),
        key=lambda f: (_PRIORITY_ORDER.get(f["priority"], 3), str(f.get("path", "")), int(f.get("start", 0))),
    )
    counts = {"P0": 0, "P1": 0, "P2": 0, "P3": 0}
    for entry in ordered:
        counts[entry["priority"]] = counts.get(entry["priority"], 0) + 1

    if counts["P0"] > 0:
        verdict = "block merge"
    elif counts["P1"] > 0 or counts["P2"] > 0:
        verdict = "needs attention"
    else:
        verdict = "patch is correct"

    return {
        "ok": True,
        "finding_count": len(ordered),
        "severity_counts": counts,
        "verdict": verdict,
        "findings": ordered,
    }


def run_multi_lens_review(
    diff_text: str,
    *,
    lenses: list[str] | None = None,
    locale: str = "en",
    scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run independent multi-lens review over a unified diff."""
    parsed = parse_unified_diff(diff_text)
    selected = [str(x).lower() for x in lenses] if lenses else list(ALL_LENSES)
    active_lenses = {lens for lens in selected if lens in ALL_LENSES}
    if not active_lenses:
        return {"ok": False, "error": f"No valid lenses selected. Choose from {list(ALL_LENSES)}."}

    raw_findings: list[dict[str, Any]] = []
    prod_changed: list[str] = []
    tests_changed: list[str] = []

    for file_entry in parsed["files"]:
        path = str(file_entry["path"])
        if file_entry["status"] != "deleted":
            if _TEST_HINT_RE.search(path):
                tests_changed.append(path)
            elif path.endswith(_PROD_EXTS):
                prod_changed.append(path)
        raw_findings.extend(_review_file_lines(file_entry, active_lenses, locale))

    if "tests" in active_lenses and prod_changed and not tests_changed:
        raw_findings.append(
            _make_finding(
                lens="tests",
                rule_id="tests_missing_coverage",
                priority="P2",
                path=prod_changed[0],
                line=1,
                title_en="Production code changed without test updates",
                title_zh="生产代码发生变更但未同步更新测试",
                body_en=f"{len(prod_changed)} source file(s) changed with no matching test file updates.",
                body_zh=f"共变更 {len(prod_changed)} 个源码文件，但未检测到对应测试文件变更。",
                evidence=", ".join(prod_changed[:3]),
                confidence=0.82,
                locale=locale,
            )
        )

    deduped = dedupe_findings(raw_findings)
    avg_conf = (
        round(sum(float(f.get("confidence", 0.8)) for f in deduped["findings"]) / len(deduped["findings"]), 2)
        if deduped["findings"]
        else 1.0
    )
    use_zh = str(locale).lower().startswith("zh")
    summary = (
        f"已评审 {parsed['file_count']} 个文件（+{parsed['total_additions']}/-{parsed['total_deletions']}），"
        f"共发现 {deduped['finding_count']} 项问题，结论：{deduped['verdict']}。"
        if use_zh
        else (
            f"Reviewed {parsed['file_count']} file(s) (+{parsed['total_additions']}/-{parsed['total_deletions']}); "
            f"found {deduped['finding_count']} finding(s), verdict: {deduped['verdict']}."
        )
    )

    return {
        "ok": True,
        "plugin": PLUGIN_ID,
        "locale": "zh" if use_zh else "en",
        "scope": scope or {"mode": "worktree"},
        "lenses": sorted(active_lenses),
        "file_count": parsed["file_count"],
        "total_additions": parsed["total_additions"],
        "total_deletions": parsed["total_deletions"],
        "confidence": avg_conf,
        "summary": summary,
        "verdict": deduped["verdict"],
        "severity_counts": deduped["severity_counts"],
        "finding_count": deduped["finding_count"],
        "findings": deduped["findings"],
        "files": parsed["files"],
    }


def _extract_balanced_json(raw: str, start: int) -> str | None:
    if start >= len(raw) or raw[start] != "{":
        return None
    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(raw)):
        ch = raw[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return raw[start : idx + 1]
    return None


def _normalize_priority(raw: Any) -> str:
    if isinstance(raw, int) and 0 <= raw <= 3:
        return f"P{raw}"
    text = str(raw or "").strip().upper()
    if text in _PRIORITY_ORDER:
        return text
    if len(text) == 1 and text.isdigit() and int(text) <= 3:
        return f"P{text}"
    return "P3"


def parse_external_report(raw_text: str) -> dict[str, Any]:
    """Extract structured JSON review report safely, falling back to plain text."""
    text = str(raw_text or "")
    candidates: list[str] = []
    idx = 0
    while idx < len(text):
        pos = text.find("{", idx)
        if pos == -1:
            break
        blob = _extract_balanced_json(text, pos)
        if blob and '"findings"' in blob and '"overall_explanation"' in blob:
            candidates.append(blob)
            idx = pos + len(blob)
        else:
            idx = pos + 1

    for candidate in reversed(candidates):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        items = data.get("findings")
        findings: list[dict[str, Any]] = []
        if isinstance(items, list):
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                title = str(entry.get("title", "")).strip()
                body = str(entry.get("body", "")).strip()
                if not title or not body:
                    continue
                loc = entry.get("code_location") if isinstance(entry.get("code_location"), dict) else {}
                path = str(loc.get("file") or loc.get("path") or entry.get("file") or entry.get("path") or "").strip()
                line_val = int(loc.get("line") or entry.get("line") or entry.get("start") or 0)
                findings.append(
                    {
                        "title": title,
                        "body": body,
                        "priority": _normalize_priority(entry.get("priority")),
                        "path": path,
                        "start": line_val,
                        "end": int(entry.get("end") or line_val),
                        "evidence": str(entry.get("evidence", "")).strip(),
                        "confidence": float(entry.get("confidence", entry.get("confidence_score", 0.8))),
                    }
                )
        return {
            "format": "structured",
            "verdict": str(data.get("overall_correctness", "needs attention")),
            "summary": str(data.get("overall_explanation", "")).strip(),
            "findings": findings,
            "limitations": [str(x) for x in data.get("limitations", [])] if isinstance(data.get("limitations"), list) else [],
        }

    return {"format": "text", "verdict": "unspecified", "summary": text.strip(), "findings": [], "limitations": []}


def _file_link(path: str, start: int, end: int) -> str:
    safe_path = path.replace("\\", "/")
    encoded = quote(safe_path, safe="/._-:")
    if start > 0:
        frag = f"#L{start}" if end <= start else f"#L{start}-L{end}"
        label = f"{safe_path}:{start}" if end <= start else f"{safe_path}:{start}-{end}"
        return f"[{label}]({encoded}{frag})"
    return f"[{safe_path}]({encoded})"


def render_report(report: dict[str, Any], locale: str = "en") -> str:
    """Render a normalized review report as bilingual EN/ZH Markdown."""
    use_zh = str(locale).lower().startswith("zh")
    heading = "## 代码评审报告" if use_zh else "## Code Review Report"
    verdict_label = "结论" if use_zh else "Verdict"
    evidence_label = "证据：" if use_zh else "Evidence: "
    uncovered_label = "未覆盖：" if use_zh else "Not covered: "
    empty_line = "未发现需要处理的问题。" if use_zh else "No actionable findings reported."

    lines = [heading, "", f"**{verdict_label}**: `{report.get('verdict', 'needs attention')}`"]
    summary = str(report.get("summary", "")).strip()
    if summary:
        lines.extend(["", summary])

    findings = report.get("findings", [])
    if not findings:
        lines.extend(["", empty_line])
    else:
        for item in findings:
            prio = _normalize_priority(item.get("priority"))
            title = str(item.get("title", "")).strip()
            lines.extend(["", f"### [{prio}] {title}"])
            path = str(item.get("path", "")).strip()
            if path:
                lines.extend(["", _file_link(path, int(item.get("start", 0)), int(item.get("end", 0)))])
            body = str(item.get("body", "")).strip()
            if body:
                lines.extend(["", body])
            ev = str(item.get("evidence", "")).strip()
            if ev:
                lines.extend(["", f"> {evidence_label}`{ev}`"])

    limitations = report.get("limitations", [])
    if limitations:
        lines.append("")
        for note in limitations:
            lines.append(f"- {uncovered_label}{note}")
    return "\n".join(lines) + "\n"


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "review_parse_diff",
        "description": "Parse a unified diff into structured files, hunks, line maps, and addition/deletion counts.",
        "inputSchema": {
            "type": "object",
            "required": ["diff_text"],
            "properties": {"diff_text": {"type": "string"}},
        },
    },
    {
        "name": "review_build_scope",
        "description": "Validate and build a review scope descriptor for staged, worktree, branch, pr, commit, or custom review.",
        "inputSchema": {
            "type": "object",
            "required": ["mode"],
            "properties": {
                "mode": {"type": "string", "enum": list(SCOPE_MODES)},
                "ref": {"type": "string"},
                "instructions": {"type": "string"},
            },
        },
    },
    {
        "name": "review_run_lenses",
        "description": "Run independent multi-lens code review (security, logic, perf, style, tests) over a unified diff.",
        "inputSchema": {
            "type": "object",
            "required": ["diff_text"],
            "properties": {
                "diff_text": {"type": "string"},
                "lenses": {"type": "array", "items": {"type": "string"}},
                "locale": {"type": "string", "enum": ["en", "zh"], "default": "en"},
                "scope": {"type": "object"},
            },
        },
    },
    {
        "name": "review_dedupe_findings",
        "description": "Merge and deduplicate findings from multiple review passes by (path, line, rule_id).",
        "inputSchema": {
            "type": "object",
            "required": ["findings"],
            "properties": {"findings": {"type": "array", "items": {"type": "object"}}},
        },
    },
    {
        "name": "review_render_report",
        "description": "Decode a structured JSON or plain-text report and render bilingual EN/ZH Markdown with file line links.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_report": {"type": "string"},
                "report": {"type": "object"},
                "locale": {"type": "string", "enum": ["en", "zh"], "default": "en"},
            },
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "review_parse_diff":
        if not isinstance(args.get("diff_text"), str):
            return {"ok": False, "error": "diff_text string is required."}
        return parse_unified_diff(args["diff_text"])
    if name == "review_build_scope":
        return build_review_scope(
            str(args.get("mode", "")),
            ref=args.get("ref") if isinstance(args.get("ref"), str) else None,
            instructions=str(args.get("instructions", "")),
        )
    if name == "review_run_lenses":
        if not isinstance(args.get("diff_text"), str):
            return {"ok": False, "error": "diff_text string is required."}
        lenses = args.get("lenses") if isinstance(args.get("lenses"), list) else None
        scope = args.get("scope") if isinstance(args.get("scope"), dict) else None
        return run_multi_lens_review(
            args["diff_text"],
            lenses=lenses,
            locale=str(args.get("locale", "en")),
            scope=scope,
        )
    if name == "review_dedupe_findings":
        findings = args.get("findings")
        if not isinstance(findings, list):
            return {"ok": False, "error": "findings must be a list."}
        return dedupe_findings(findings)
    if name == "review_render_report":
        locale = str(args.get("locale", "en"))
        if isinstance(args.get("report"), dict):
            normalized = args["report"]
            fmt = "structured"
        elif isinstance(args.get("raw_report"), str):
            normalized = parse_external_report(args["raw_report"])
            fmt = normalized["format"]
        else:
            return {"ok": False, "error": "Provide either 'report' object or 'raw_report' string."}
        return {
            "ok": True,
            "plugin": PLUGIN_ID,
            "locale": "zh" if locale.lower().startswith("zh") else "en",
            "format": fmt,
            "markdown": render_report(normalized, locale=locale),
            "verdict": normalized.get("verdict", "needs attention"),
            "finding_count": len(normalized.get("findings", [])),
        }
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Code Review CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON string of tool arguments.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps({"plugin": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, indent=2))
        return 0
    if not ns.tool:
        parser.print_help(sys.stderr)
        return 2
    try:
        parsed_args = json.loads(ns.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"Invalid JSON args: {exc}"}))
        return 2
    if not isinstance(parsed_args, dict):
        print(json.dumps({"ok": False, "error": "Arguments JSON must be an object."}))
        return 2
    response = handle_tool(ns.tool, parsed_args)
    print(json.dumps(response, indent=2, ensure_ascii=False))
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
