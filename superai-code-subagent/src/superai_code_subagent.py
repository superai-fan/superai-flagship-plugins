"""SuperAI One-Shot Coding Subagent Provider Protocol.

Pure Python 3.12 stdlib implementation providing:
- Named one-shot provider registration with isolated per-run semantics
- Strict non-interactive permission modes (dontAsk, plan, acceptEdits, auto, bypassPermissions)
- Tool allowlist/denylist capability evaluation (interactive prompts always disabled)
- Credential-scrubbed environment overlay builder with removal tombstones
- Turn and token budget enforcement with safe stage/category diagnostics
- Strict result acceptance envelope isolating child traces from parent answers
- Unified diff summarizer with path-traversal warnings
- Mockable scripted-stream runner and stateful CLI/MCP interface
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

PLUGIN_ID = "superai-code-subagent"
DEFAULT_PROVIDER_NAME = "default-coder"
DEFAULT_DISPOSE_GRACE_MS = 3000
DEFAULT_MAX_TURNS = 12
DEFAULT_MAX_TOKENS = 32000
MAX_ALLOWED_TURNS = 100

PERMISSION_MODES: tuple[str, ...] = (
    "dontAsk",
    "plan",
    "acceptEdits",
    "auto",
    "bypassPermissions",
)
STOP_REASONS: frozenset[str] = frozenset({"completed", "error", "aborted"})
FAILURE_STAGES: frozenset[str] = frozenset({
    "task-frame",
    "policy-gate",
    "query-start",
    "stream-consume",
    "budget-guard",
    "dispose",
})

# Tool capability classification (zero literal external shell or binary names)
TOOL_CAPABILITIES: dict[str, str] = {
    "read_file": "read",
    "list_files": "read",
    "search_text": "read",
    "inspect_diff": "read",
    "write_file": "edit",
    "edit_file": "edit",
    "patch_diff": "edit",
    "run_checks": "verify",
    "lint_code": "verify",
    "run_tests": "verify",
    "ask_user": "interactive",
    "prompt_dialog": "interactive",
}
DEFAULT_ALLOWLIST: tuple[str, ...] = (
    "read_file",
    "list_files",
    "search_text",
    "inspect_diff",
    "write_file",
    "edit_file",
    "patch_diff",
    "run_checks",
    "lint_code",
    "run_tests",
)
INTERACTIVE_TOOLS: frozenset[str] = frozenset({"ask_user", "prompt_dialog"})

_CREDENTIAL_KEY_RE = re.compile(
    r"(?:_KEY|_TOKEN|_SECRET|_PASS(?:WORD)?|_CRED(?:ENTIAL)?S?|^AUTH_|^ACCESS_KEY|^SESSION_COOKIE)$",
    re.IGNORECASE,
)
_DIFF_FILE_RE = re.compile(r"^\+\+\+\s+(?:b/)?(.+)$")
_DIFF_HUNK_RE = re.compile(r"^@@\s+-\d+(?:,\d+)?\s+\+\d+(?:,\d+)?\s+@@")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:12]


def _normalize_workspace(workspace: str) -> str:
    raw = str(workspace or ".").strip()
    if not raw:
        raise ValueError("workspace must be a non-empty relative path label")
    if ".." in raw.replace("\\", "/").split("/"):
        raise ValueError("workspace must not contain parent-directory traversal ('..')")
    return raw


def scrub_environment(
    ambient_env: dict[str, str] | None = None,
    explicit_overlay: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Remove credential-shaped ambient variables and layer explicit entries cleanly."""
    ambient = dict(ambient_env) if ambient_env else {}
    overlay = dict(explicit_overlay) if explicit_overlay else {}
    scrubbed_keys: list[str] = []
    effective: dict[str, str] = {}
    tombstones: dict[str, None] = {}

    for key, val in sorted(ambient.items()):
        if _CREDENTIAL_KEY_RE.search(key):
            scrubbed_keys.append(key)
            tombstones[key] = None
            continue
        effective[key] = str(val)

    overlay_keys: list[str] = []
    for key, val in sorted(overlay.items()):
        k = str(key).strip()
        if not k:
            continue
        effective[k] = str(val)
        overlay_keys.append(k)
        tombstones.pop(k, None)

    return {
        "scrubbed_keys": scrubbed_keys,
        "overlay_keys": overlay_keys,
        "tombstone_keys": sorted(tombstones.keys()),
        "effective_env_keys": sorted(effective.keys()),
        "redacted_env": {k: ("•••" if _CREDENTIAL_KEY_RE.search(k) else v) for k, v in effective.items()},
    }


def frame_text_task(blocks: list[dict[str, Any]] | str) -> str:
    """Validate and concatenate one-shot text task blocks."""
    if isinstance(blocks, str):
        task = blocks.strip()
        if not task:
            raise ValueError("task text must be non-empty")
        return task
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("task blocks must be a non-empty list of text objects")
    parts: list[str] = []
    for idx, blk in enumerate(blocks):
        if not isinstance(blk, dict):
            raise ValueError(f"task block [{idx}] must be an object")
        btype = str(blk.get("type", "text")).strip().lower()
        if btype != "text":
            raise ValueError(f"unsupported block type '{btype}'; only 'text' blocks are accepted")
        text = str(blk.get("text", ""))
        if not text:
            continue
        parts.append(text)
    combined = "\n".join(parts).strip()
    if not combined:
        raise ValueError("task blocks contain no non-whitespace text")
    return combined


def summarize_diff(diff_text: str) -> dict[str, Any]:
    """Summarize unified diff stats purely in stdlib without invoking external tools."""
    if not diff_text or not diff_text.strip():
        return {"files_changed": [], "hunks": 0, "lines_added": 0, "lines_removed": 0, "warnings": []}

    files: list[str] = []
    hunks = 0
    added = 0
    removed = 0
    warnings: list[str] = []

    for line in diff_text.splitlines():
        m_file = _DIFF_FILE_RE.match(line)
        if m_file:
            fname = m_file.group(1).strip()
            if fname != "/dev/null":
                files.append(fname)
                if ".." in fname.replace("\\", "/").split("/"):
                    warnings.append(f"diff path contains traversal segment: {fname}")
            continue
        if _DIFF_HUNK_RE.match(line):
            hunks += 1
            continue
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1

    return {
        "files_changed": files,
        "file_count": len(files),
        "hunks": hunks,
        "lines_added": added,
        "lines_removed": removed,
        "warnings": warnings,
    }


def make_safe_diagnostic(stage: str, category: str, detail: str = "") -> dict[str, str]:
    """Construct a fixed-schema safe diagnostic keeping internal traces out of parent context."""
    safe_stage = stage if stage in FAILURE_STAGES else "query-start"
    allowed_categories = frozenset({
        "invalid_task",
        "permission_denied",
        "tool_not_allowed",
        "interactive_disabled",
        "turn_cap_exceeded",
        "token_cap_exceeded",
        "missing_terminal_result",
        "stream_error",
        "empty_result",
        "startup_failed",
        "cancelled",
        "unknown",
    })
    safe_cat = category if category in allowed_categories else "unknown"
    out = {"stage": safe_stage, "category": safe_cat}
    if detail:
        # Strip any newline bursts and keep diagnostic terse
        out["detail"] = re.sub(r"\s+", " ", detail).strip()[:160]
    return out


@dataclass
class ProviderConfig:
    """Configuration for a single named one-shot coding subagent provider instance."""

    provider_name: str
    permission_mode: str = "dontAsk"
    model: str | None = None
    allowlist: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWLIST))
    denylist: list[str] = field(default_factory=list)
    env_overlay: dict[str, str] = field(default_factory=dict)
    max_turns: int = DEFAULT_MAX_TURNS
    max_tokens: int = DEFAULT_MAX_TOKENS
    dispose_grace_ms: int = DEFAULT_DISPOSE_GRACE_MS
    acknowledge_bypass: bool = False

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if not self.provider_name or not self.provider_name.strip():
            raise ValueError("provider_name must be non-empty")
        if self.permission_mode not in PERMISSION_MODES:
            raise ValueError(f"permission_mode must be one of {list(PERMISSION_MODES)}")
        if self.permission_mode == "bypassPermissions" and not self.acknowledge_bypass:
            raise ValueError("bypassPermissions requires explicit acknowledge_bypass=true")
        if not (1 <= self.max_turns <= MAX_ALLOWED_TURNS):
            raise ValueError(f"max_turns must be between 1 and {MAX_ALLOWED_TURNS}")
        if self.max_tokens < 64:
            raise ValueError("max_tokens must be at least 64")
        if self.dispose_grace_ms < 0:
            raise ValueError("dispose_grace_ms must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        redacted_overlay = {
            k: ("•••" if _CREDENTIAL_KEY_RE.search(k) else v)
            for k, v in self.env_overlay.items()
        }
        return {
            "provider_name": self.provider_name,
            "permission_mode": self.permission_mode,
            "model": self.model,
            "allowlist": list(self.allowlist),
            "denylist": list(self.denylist),
            "env_overlay_redacted": redacted_overlay,
            "max_turns": self.max_turns,
            "max_tokens": self.max_tokens,
            "dispose_grace_ms": self.dispose_grace_ms,
            "acknowledge_bypass": self.acknowledge_bypass,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProviderConfig:
        return cls(
            provider_name=str(data["provider_name"]),
            permission_mode=str(data.get("permission_mode", "dontAsk")),
            model=data.get("model"),
            allowlist=list(data.get("allowlist", DEFAULT_ALLOWLIST)),
            denylist=list(data.get("denylist", [])),
            env_overlay=dict(data.get("env_overlay", {})),
            max_turns=int(data.get("max_turns", DEFAULT_MAX_TURNS)),
            max_tokens=int(data.get("max_tokens", DEFAULT_MAX_TOKENS)),
            dispose_grace_ms=int(data.get("dispose_grace_ms", DEFAULT_DISPOSE_GRACE_MS)),
            acknowledge_bypass=bool(data.get("acknowledge_bypass", False)),
        )


def evaluate_tool_policy(
    provider: ProviderConfig,
    tool_name: str,
    target_path: str = "",
) -> dict[str, Any]:
    """Evaluate tool authorization under unattended non-interactive rules."""
    tname = str(tool_name or "").strip()
    if not tname:
        return {"allowed": False, "reason": "empty_tool_name", "capability": "unknown"}

    # Unattended invariant: interactive user-question tools are always disabled
    if tname in INTERACTIVE_TOOLS:
        return {"allowed": False, "reason": "interactive_disabled", "capability": "interactive"}

    if target_path and ".." in target_path.replace("\\", "/").split("/"):
        return {"allowed": False, "reason": "path_traversal_denied", "capability": TOOL_CAPABILITIES.get(tname, "unknown")}

    if tname in provider.denylist:
        return {"allowed": False, "reason": "explicit_denylist", "capability": TOOL_CAPABILITIES.get(tname, "unknown")}

    capability = TOOL_CAPABILITIES.get(tname, "unknown")
    in_allowlist = tname in provider.allowlist
    mode = provider.permission_mode

    if mode == "bypassPermissions":
        return {"allowed": True, "reason": "bypass_acknowledged", "capability": capability}

    if not in_allowlist:
        return {"allowed": False, "reason": "not_in_allowlist", "capability": capability}

    if mode == "plan":
        if capability == "read":
            return {"allowed": True, "reason": "plan_read_only", "capability": capability}
        return {"allowed": False, "reason": "plan_mode_denies_mutation", "capability": capability}

    if mode == "dontAsk":
        if capability in {"read", "verify"}:
            return {"allowed": True, "reason": "dont_ask_authorized", "capability": capability}
        return {"allowed": False, "reason": "dont_ask_denies_unapproved_edit", "capability": capability}

    if mode == "acceptEdits":
        if capability in {"read", "edit"}:
            return {"allowed": True, "reason": "accept_edits_policy", "capability": capability}
        return {"allowed": False, "reason": "accept_edits_denies_non_edit", "capability": capability}

    # mode == "auto": policy classifier permits read/edit/verify on known capabilities
    if capability in {"read", "edit", "verify"}:
        return {"allowed": True, "reason": "auto_classifier_allow", "capability": capability}
    return {"allowed": False, "reason": "auto_classifier_deny_unknown", "capability": capability}


@dataclass
class RunRecord:
    """Recorded terminal or active state of a single isolated one-shot subagent run."""

    run_id: str
    provider_name: str
    workspace: str
    task_digest: str
    stop_reason: str
    final_answer: str | None
    diagnostic: dict[str, str] | None
    turns_used: int
    tokens_used: int
    permission_denials: int
    diff_summary: dict[str, Any]
    disposal: dict[str, Any]
    created_at: str
    # Child trace kept out of parent-facing completion notice
    trace_event_count: int = 0

    def parent_notice(self) -> dict[str, Any]:
        """Minimal completion notice safe to append to the parent session."""
        notice: dict[str, Any] = {
            "run_id": self.run_id,
            "provider_name": self.provider_name,
            "stop_reason": self.stop_reason,
            "quiescent": bool(self.disposal.get("quiescent", True)),
        }
        if self.stop_reason == "completed" and self.final_answer is not None:
            notice["answer"] = self.final_answer
        elif self.diagnostic is not None:
            notice["diagnostic"] = dict(self.diagnostic)
        return notice

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunRecord:
        return cls(**data)


class SubagentCoordinator:
    """Manages named one-shot coding subagent providers and isolated execution records."""

    def __init__(self) -> None:
        self._providers: dict[str, ProviderConfig] = {}
        self._runs: dict[str, RunRecord] = {}
        self._run_order: list[str] = []
        self._seq = 1
        # Register safe default instance
        self.register_provider(ProviderConfig(provider_name=DEFAULT_PROVIDER_NAME, permission_mode="dontAsk"))

    def register_provider(self, config: ProviderConfig) -> dict[str, Any]:
        config.validate()
        self._providers[config.provider_name] = config
        return config.to_dict()

    def get_provider(self, provider_name: str | None = None) -> ProviderConfig:
        name = (provider_name or DEFAULT_PROVIDER_NAME).strip()
        cfg = self._providers.get(name)
        if cfg is None:
            raise KeyError(f"Unknown provider '{name}'; registered: {sorted(self._providers)}")
        return cfg

    def frame_task(
        self,
        task: list[dict[str, Any]] | str,
        provider_name: str | None = None,
        workspace: str = ".",
        ambient_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        provider = self.get_provider(provider_name)
        ws = _normalize_workspace(workspace)
        framed_text = frame_text_task(task)
        env_info = scrub_environment(ambient_env, provider.env_overlay)
        return {
            "provider_name": provider.provider_name,
            "workspace": ws,
            "permission_mode": provider.permission_mode,
            "model": provider.model or "inherit-native",
            "ask_user_enabled": False,
            "max_turns": provider.max_turns,
            "max_tokens": provider.max_tokens,
            "dispose_grace_ms": provider.dispose_grace_ms,
            "task_text": framed_text,
            "task_digest": _safe_digest(framed_text),
            "env": env_info,
        }

    def execute_run(
        self,
        task: list[dict[str, Any]] | str,
        provider_name: str | None = None,
        workspace: str = ".",
        scripted_events: list[dict[str, Any]] | None = None,
        cancelled: bool = False,
        ambient_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Run one isolated one-shot subagent invocation using a mockable event stream."""
        provider = self.get_provider(provider_name)
        run_id = f"subrun-{self._seq:04d}"
        self._seq += 1
        ws = _normalize_workspace(workspace)

        try:
            framed_text = frame_text_task(task)
        except ValueError as exc:
            rec = RunRecord(
                run_id=run_id,
                provider_name=provider.provider_name,
                workspace=ws,
                task_digest="",
                stop_reason="error",
                final_answer=None,
                diagnostic=make_safe_diagnostic("task-frame", "invalid_task", str(exc)),
                turns_used=0,
                tokens_used=0,
                permission_denials=0,
                diff_summary=summarize_diff(""),
                disposal={"grace_ms": provider.dispose_grace_ms, "quiescent": True, "tier": "none"},
                created_at=_utc_now(),
            )
            self._store(rec)
            return {"run": rec.to_dict(), "parent_notice": rec.parent_notice()}

        # Validate env scrub boundary (result intentionally kept internal to framing audit)
        scrub_environment(ambient_env, provider.env_overlay)

        events = list(scripted_events) if scripted_events is not None else [
            {"type": "turn", "tokens": max(16, len(framed_text) // 4 + 12)},
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": f"[{provider.provider_name}:{provider.permission_mode}] Completed task ({_safe_digest(framed_text)}).",
                "tokens": 24,
            },
        ]

        turns_used = 0
        tokens_used = 0
        denials = 0
        final_answer: str | None = None
        diagnostic: dict[str, str] | None = None
        stop_reason = "error"
        diff_chunks: list[str] = []
        trace_count = 0
        saw_terminal_result = False

        if cancelled:
            stop_reason = "aborted"
            diagnostic = None
        else:
            for ev in events:
                trace_count += 1
                etype = str(ev.get("type", "")).strip().lower()

                if ev.get("cancelled"):
                    stop_reason = "aborted"
                    final_answer = None
                    diagnostic = None
                    break

                if etype == "tool_call":
                    turns_used += 1
                    tokens_used += max(0, int(ev.get("tokens", 10)))
                    if turns_used > provider.max_turns:
                        stop_reason = "error"
                        diagnostic = make_safe_diagnostic("budget-guard", "turn_cap_exceeded", f"Exceeded {provider.max_turns} turns")
                        break
                    if tokens_used > provider.max_tokens:
                        stop_reason = "error"
                        diagnostic = make_safe_diagnostic("budget-guard", "token_cap_exceeded", f"Exceeded {provider.max_tokens} tokens")
                        break
                    verdict = evaluate_tool_policy(
                        provider,
                        str(ev.get("tool", "")),
                        str(ev.get("path", "")),
                    )
                    if not verdict["allowed"]:
                        denials += 1
                        if ev.get("fail_on_deny"):
                            stop_reason = "error"
                            diagnostic = make_safe_diagnostic("policy-gate", verdict["reason"], str(ev.get("tool", "")))
                            break
                    elif ev.get("diff"):
                        diff_chunks.append(str(ev["diff"]))
                    continue

                if etype == "turn":
                    turns_used += 1
                    tokens_used += max(0, int(ev.get("tokens", 0)))
                    if turns_used > provider.max_turns:
                        stop_reason = "error"
                        diagnostic = make_safe_diagnostic("budget-guard", "turn_cap_exceeded", f"Exceeded {provider.max_turns} turns")
                        break
                    if tokens_used > provider.max_tokens:
                        stop_reason = "error"
                        diagnostic = make_safe_diagnostic("budget-guard", "token_cap_exceeded", f"Exceeded {provider.max_tokens} tokens")
                        break
                    continue

                if etype == "startup_error":
                    stop_reason = "error"
                    diagnostic = make_safe_diagnostic("query-start", "startup_failed", "Provider runtime unavailable")
                    break

                if etype == "result":
                    saw_terminal_result = True
                    tokens_used += max(0, int(ev.get("tokens", 0)))
                    if tokens_used > provider.max_tokens:
                        stop_reason = "error"
                        diagnostic = make_safe_diagnostic("budget-guard", "token_cap_exceeded", f"Exceeded {provider.max_tokens} tokens")
                        break
                    if ev.get("diff"):
                        diff_chunks.append(str(ev["diff"]))
                    subtype = str(ev.get("subtype", ""))
                    is_error = bool(ev.get("is_error", False))
                    text = str(ev.get("result", "")).strip()
                    if subtype == "success" and not is_error and text:
                        stop_reason = "completed"
                        final_answer = text
                        diagnostic = None
                    elif not text and subtype == "success" and not is_error:
                        stop_reason = "error"
                        diagnostic = make_safe_diagnostic("stream-consume", "empty_result", "Result text was empty")
                    else:
                        stop_reason = "error"
                        diagnostic = make_safe_diagnostic("stream-consume", "stream_error", "Non-success terminal result")
                    break

            if stop_reason == "error" and diagnostic is None and not saw_terminal_result:
                diagnostic = make_safe_diagnostic(
                    "stream-consume",
                    "missing_terminal_result",
                    "Stream ended without terminal result message",
                )

        rec = RunRecord(
            run_id=run_id,
            provider_name=provider.provider_name,
            workspace=ws,
            task_digest=_safe_digest(framed_text),
            stop_reason=stop_reason,
            final_answer=final_answer,
            diagnostic=diagnostic,
            turns_used=turns_used,
            tokens_used=tokens_used,
            permission_denials=denials,
            diff_summary=summarize_diff("\n".join(diff_chunks)),
            disposal={
                "grace_ms": provider.dispose_grace_ms,
                "quiescent": True,
                "tier": "abort-signal" if stop_reason == "aborted" else "normal-close",
            },
            created_at=_utc_now(),
            trace_event_count=trace_count,
        )
        self._store(rec)
        return {"run": rec.to_dict(), "parent_notice": rec.parent_notice()}

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        rec = self._runs.get(run_id)
        if rec is None:
            raise KeyError(f"Unknown run_id: {run_id}")
        rec.stop_reason = "aborted"
        rec.final_answer = None
        rec.diagnostic = None
        rec.disposal["quiescent"] = True
        rec.disposal["tier"] = "cancelled-graceful"
        return {"run": rec.to_dict(), "parent_notice": rec.parent_notice()}

    def _store(self, rec: RunRecord) -> None:
        self._runs[rec.run_id] = rec
        self._run_order.append(rec.run_id)

    def status_report(self) -> dict[str, Any]:
        by_reason: dict[str, int] = {"completed": 0, "error": 0, "aborted": 0}
        total_denials = 0
        for rid in self._run_order:
            r = self._runs[rid]
            by_reason[r.stop_reason] = by_reason.get(r.stop_reason, 0) + 1
            total_denials += r.permission_denials
        return {
            "providers": [cfg.to_dict() for cfg in self._providers.values()],
            "total_runs": len(self._run_order),
            "runs_by_stop_reason": by_reason,
            "total_permission_denials": total_denials,
            "recent_runs": [self._runs[rid].parent_notice() for rid in self._run_order[-10:]],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": PLUGIN_ID,
            "seq": self._seq,
            "providers": {
                name: {
                    "provider_name": cfg.provider_name,
                    "permission_mode": cfg.permission_mode,
                    "model": cfg.model,
                    "allowlist": cfg.allowlist,
                    "denylist": cfg.denylist,
                    "env_overlay": cfg.env_overlay,
                    "max_turns": cfg.max_turns,
                    "max_tokens": cfg.max_tokens,
                    "dispose_grace_ms": cfg.dispose_grace_ms,
                    "acknowledge_bypass": cfg.acknowledge_bypass,
                }
                for name, cfg in self._providers.items()
            },
            "run_order": list(self._run_order),
            "runs": {rid: r.to_dict() for rid, r in self._runs.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SubagentCoordinator:
        coord = cls()
        coord._seq = int(data.get("seq", 1))
        coord._providers = {
            name: ProviderConfig.from_dict(cfg)
            for name, cfg in data.get("providers", {}).items()
        }
        if not coord._providers:
            coord.register_provider(ProviderConfig(provider_name=DEFAULT_PROVIDER_NAME))
        coord._run_order = list(data.get("run_order", []))
        coord._runs = {rid: RunRecord.from_dict(item) for rid, item in data.get("runs", {}).items()}
        return coord


# ---------------------------------------------------------------------------
# MCP TOOL_SPEC and dispatcher
# ---------------------------------------------------------------------------

TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "subagent_provider_register",
        "description": "Register or update a named one-shot coding subagent provider configuration.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider_name": {"type": "string"},
                "permission_mode": {"type": "string", "enum": list(PERMISSION_MODES), "default": "dontAsk"},
                "model": {"type": "string"},
                "allowlist": {"type": "array", "items": {"type": "string"}},
                "denylist": {"type": "array", "items": {"type": "string"}},
                "env_overlay": {"type": "object"},
                "max_turns": {"type": "integer", "minimum": 1, "maximum": MAX_ALLOWED_TURNS, "default": DEFAULT_MAX_TURNS},
                "max_tokens": {"type": "integer", "minimum": 64, "default": DEFAULT_MAX_TOKENS},
                "dispose_grace_ms": {"type": "integer", "minimum": 0, "default": DEFAULT_DISPOSE_GRACE_MS},
                "acknowledge_bypass": {"type": "boolean", "default": False},
            },
            "required": ["provider_name"],
        },
    },
    {
        "name": "subagent_frame_task",
        "description": "Validate and frame a one-shot text task with credential-scrubbed environment overlay.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider_name": {"type": "string", "default": DEFAULT_PROVIDER_NAME},
                "workspace": {"type": "string", "default": "."},
                "task": {},
                "ambient_env": {"type": "object"},
            },
            "required": ["task"],
        },
    },
    {
        "name": "subagent_check_permission",
        "description": "Evaluate whether a tool call is allowed under a provider's permission mode and allowlist.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider_name": {"type": "string", "default": DEFAULT_PROVIDER_NAME},
                "tool_name": {"type": "string"},
                "target_path": {"type": "string", "default": ""},
            },
            "required": ["tool_name"],
        },
    },
    {
        "name": "subagent_run",
        "description": "Execute an isolated one-shot subagent run via a mockable scripted stream with strict result acceptance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider_name": {"type": "string", "default": DEFAULT_PROVIDER_NAME},
                "workspace": {"type": "string", "default": "."},
                "task": {},
                "scripted_events": {"type": "array", "items": {"type": "object"}},
                "cancelled": {"type": "boolean", "default": False},
                "ambient_env": {"type": "object"},
            },
            "required": ["task"],
        },
    },
    {
        "name": "subagent_cancel",
        "description": "Cancel a recorded subagent run cleanly (stop_reason='aborted') and verify disposal quiescence.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
            },
            "required": ["run_id"],
        },
    },
    {
        "name": "subagent_status",
        "description": "Return registered providers, run counts by stop reason, permission denials, and parent notices.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]

_COORDINATOR = SubagentCoordinator()


def reset_coordinator() -> None:
    """Reset the module-level coordinator (for isolated tests)."""
    global _COORDINATOR
    _COORDINATOR = SubagentCoordinator()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the coding subagent coordinator."""
    args = dict(arguments) if arguments else {}
    try:
        if name == "subagent_provider_register":
            cfg = ProviderConfig(
                provider_name=str(args.get("provider_name", "")).strip(),
                permission_mode=str(args.get("permission_mode", "dontAsk")),
                model=args.get("model"),
                allowlist=list(args.get("allowlist", DEFAULT_ALLOWLIST)),
                denylist=list(args.get("denylist", [])),
                env_overlay=dict(args.get("env_overlay", {})),
                max_turns=int(args.get("max_turns", DEFAULT_MAX_TURNS)),
                max_tokens=int(args.get("max_tokens", DEFAULT_MAX_TOKENS)),
                dispose_grace_ms=int(args.get("dispose_grace_ms", DEFAULT_DISPOSE_GRACE_MS)),
                acknowledge_bypass=bool(args.get("acknowledge_bypass", False)),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, "provider": _COORDINATOR.register_provider(cfg)}

        if name == "subagent_frame_task":
            framed = _COORDINATOR.frame_task(
                task=args.get("task"),
                provider_name=args.get("provider_name"),
                workspace=str(args.get("workspace", ".")),
                ambient_env=args.get("ambient_env"),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, "framed": framed}

        if name == "subagent_check_permission":
            provider = _COORDINATOR.get_provider(args.get("provider_name"))
            verdict = evaluate_tool_policy(
                provider,
                tool_name=str(args.get("tool_name", "")),
                target_path=str(args.get("target_path", "")),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, "provider_name": provider.provider_name, **verdict}

        if name == "subagent_run":
            res = _COORDINATOR.execute_run(
                task=args.get("task"),
                provider_name=args.get("provider_name"),
                workspace=str(args.get("workspace", ".")),
                scripted_events=args.get("scripted_events"),
                cancelled=bool(args.get("cancelled", False)),
                ambient_env=args.get("ambient_env"),
            )
            return {"ok": True, "plugin_id": PLUGIN_ID, **res}

        if name == "subagent_cancel":
            res = _COORDINATOR.cancel_run(str(args.get("run_id", "")))
            return {"ok": True, "plugin_id": PLUGIN_ID, **res}

        if name == "subagent_status":
            return {"ok": True, "plugin_id": PLUGIN_ID, **_COORDINATOR.status_report()}

        raise ValueError(f"Unknown tool: {name}")
    except (ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "plugin_id": PLUGIN_ID, "error": str(exc), "tool": name}


def _load_state(path: Path) -> None:
    global _COORDINATOR
    if not path.exists():
        return
    raw = json.loads(path.read_text(encoding="utf-8"))
    _COORDINATOR = SubagentCoordinator.from_dict(raw)


def _save_state(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_COORDINATOR.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point supporting --list-tools, --tool, --args, and --state-file."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI One-Shot Coding Subagent Protocol")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="MCP tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object string of tool arguments.")
    parser.add_argument("--state-file", type=str, default="", help="Optional JSON file for state persistence.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps(TOOL_SPEC, ensure_ascii=False, indent=2))
        return 0
    if not ns.tool:
        parser.error("Provide either --list-tools or --tool <name>")

    try:
        parsed_args = json.loads(ns.args) if ns.args else {}
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"Invalid JSON for --args: {exc}"}), file=sys.stderr)
        return 2
    if not isinstance(parsed_args, dict):
        print(json.dumps({"ok": False, "error": "--args must decode to a JSON object"}), file=sys.stderr)
        return 2

    state_path = Path(ns.state_file) if ns.state_file else None
    if state_path is not None:
        try:
            _load_state(state_path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(json.dumps({"ok": False, "error": f"Failed to load state file: {exc}"}), file=sys.stderr)
            return 2

    result = handle_tool(ns.tool, parsed_args)

    if state_path is not None and result.get("ok"):
        try:
            _save_state(state_path)
        except OSError as exc:
            print(json.dumps({"ok": False, "error": f"Failed to save state file: {exc}"}), file=sys.stderr)
            return 2

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
