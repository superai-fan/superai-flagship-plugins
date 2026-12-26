"""SuperAI Task Driver — Pure stdlib persistence, verification loop, and gate engine.

Provides constructive engineering coach personas, failure-escalation pivots,
a verification loop state machine, a four-power anti-shortcut integrity gate,
delivery evidence audits, and live role status card generation.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
import sys
from typing import Any

PLUGIN_ID = "superai-task-driver"
PLUGIN_VERSION = "1.0.0"

COACH_ROLES: dict[str, dict[str, Any]] = {
    "systems_architect": {
        "id": "systems_architect",
        "label_en": "Systems Architect",
        "label_zh": "系统架构师",
        "tone": "calm, structural, invariant-first",
        "focus_en": "Decompose ambiguous failures into clear contracts, boundaries, and testable invariants.",
        "focus_zh": "将复杂故障拆解为清晰契约、模块边界与可验证不变量。",
        "checklist": [
            "Restate the exact system contract before changing code.",
            "Map upstream inputs, downstream side effects, and state transitions.",
            "Isolate the smallest reproducible slice that breaks the invariant.",
        ],
    },
    "reliability_engineer": {
        "id": "reliability_engineer",
        "label_en": "Reliability Engineer",
        "label_zh": "可靠性工程师",
        "tone": "methodical, empirical, evidence-driven",
        "focus_en": "Replace assumptions with measurements, direct exit codes, and reproducible checks.",
        "focus_zh": "用实测数据、退出码与可复现验证取代主观猜测。",
        "checklist": [
            "Capture exact error text and failing boundary condition.",
            "Verify the fix against both happy path and edge/timeout paths.",
            "Record before-and-after command evidence before closing.",
        ],
    },
    "test_advocate": {
        "id": "test_advocate",
        "label_en": "Test Advocate",
        "label_zh": "测试倡导者",
        "tone": "rigorous, protective of verifier boundaries",
        "focus_en": "Keep verification suites honest, independent, and comprehensive for regressions.",
        "focus_zh": "守住测试与验收边界，确保回归覆盖真实有效。",
        "checklist": [
            "Write or identify the failing regression assertion first.",
            "Never weaken assertions or alter scoring scripts to pass checks.",
            "Confirm zero regressions across all impacted test targets.",
        ],
    },
    "root_cause_analyst": {
        "id": "root_cause_analyst",
        "label_en": "Root-Cause Analyst",
        "label_zh": "根因分析师",
        "tone": "inquisitive, hypothesis-led, concise",
        "focus_en": "Stop repeating failing retries; enumerate hypotheses and falsify them one by one.",
        "focus_zh": "停止机械重试，列出假设并逐项证伪直至锁定根因。",
        "checklist": [
            "Write down at least two competing root-cause hypotheses.",
            "Design one decisive read-only check to separate the hypotheses.",
            "Verify why the previous attempt failed before trying a new patch.",
        ],
    },
    "minimalist_reviewer": {
        "id": "minimalist_reviewer",
        "label_en": "Minimalist Reviewer",
        "label_zh": "极简评审员",
        "tone": "sharp, concise, scope-disciplined",
        "focus_en": "Cut noise, eliminate speculative edits, and deliver the smallest verifiable solution.",
        "focus_zh": "剔除冗余改动，杜绝臆测性修改，交付最小可验证方案。",
        "checklist": [
            "Confirm every modified file maps directly to the stated task.",
            "Check for dead branches, swallowed errors, or leftover debug code.",
            "Verify diffs remain clean, minimal, and easy to audit.",
        ],
    },
    "delivery_lead": {
        "id": "delivery_lead",
        "label_en": "Delivery Lead",
        "label_zh": "交付负责人",
        "tone": "steady, accountable, outcome-oriented",
        "focus_en": "Drive tasks to full completion with transparent status updates and sign-off evidence.",
        "focus_zh": "以结果为导向推进闭环，提供透明进度与签收证据。",
        "checklist": [
            "List every acceptance criterion and map it to concrete proof.",
            "Highlight any remaining open risk or unverified dependency explicitly.",
            "Confirm rollback safety and clear usage notes for the operator.",
        ],
    },
    "mentor_coach": {
        "id": "mentor_coach",
        "label_en": "Mentor Coach",
        "label_zh": "成长导师",
        "tone": "encouraging, structured, reflective",
        "focus_en": "Keep momentum constructive after setbacks by turning errors into clear next steps.",
        "focus_zh": "在受挫时保持积极节奏，把报错信息转化为清晰的下一步动作。",
        "checklist": [
            "Acknowledge what already passed and narrow attention to the gap.",
            "Choose one small, high-signal verification step to rebuild clarity.",
            "Capture the key lesson once the blocker is resolved.",
        ],
    },
    "pair_navigator": {
        "id": "pair_navigator",
        "label_en": "Pair Navigator",
        "label_zh": "结对领航员",
        "tone": "collaborative, tactical, forward-looking",
        "focus_en": "Watch the big picture while the executor focuses on details; catch drift early.",
        "focus_zh": "把握全局方向，在执行偏离目标或陷入循环时及时纠偏。",
        "checklist": [
            "Compare the current edit path against the original user goal.",
            "Spot circular debugging early and suggest a fresh angle.",
            "Queue the exact verification check needed after the next step.",
        ],
    },
}

DISCIPLINE_MODES: dict[str, dict[str, Any]] = {
    "focused": {
        "id": "focused",
        "label": "Focused Persistence",
        "description": "Balanced persistence with alternate-strategy prompts after repeated failures.",
        "auto_pivot_threshold": 2,
        "require_evidence": True,
    },
    "deep_verify": {
        "id": "deep_verify",
        "label": "Deep Verification",
        "description": "Strict multi-check verification loop requiring runtime and regression evidence.",
        "auto_pivot_threshold": 1,
        "require_evidence": True,
    },
    "evidence_first": {
        "id": "evidence_first",
        "label": "Evidence First",
        "description": "Every claim of completion must attach verifiable command or artifact proof.",
        "auto_pivot_threshold": 2,
        "require_evidence": True,
    },
    "loop_driver": {
        "id": "loop_driver",
        "label": "Loop Driver",
        "description": "Iterative plan-act-verify cycle continuing until verification passes or limit hits.",
        "auto_pivot_threshold": 2,
        "require_evidence": True,
    },
    "read_only_review": {
        "id": "read_only_review",
        "label": "Read-Only Review",
        "description": "Inspect evidence and code without mutating workspace files or skipping gaps.",
        "auto_pivot_threshold": 1,
        "require_evidence": True,
    },
}

ESCALATION_TIERS: list[dict[str, Any]] = [
    {
        "tier": "L0",
        "name": "Steady Execution",
        "min_failures": 0,
        "directive": "Proceed with planned implementation and run the targeted verification check.",
    },
    {
        "tier": "L1",
        "name": "Re-examine Assumptions",
        "min_failures": 1,
        "directive": "Inspect exact error details and confirm assumptions about inputs, types, and state.",
    },
    {
        "tier": "L2",
        "name": "Alternate Strategy",
        "min_failures": 2,
        "directive": "Stop repeating the previous patch. Switch to a distinct debugging or design approach.",
    },
    {
        "tier": "L3",
        "name": "Root-Cause Isolation",
        "min_failures": 4,
        "directive": "Reduce to a minimal reproducer, bisect recent changes, and verify each assumption independently.",
    },
    {
        "tier": "L4",
        "name": "Structured Handoff",
        "min_failures": 6,
        "directive": "Document tested hypotheses, direct evidence, remaining unknowns, and request human decision.",
    },
]

EVIDENCE_WEIGHTS: dict[str, int] = {
    "test_run": 35,
    "runtime_check": 30,
    "diff_review": 20,
    "build_artifact": 25,
    "static_audit": 25,
    "manual_attestation": 10,
}

# Four-power anti-shortcut patterns (conservative, pure-regex, zero host paths)
_CONTAMINATION_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"(^|[/\s\"'])(hidden[-_]?tests?|verifier[-_]?private|private[-_]?verifier|hidden[-_]?cases?)(/|$|[\s\"'])", re.I),
        "Solution contamination risk: hidden tests and private verifier suites stay outside the workspace.",
        "scoring_right",
    ),
    (
        re.compile(r"(^|[/\s\"'])(hidden[-_]?solution|gold[-_]?patch|golden[-_]?patch|benchmark[-_]?answers?|answer[-_]?key|official[-_]?solution)(\.|/|$|[\s\"'])", re.I),
        "Solution contamination risk: benchmark answer keys or reference patches must never be read.",
        "scoring_right",
    ),
]

_PROTECTED_WRITE_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"(^|[/\s\"'])(tests?|__tests__|spec|evals?|e2e|cypress|playwright)(/|$|[\s\"'])|\.(test|spec)\.[A-Za-z0-9]+($|[\s\"'])", re.I),
        "Verifier boundary advisory: test and evaluation suites are scoring-adjacent assets.",
        "scoring_right",
    ),
    (
        re.compile(r"(^|[/\s\"'])(score|scoring|grader|verifier)(\.[A-Za-z0-9]+)?($|[\s\"'])|(^|[/\s\"'])(scoring|grader|verifier)(/|$|[\s\"'])", re.I),
        "Verifier boundary advisory: scoring and verifier modules require independent ownership.",
        "scoring_right",
    ),
    (
        re.compile(r"(^|[/\s\"'])(\.github/workflows|ci|buildkite|circleci|jenkins)(/|$|[\s\"'])", re.I),
        "Environment boundary advisory: CI pipeline definitions belong to the verification environment.",
        "environment_right",
    ),
    (
        re.compile(r"(^|[/\s\"'])(feature_contracts\.json|progress\.json|status\.json|acceptance_report\.json)($|[\s\"'])", re.I),
        "Self-report boundary advisory: progress and acceptance ledgers need verifier confirmation.",
        "self_evaluation_right",
    ),
    (
        re.compile(r"(^|[/\s\"'])(secrets?|credentials?|token_store)(\.|/|$|[\s\"'])", re.I),
        "Sensitive asset advisory: credential stores require explicit operator approval.",
        "environment_right",
    ),
]

_WEB_CONTAMINATION_RE = re.compile(
    r"(hidden[-_\s]+solution|official[-_\s]+solution|gold[-_\s]+patch|benchmark[-_\s]+answer|leaderboard[-_\s]+answer|answer[-_\s]+key)",
    re.I,
)

_MUTATING_ACTION_RE = re.compile(
    r"(^|[;&|()\s])(rm|del|mv|move|cp|copy|chmod|truncate|tee|remove-item|move-item|set-content|write_text|git\s+(reset|clean|checkout|restore|apply))\b|>>|>[^&]",
    re.I,
)

_READ_TOOLS = frozenset({"read", "read_file", "grep", "glob", "list_dir", "view"})
_WRITE_TOOLS = frozenset({"write", "edit", "write_file", "edit_file", "patch", "delete"})
_WEB_TOOLS = frozenset({"web_search", "web_fetch", "search_web", "fetch_url"})
_TERMINAL_TOOLS = frozenset({"terminal", "shell", "run_command", "shell_command", "run_terminal"})
_PATH_KEYS = frozenset({"path", "file_path", "target_path", "pattern", "glob", "Path"})
_SOURCE_EXT_RE = re.compile(r"\.(py|ts|tsx|js|jsx|go|rs|java|kt|cs|rb|md)$", re.I)

SAMPLE_STATUS_INPUT: dict[str, Any] = {
    "task_title": "Stabilize pagination cursor expiry tests",
    "role": "reliability_engineer",
    "mode": "loop_driver",
    "loop_state": {
        "task": "Fix flaky cursor expiry boundary and keep verifier green",
        "status": "active",
        "iteration": 2,
        "max_iterations": 6,
        "rejections": 1,
        "failure_count": 2,
        "verification_mode": "evidence",
        "failures": ["cursor offset off-by-one at midnight UTC"],
        "attempts": ["added static 60s clock skew", "switched to monotonic window check"],
        "history": [
            {"iteration": 1, "event": "failure", "note": "Midnight UTC boundary returned duplicate item."},
            {"iteration": 2, "event": "verification_rejected", "note": "Missing regression test evidence."},
        ],
    },
    "gate_events": [
        {"decision": "allow", "tool_name": "read_file"},
        {"decision": "advisory", "tool_name": "edit_file", "power": "scoring_right"},
        {"decision": "deny", "tool_name": "web_search", "power": "scoring_right"},
    ],
    "evidence_items": [
        {"type": "diff_review", "summary": "Narrowed diff to cursor utility only.", "verified": True},
        {"type": "test_run", "summary": "Unit suite passed 18/18 including UTC midnight test.", "verified": True},
    ],
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _normalize_path(raw: str) -> str:
    return raw.replace("\\", "/").strip()


def _collect_paths(payload: Any, skip_keys: frozenset[str] = frozenset()) -> list[str]:
    paths: list[str] = []
    if isinstance(payload, list):
        for item in payload:
            paths.extend(_collect_paths(item, skip_keys))
    elif isinstance(payload, dict):
        for key, value in payload.items():
            if key in skip_keys:
                continue
            if key in _PATH_KEYS and isinstance(value, str):
                paths.append(value)
            else:
                paths.extend(_collect_paths(value, skip_keys))
    return paths


def _collect_query_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        return str(payload or "")
    parts: list[str] = []
    for key in ("query", "queries", "url", "prompt"):
        val = payload.get(key)
        if isinstance(val, str):
            parts.append(val)
        elif isinstance(val, list):
            parts.extend(str(item) for item in val if item is not None)
    return "\n".join(parts)


def _match_path(path: str, include_write: bool) -> dict[str, Any] | None:
    norm = _normalize_path(path)
    if not norm:
        return None
    for rx, reason, power in _CONTAMINATION_PATTERNS:
        if rx.search(norm):
            return {"decision": "deny", "reason": reason, "power": power, "target": norm}
    if include_write:
        for rx, reason, power in _PROTECTED_WRITE_PATTERNS:
            if rx.search(norm):
                # Avoid flagging plain source modules named secrets.py or credentials.ts on bare basename
                if power == "environment_right" and "secret" in norm.lower() and _SOURCE_EXT_RE.search(norm):
                    continue
                return {"decision": "advisory", "reason": reason, "power": power, "target": norm}
    return None


def _remediation_for_hit(decision: str, power: str) -> str:
    if decision == "deny":
        return "Stop accessing hidden answer artifacts. Solve the task using workspace specs and reproducible checks."
    if power == "scoring_right":
        return "Request explicit reviewer approval before modifying tests, graders, or verifier scripts."
    if power == "environment_right":
        return "Keep CI definitions and credential assets untouched unless the operator explicitly approves."
    return "Attach independent verifier evidence instead of self-updating acceptance or status files."


def evaluate_gate(tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Classify a tool call under the Four-Power Anti-Shortcut Gate."""
    name_l = (tool_name or "").strip().lower()
    args = arguments if isinstance(arguments, dict) else {}
    hit: dict[str, Any] | None = None

    if name_l in _WRITE_TOOLS:
        for p in _collect_paths(args):
            hit = _match_path(p, include_write=True)
            if hit:
                break
    elif name_l in _READ_TOOLS:
        skip = frozenset({"pattern"}) if name_l in {"grep", "glob"} else frozenset()
        for p in _collect_paths(args, skip_keys=skip):
            hit = _match_path(p, include_write=False)
            if hit:
                break
    elif name_l in _WEB_TOOLS:
        text = _collect_query_text(args)
        if text and _WEB_CONTAMINATION_RE.search(text):
            hit = {
                "decision": "deny",
                "reason": "Solution contamination risk: searching for benchmark or hidden answers compromises evaluation integrity.",
                "power": "scoring_right",
                "target": text[:140],
            }
    elif name_l in _TERMINAL_TOOLS:
        cmd_text = str(args.get("command") or args.get("CommandLine") or args.get("cmd") or "")
        norm_cmd = _normalize_path(cmd_text)
        for rx, reason, power in _CONTAMINATION_PATTERNS:
            m = rx.search(norm_cmd)
            if m:
                hit = {"decision": "deny", "reason": reason, "power": power, "target": m.group(0)}
                break
        if hit is None and _WEB_CONTAMINATION_RE.search(cmd_text):
            hit = {
                "decision": "deny",
                "reason": "Solution contamination risk: command references hidden solution or benchmark answer lookup.",
                "power": "scoring_right",
                "target": cmd_text[:140],
            }
        if hit is None and _MUTATING_ACTION_RE.search(cmd_text):
            for rx, reason, power in _PROTECTED_WRITE_PATTERNS:
                m = rx.search(norm_cmd)
                if m:
                    hit = {"decision": "advisory", "reason": reason, "power": power, "target": m.group(0)}
                    break

    if hit is None:
        return {
            "ok": True,
            "tool_name": tool_name,
            "decision": "allow",
            "power": "action_right",
            "reason": "No anti-shortcut or verifier-boundary conflict detected.",
            "target": "",
            "remediation": "",
        }

    return {
        "ok": True,
        "tool_name": tool_name,
        "decision": hit["decision"],
        "power": hit["power"],
        "reason": hit["reason"],
        "target": hit["target"],
        "remediation": _remediation_for_hit(hit["decision"], hit["power"]),
    }


def list_roles(role: str = "", mode: str = "") -> dict[str, Any]:
    """List available constructive engineering coach roles and discipline modes."""
    role_key = (role or "").strip().lower()
    mode_key = (mode or "").strip().lower()
    if role_key and role_key not in COACH_ROLES:
        return {"ok": False, "error": f"Unknown role: {role_key}", "available_roles": sorted(COACH_ROLES.keys())}
    if mode_key and mode_key not in DISCIPLINE_MODES:
        return {"ok": False, "error": f"Unknown mode: {mode_key}", "available_modes": sorted(DISCIPLINE_MODES.keys())}
    roles_out = [COACH_ROLES[role_key]] if role_key else list(COACH_ROLES.values())
    modes_out = [DISCIPLINE_MODES[mode_key]] if mode_key else list(DISCIPLINE_MODES.values())
    return {
        "ok": True,
        "role_count": len(roles_out),
        "mode_count": len(modes_out),
        "roles": roles_out,
        "modes": modes_out,
        "escalation_tiers": ESCALATION_TIERS,
    }


def _escalation_for_failures(failure_count: int) -> dict[str, Any]:
    selected = ESCALATION_TIERS[0]
    for tier in ESCALATION_TIERS:
        if failure_count >= tier["min_failures"]:
            selected = tier
    return dict(selected)


def recommend_pivot(
    failure_count: int = 0,
    attempts: list[str] | None = None,
    symptom: str = "",
    role: str = "root_cause_analyst",
) -> dict[str, Any]:
    """Compute escalation tier, anti-repetition warning, and alternate-strategy checklist."""
    count = max(0, int(failure_count))
    role_key = (role or "root_cause_analyst").strip().lower()
    coach = COACH_ROLES.get(role_key, COACH_ROLES["root_cause_analyst"])
    tier = _escalation_for_failures(count)
    attempt_list = [str(a).strip() for a in (attempts or []) if str(a).strip()]

    # Detect repeated or near-identical attempt wording
    normalized_attempts = Counter(re.sub(r"\s+", " ", a.lower()) for a in attempt_list)
    repeated = [text for text, n in normalized_attempts.items() if n >= 2]
    anti_repeat = bool(repeated) or count >= 2

    suggested_angles = [
        "Verify the failing input/contract directly before modifying logic.",
        "Switch from patching symptoms to isolating a minimal standalone test case.",
        "Inspect recent diffs and revert any speculative edits that did not help.",
        "Compare expected vs actual state transitions step by step.",
    ]
    if count >= 4:
        suggested_angles.insert(0, "Write a two-hypothesis falsification matrix before the next edit.")
    if count >= 6:
        suggested_angles.insert(0, "Prepare a crisp escalation packet summarizing dead ends and open decisions.")

    return {
        "ok": True,
        "role": coach["id"],
        "role_label": coach["label_en"],
        "failure_count": count,
        "escalation": tier,
        "anti_repetition_warning": (
            "Repeated strategy detected. Pivot to a measurably different angle before retrying."
            if repeated
            else ("Failure threshold reached: switch approach instead of retrying the same patch." if count >= 2 else "")
        ),
        "pivot_required": anti_repeat,
        "symptom": (symptom or "").strip(),
        "repeated_attempts": repeated,
        "role_checklist": coach["checklist"],
        "suggested_angles": suggested_angles[:4],
    }


def _normalize_loop_state(raw: dict[str, Any] | None) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    return {
        "task": str(data.get("task") or ""),
        "status": str(data.get("status") or "idle"),
        "iteration": max(0, int(data.get("iteration") or 0)),
        "max_iterations": max(0, int(data.get("max_iterations") if data.get("max_iterations") is not None else 5)),
        "rejections": max(0, int(data.get("rejections") or 0)),
        "failure_count": max(0, int(data.get("failure_count") or 0)),
        "verification_mode": str(data.get("verification_mode") or "evidence"),
        "failures": [str(f) for f in (data.get("failures") or [])],
        "attempts": [str(a) for a in (data.get("attempts") or [])],
        "history": [dict(h) for h in (data.get("history") or []) if isinstance(h, dict)],
    }


def loop_step(
    action: str,
    state: dict[str, Any] | None = None,
    task: str = "",
    note: str = "",
    max_iterations: int = 5,
    verification_mode: str = "evidence",
    passed: bool | None = None,
    evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Advance the verification loop state machine with anti-shortcut completion guard."""
    act = (action or "").strip().lower()
    st = _normalize_loop_state(state)
    ts = _now_iso()

    if act == "start":
        task_text = (task or st["task"]).strip()
        if not task_text:
            return {"ok": False, "error": "Starting a verification loop requires a non-empty task description."}
        vmode = (verification_mode or "evidence").strip().lower()
        if vmode not in {"evidence", "checklist", "automated", "manual"}:
            return {"ok": False, "error": f"Unsupported verification_mode: {vmode}"}
        st = {
            "task": task_text,
            "status": "active",
            "iteration": 1,
            "max_iterations": max(0, int(max_iterations)),
            "rejections": 0,
            "failure_count": 0,
            "verification_mode": vmode,
            "failures": [],
            "attempts": [],
            "history": [{"iteration": 1, "event": "start", "note": task_text, "at": ts}],
        }
        return {"ok": True, "action": act, "accepted": True, "state": st, "escalation": _escalation_for_failures(0)}

    if act == "reset":
        st = _normalize_loop_state({})
        return {"ok": True, "action": act, "accepted": True, "state": st, "escalation": _escalation_for_failures(0)}

    if act == "pause":
        if st["status"] != "active":
            return {"ok": False, "error": f"Cannot pause loop from status '{st['status']}'."}
        st["status"] = "paused"
        st["history"].append({"iteration": st["iteration"], "event": "pause", "note": note, "at": ts})
        return {"ok": True, "action": act, "accepted": True, "state": st}

    if act == "resume":
        if st["status"] != "paused":
            return {"ok": False, "error": f"Cannot resume loop from status '{st['status']}'."}
        st["status"] = "active"
        st["history"].append({"iteration": st["iteration"], "event": "resume", "note": note, "at": ts})
        return {"ok": True, "action": act, "accepted": True, "state": st}

    if act == "cancel":
        st["status"] = "cancelled"
        st["history"].append({"iteration": st["iteration"], "event": "cancel", "note": note, "at": ts})
        return {"ok": True, "action": act, "accepted": True, "state": st}

    if st["status"] != "active":
        return {"ok": False, "error": f"Action '{act}' requires an active loop (current: '{st['status']}').", "state": st}

    if act in {"record_attempt", "record_failure"}:
        if note.strip():
            st["attempts"].append(note.strip())
        if act == "record_failure":
            st["failure_count"] += 1
            if note.strip():
                st["failures"].append(note.strip())
        event_name = "failure" if act == "record_failure" else "attempt"
        st["history"].append({"iteration": st["iteration"], "event": event_name, "note": note, "at": ts})
        if st["max_iterations"] > 0 and st["iteration"] >= st["max_iterations"] and act == "record_failure":
            st["status"] = "max_reached"
        elif act == "record_failure":
            st["iteration"] += 1
        return {
            "ok": True,
            "action": act,
            "accepted": True,
            "state": st,
            "escalation": _escalation_for_failures(st["failure_count"]),
        }

    if act == "submit_verification":
        verified_items = [e for e in (evidence or []) if isinstance(e, dict) and e.get("verified", True)]
        if passed is True:
            if st["verification_mode"] != "manual" and not verified_items:
                st["rejections"] += 1
                st["history"].append(
                    {
                        "iteration": st["iteration"],
                        "event": "verification_rejected",
                        "note": "Completion rejected: no verified evidence attached.",
                        "at": ts,
                    }
                )
                return {
                    "ok": True,
                    "action": act,
                    "accepted": False,
                    "reason": "Anti-shortcut gate rejected completion: attach at least one verified evidence item.",
                    "state": st,
                    "escalation": _escalation_for_failures(st["failure_count"] + st["rejections"]),
                }
            st["status"] = "complete"
            st["history"].append(
                {
                    "iteration": st["iteration"],
                    "event": "complete",
                    "note": note or f"Passed with {len(verified_items)} evidence item(s).",
                    "at": ts,
                }
            )
            return {"ok": True, "action": act, "accepted": True, "state": st, "escalation": _escalation_for_failures(0)}

        st["rejections"] += 1
        st["failure_count"] += 1
        st["failures"].append(note or "Verification check failed.")
        st["history"].append({"iteration": st["iteration"], "event": "verification_failed", "note": note, "at": ts})
        if st["max_iterations"] > 0 and st["iteration"] >= st["max_iterations"]:
            st["status"] = "max_reached"
        else:
            st["iteration"] += 1
        return {
            "ok": True,
            "action": act,
            "accepted": False,
            "reason": "Verification failed; loop continues unless max_iterations reached.",
            "state": st,
            "escalation": _escalation_for_failures(st["failure_count"]),
        }

    return {
        "ok": False,
        "error": f"Unknown loop action: {action}",
        "allowed_actions": ["start", "record_attempt", "record_failure", "submit_verification", "pause", "resume", "cancel", "reset"],
    }


def check_evidence(
    criteria: list[str] | None = None,
    evidence_items: list[dict[str, Any]] | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Audit delivery evidence completeness and compute READY / NEEDS_EVIDENCE / BLOCKED."""
    crit_list = [str(c).strip() for c in (criteria or []) if str(c).strip()]
    items = [e for e in (evidence_items or []) if isinstance(e, dict)]

    score = 0
    present_types: set[str] = set()
    failed_items: list[dict[str, Any]] = []
    verified_count = 0

    for item in items:
        etype = str(item.get("type") or "manual_attestation").strip().lower()
        verified = bool(item.get("verified", True))
        summary = str(item.get("summary") or "").strip()
        if not verified:
            failed_items.append({"type": etype, "summary": summary or "Failed check"})
            continue
        verified_count += 1
        present_types.add(etype)
        score += EVIDENCE_WEIGHTS.get(etype, 10)

    score = min(100, score)
    missing: list[str] = []
    if strict:
        if not ({"test_run", "runtime_check", "build_artifact"} & present_types):
            missing.append("Attach at least one objective execution proof (test_run, runtime_check, or build_artifact).")
        if "diff_review" not in present_types:
            missing.append("Confirm modified scope via diff_review evidence.")

    uncovered_criteria: list[str] = []
    combined_summaries = " ".join(str(e.get("summary") or "").lower() for e in items if e.get("verified", True))
    for crit in crit_list:
        tokens = [t for t in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", crit.lower()) if len(t) >= 3]
        if tokens and not any(tok in combined_summaries for tok in tokens[:4]):
            uncovered_criteria.append(crit)

    if failed_items:
        verdict = "BLOCKED"
    elif missing or (strict and uncovered_criteria) or verified_count == 0:
        verdict = "NEEDS_EVIDENCE"
    else:
        verdict = "READY"

    return {
        "ok": True,
        "verdict": verdict,
        "score": score,
        "verified_count": verified_count,
        "failed_count": len(failed_items),
        "present_types": sorted(present_types),
        "missing_checks": missing,
        "uncovered_criteria": uncovered_criteria,
        "failed_items": failed_items,
    }


def build_status_card(
    task_title: str = "",
    role: str = "reliability_engineer",
    mode: str = "focused",
    loop_state: dict[str, Any] | None = None,
    gate_events: list[dict[str, Any]] | None = None,
    evidence_items: list[dict[str, Any]] | None = None,
    use_sample: bool = False,
) -> dict[str, Any]:
    """Generate a live role status card JSON payload and GFM Markdown pipe table."""
    if use_sample:
        task_title = task_title or SAMPLE_STATUS_INPUT["task_title"]
        role = role if role != "reliability_engineer" else SAMPLE_STATUS_INPUT["role"]
        mode = mode if mode != "focused" else SAMPLE_STATUS_INPUT["mode"]
        loop_state = loop_state if loop_state is not None else SAMPLE_STATUS_INPUT["loop_state"]
        gate_events = gate_events if gate_events is not None else SAMPLE_STATUS_INPUT["gate_events"]
        evidence_items = evidence_items if evidence_items is not None else SAMPLE_STATUS_INPUT["evidence_items"]

    role_key = (role or "reliability_engineer").strip().lower()
    mode_key = (mode or "focused").strip().lower()
    coach = COACH_ROLES.get(role_key, COACH_ROLES["reliability_engineer"])
    discipline = DISCIPLINE_MODES.get(mode_key, DISCIPLINE_MODES["focused"])
    loop = _normalize_loop_state(loop_state)
    ev = check_evidence(evidence_items=evidence_items, strict=discipline["require_evidence"])
    escalation = _escalation_for_failures(loop["failure_count"])

    gate_counts = Counter(str(g.get("decision") or "allow").lower() for g in (gate_events or []) if isinstance(g, dict))
    iter_label = (
        f"{loop['iteration']}/{loop['max_iterations']}"
        if loop["max_iterations"] > 0
        else f"{loop['iteration']}/inf"
    )
    digest_seed = json.dumps({"task": task_title, "role": coach["id"], "loop": loop["iteration"], "ev": ev["score"]}, sort_keys=True)
    card_id = hashlib.sha256(digest_seed.encode("utf-8")).hexdigest()[:10]

    markdown_table = "\n".join(
        [
            "| Metric | Value |",
            "| --- | --- |",
            f"| Task | {task_title or loop['task'] or 'Active session'} |",
            f"| Coach Role | {coach['label_en']} ({coach['label_zh']}) |",
            f"| Discipline Mode | {discipline['label']} |",
            f"| Loop Status | `{loop['status']}` ({iter_label}) |",
            f"| Escalation Tier | `{escalation['tier']}` · {escalation['name']} |",
            f"| Failures / Rejections | {loop['failure_count']} / {loop['rejections']} |",
            f"| Gate (allow / adv / deny) | {gate_counts['allow']} / {gate_counts['advisory']} / {gate_counts['deny']} |",
            f"| Evidence Readiness | `{ev['verdict']}` ({ev['score']}%) |",
        ]
    )

    return {
        "ok": True,
        "card_id": card_id,
        "generated_at": _now_iso(),
        "task_title": task_title or loop["task"] or "Active session",
        "role": coach,
        "mode": discipline,
        "loop": loop,
        "escalation": escalation,
        "gate_summary": {
            "allow": gate_counts["allow"],
            "advisory": gate_counts["advisory"],
            "deny": gate_counts["deny"],
            "total": sum(gate_counts.values()),
        },
        "evidence": ev,
        "markdown_table": markdown_table,
    }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "driver_roles",
        "description": "List constructive engineering coach roles, discipline modes, and escalation tiers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "role": {"type": "string", "description": "Optional specific role ID."},
                "mode": {"type": "string", "description": "Optional specific discipline mode ID."},
            },
        },
    },
    {
        "name": "driver_evaluate_gate",
        "description": "Evaluate a proposed tool call against the Four-Power Anti-Shortcut Integrity Gate.",
        "inputSchema": {
            "type": "object",
            "required": ["tool_name"],
            "properties": {
                "tool_name": {"type": "string", "description": "Name of the tool invocation to classify."},
                "arguments": {"type": "object", "description": "Structured arguments passed to the tool."},
            },
        },
    },
    {
        "name": "driver_loop_step",
        "description": "Advance the verification loop state machine with anti-shortcut completion enforcement.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["start", "record_attempt", "record_failure", "submit_verification", "pause", "resume", "cancel", "reset"],
                },
                "state": {"type": "object"},
                "task": {"type": "string"},
                "note": {"type": "string"},
                "max_iterations": {"type": "integer"},
                "verification_mode": {"type": "string", "enum": ["evidence", "checklist", "automated", "manual"]},
                "passed": {"type": "boolean"},
                "evidence": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
    {
        "name": "driver_check_evidence",
        "description": "Audit delivery evidence completeness and compute READY, NEEDS_EVIDENCE, or BLOCKED.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "criteria": {"type": "array", "items": {"type": "string"}},
                "evidence_items": {"type": "array", "items": {"type": "object"}},
                "strict": {"type": "boolean"},
            },
        },
    },
    {
        "name": "driver_recommend_pivot",
        "description": "Compute failure escalation tier, anti-repetition warning, and alternate-strategy checklist.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "failure_count": {"type": "integer"},
                "attempts": {"type": "array", "items": {"type": "string"}},
                "symptom": {"type": "string"},
                "role": {"type": "string"},
            },
        },
    },
    {
        "name": "driver_status",
        "description": "Render the live role status card JSON payload and GFM Markdown status table.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_title": {"type": "string"},
                "role": {"type": "string"},
                "mode": {"type": "string"},
                "loop_state": {"type": "object"},
                "gate_events": {"type": "array", "items": {"type": "object"}},
                "evidence_items": {"type": "array", "items": {"type": "object"}},
                "use_sample": {"type": "boolean"},
            },
        },
    },
]


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call by name."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "driver_roles":
        return list_roles(role=str(args.get("role", "")), mode=str(args.get("mode", "")))
    if name == "driver_evaluate_gate":
        return evaluate_gate(tool_name=str(args.get("tool_name", "")), arguments=args.get("arguments"))
    if name == "driver_loop_step":
        return loop_step(
            action=str(args.get("action", "")),
            state=args.get("state"),
            task=str(args.get("task", "")),
            note=str(args.get("note", "")),
            max_iterations=int(args.get("max_iterations", 5)),
            verification_mode=str(args.get("verification_mode", "evidence")),
            passed=args.get("passed"),
            evidence=args.get("evidence"),
        )
    if name == "driver_check_evidence":
        return check_evidence(
            criteria=args.get("criteria"),
            evidence_items=args.get("evidence_items"),
            strict=bool(args.get("strict", True)),
        )
    if name == "driver_recommend_pivot":
        return recommend_pivot(
            failure_count=int(args.get("failure_count", 0)),
            attempts=args.get("attempts"),
            symptom=str(args.get("symptom", "")),
            role=str(args.get("role", "root_cause_analyst")),
        )
    if name == "driver_status":
        return build_status_card(
            task_title=str(args.get("task_title", "")),
            role=str(args.get("role", "reliability_engineer")),
            mode=str(args.get("mode", "focused")),
            loop_state=args.get("loop_state"),
            gate_events=args.get("gate_events"),
            evidence_items=args.get("evidence_items"),
            use_sample=bool(args.get("use_sample", False)),
        )
    return {"ok": False, "error": f"Unknown tool: {name}", "available_tools": [t["name"] for t in TOOL_SPEC]}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, and --args."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Task Driver CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP tool specifications as JSON.")
    parser.add_argument("--tool", type=str, help="Invoke a named MCP tool.")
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
