"""SuperAI Agent Teams — pure Python stdlib multi-agent team collaboration engine.

Clean-room implementation featuring:
- Captain-led roster with durable member records and owner-declared tool policies
- Two-phase execution lifecycle: staged plan -> approve & run -> halt/resume
- DAG task graph with cycle detection and topological dependency output collection
- Monotonic attempt_id capability fencing and safe reassignment revocation
- Quality-gate verdicts (pass, needs_revision, reject) with structured findings
- Durable generation-scoped direct mailbox and chronological event timeline
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLUGIN_ID = "superai-agent-teams"
PLUGIN_VERSION = "1.0.0"

TASK_STATUSES: tuple[str, ...] = ("pending", "claimed", "in_progress", "completed", "failed", "cancelled")
TERMINAL_STATUSES: frozenset[str] = frozenset({"completed", "failed", "cancelled"})
TASK_KINDS: tuple[str, ...] = (
    "work",
    "requirements",
    "implementation",
    "verification",
    "review",
    "repair",
    "integration",
)
GATE_KINDS: frozenset[str] = frozenset({"requirements", "review"})
REVIEW_VERDICTS: tuple[str, ...] = ("pass", "needs_revision", "reject")
FINDING_SEVERITIES: tuple[str, ...] = ("low", "medium", "high", "blocker")

DEPENDENCY_OUTPUT_MAX_CHARS = 2000
DEPENDENCY_OUTPUTS_TOTAL_MAX_CHARS = 12000

CORE_COORDINATION_TOOLS: tuple[str, ...] = (
    "agent_team_task",
    "agent_team_schedule",
    "agent_team_message",
    "agent_team_status",
)
CAPTAIN_ONLY_TOOLS: frozenset[str] = frozenset({"agent_team_create", "agent_team_member"})

# Owner-declared reusable tool policies (members select by id, never submit raw lists).
TOOL_POLICIES: dict[str, dict[str, Any]] = {
    "researcher": {"mode": "allow", "tools": ["read_file", "search_text", "list_dir"]},
    "implementer": {"mode": "deny", "tools": ["deploy_prod", "delete_workspace"]},
    "reviewer": {"mode": "allow", "tools": ["read_file", "search_text", "diff_view"]},
    "verifier": {"mode": "allow", "tools": ["read_file", "run_tests", "audit_check"]},
}

PROFILE_TEMPLATES: dict[str, dict[str, Any]] = {
    "delivery": {
        "description": "Balanced design -> implement -> review -> verify delivery squad",
        "members": [
            {"name": "architect", "role": "Requirements & contract design", "route": "reasoning-tier", "tool_policy": "researcher"},
            {"name": "builder", "role": "Feature implementation", "route": "coding-tier", "tool_policy": "implementer"},
            {"name": "reviewer", "role": "Independent review & QA", "route": "balanced-tier", "tool_policy": "reviewer"},
        ],
        "tasks": [
            {"seed_id": "req", "subject": "Define requirements & acceptance", "assignee": "architect", "kind": "requirements", "dependencies": []},
            {"seed_id": "impl", "subject": "Implement approved design", "assignee": "builder", "kind": "implementation", "dependencies": ["req"]},
            {"seed_id": "rev", "subject": "Review implementation & gate", "assignee": "reviewer", "kind": "review", "dependencies": ["impl"]},
        ],
    },
    "research": {
        "description": "Parallel research & synthesis team",
        "members": [
            {"name": "analyst-a", "role": "Technical deep dive", "route": "balanced-tier", "tool_policy": "researcher"},
            {"name": "analyst-b", "role": "Risk & tradeoff analysis", "route": "balanced-tier", "tool_policy": "researcher"},
            {"name": "editor", "role": "Synthesis report writer", "route": "reasoning-tier", "tool_policy": "reviewer"},
        ],
        "tasks": [
            {"seed_id": "tech", "subject": "Gather technical findings", "assignee": "analyst-a", "kind": "work", "dependencies": []},
            {"seed_id": "risk", "subject": "Assess risks and edge cases", "assignee": "analyst-b", "kind": "work", "dependencies": []},
            {"seed_id": "synth", "subject": "Consolidate final report", "assignee": "editor", "kind": "integration", "dependencies": ["tech", "risk"]},
        ],
    },
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    out = []
    for ch in value.lower().strip():
        if ch.isalnum() or ch in {"-", "_"}:
            out.append(ch)
        elif ch.isspace():
            out.append("-")
    text = "".join(out).strip("-")
    return text or "team"


def _make_attempt_id(team_id: str, task_id: str, attempt: int) -> str:
    seed = f"{team_id}:{task_id}:{attempt}:{_utc_now()}".encode("utf-8")
    return f"att-{hashlib.sha256(seed).hexdigest()[:12]}"


def _resolve_tool_policy(policy_id: str | None) -> tuple[dict[str, Any] | None, str | None]:
    if not policy_id:
        return None, None
    pid = str(policy_id).strip().lower()
    if pid not in TOOL_POLICIES:
        return None, f"Unknown tool_policy '{pid}'. Available: {sorted(TOOL_POLICIES)}"
    spec = TOOL_POLICIES[pid]
    if spec["mode"] == "allow":
        allowed = sorted(set(spec["tools"]) | set(CORE_COORDINATION_TOOLS))
        denied = sorted(CAPTAIN_ONLY_TOOLS)
        return {"policy_id": pid, "mode": "allow", "allow": allowed, "deny": denied}, None
    denied_set = (set(spec["tools"]) | set(CAPTAIN_ONLY_TOOLS)) - set(CORE_COORDINATION_TOOLS)
    return {"policy_id": pid, "mode": "deny", "allow": list(CORE_COORDINATION_TOOLS), "deny": sorted(denied_set)}, None


def _has_cycle(tasks: dict[str, dict[str, Any]]) -> bool:
    indegree = {tid: 0 for tid in tasks}
    adj: dict[str, list[str]] = {tid: [] for tid in tasks}
    for tid, task in tasks.items():
        for dep in task.get("dependencies", []):
            if dep in tasks:
                adj[dep].append(tid)
                indegree[tid] += 1
    queue = deque(tid for tid, deg in indegree.items() if deg == 0)
    visited = 0
    while queue:
        cur = queue.popleft()
        visited += 1
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    return visited != len(tasks)


def _topo_layers(tasks: dict[str, dict[str, Any]]) -> list[list[str]]:
    indegree = {tid: 0 for tid in tasks}
    adj: dict[str, list[str]] = {tid: [] for tid in tasks}
    for tid, task in tasks.items():
        for dep in task.get("dependencies", []):
            if dep in tasks:
                adj[dep].append(tid)
                indegree[tid] += 1
    current = sorted(tid for tid, deg in indegree.items() if deg == 0)
    layers: list[list[str]] = []
    seen = 0
    while current:
        layers.append(current)
        seen += len(current)
        nxt_level: list[str] = []
        for cur in current:
            for nxt in adj[cur]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    nxt_level.append(nxt)
        current = sorted(nxt_level)
    if seen != len(tasks):
        return []
    return layers


class AgentTeamsEngine:
    """Pure Python stdlib multi-agent team collaboration & DAG scheduler engine."""

    def __init__(self, storage_path: str | Path | None = None) -> None:
        self.teams: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self.timeline: dict[str, list[dict[str, Any]]] = {}
        self._seq: int = 0
        self.storage_path: Path | None = Path(storage_path).resolve() if storage_path else None
        if self.storage_path and self.storage_path.exists():
            self.load_snapshot(self.storage_path)

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def _log_event(self, team_id: str, event_type: str, actor: str, summary: str, meta: dict[str, Any] | None = None) -> None:
        events = self.timeline.setdefault(team_id, [])
        events.append(
            {
                "event_id": self._next_id("evt"),
                "type": event_type,
                "actor": actor,
                "summary": summary,
                "meta": meta or {},
                "timestamp": _utc_now(),
            }
        )
        if len(events) > 200:
            self.timeline[team_id] = events[-200:]

    def snapshot_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": PLUGIN_ID,
            "version": PLUGIN_VERSION,
            "seq": self._seq,
            "teams": self.teams,
            "messages": self.messages,
            "timeline": self.timeline,
        }

    def save_snapshot(self, path: Path | None = None) -> Path:
        target = path or self.storage_path
        if target is None:
            raise ValueError("storage_path is required to persist state")
        resolved = Path(target).resolve()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.snapshot_dict(), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(dir=str(resolved.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, resolved)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return resolved

    def load_snapshot(self, path: Path) -> None:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self._seq = int(raw.get("seq", 0))
        self.teams = dict(raw.get("teams", {}))
        self.messages = dict(raw.get("messages", {}))
        self.timeline = dict(raw.get("timeline", {}))

    def _maybe_persist(self) -> None:
        if self.storage_path is not None:
            self.save_snapshot(self.storage_path)

    def _get_team(self, team_id: str) -> tuple[dict[str, Any] | None, str | None]:
        tid = str(team_id or "").strip()
        if not tid:
            if len(self.teams) == 1:
                return next(iter(self.teams.values())), None
            return None, "team_id is required"
        if tid not in self.teams:
            return None, f"Unknown team_id: {tid}"
        return self.teams[tid], None

    def create_team(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name", "")).strip()
        goal = str(args.get("goal", "")).strip()
        if not name or not goal:
            return {"ok": False, "error": "name and goal are required"}

        team_id = _slug(str(args.get("team_id") or name))
        if team_id in self.teams:
            return {"ok": False, "error": f"Team '{team_id}' already exists"}

        approval = str(args.get("approval", "required")).strip().lower()
        if approval not in {"required", "automatic"}:
            return {"ok": False, "error": "approval must be 'required' or 'automatic'"}

        captain = str(args.get("captain", "captain")).strip() or "captain"
        profile_name = str(args.get("profile", "")).strip().lower()
        now = _utc_now()
        team: dict[str, Any] = {
            "team_id": team_id,
            "name": name,
            "goal": goal,
            "captain": captain,
            "phase": "staged" if approval == "required" else "running",
            "halted": False,
            "profile": profile_name or None,
            "members": {},
            "tasks": {},
            "task_seq": 0,
            "created_at": now,
            "approved_at": now if approval == "automatic" else None,
            "updated_at": now,
        }
        self.teams[team_id] = team
        self.messages[team_id] = []
        self.timeline[team_id] = []
        self._log_event(team_id, "team_created", captain, f"Team '{name}' created ({team['phase']}).")

        if profile_name:
            if profile_name not in PROFILE_TEMPLATES:
                del self.teams[team_id]
                return {"ok": False, "error": f"Unknown profile '{profile_name}'. Available: {sorted(PROFILE_TEMPLATES)}"}
            tpl = PROFILE_TEMPLATES[profile_name]
            for m in tpl["members"]:
                self.member_ops({"action": "add", "team_id": team_id, **m})
            seed_to_id: dict[str, str] = {}
            for t in tpl["tasks"]:
                deps = [seed_to_id[d] for d in t.get("dependencies", []) if d in seed_to_id]
                res = self.task_ops(
                    {
                        "action": "create",
                        "team_id": team_id,
                        "subject": t["subject"],
                        "assignee": t["assignee"],
                        "kind": t["kind"],
                        "dependencies": deps,
                    }
                )
                if res.get("ok"):
                    seed_to_id[t["seed_id"]] = res["task"]["task_id"]

        for raw_m in args.get("members", []) if isinstance(args.get("members"), list) else []:
            if isinstance(raw_m, dict):
                self.member_ops({"action": "add", "team_id": team_id, **raw_m})
        for raw_t in args.get("tasks", []) if isinstance(args.get("tasks"), list) else []:
            if isinstance(raw_t, dict):
                self.task_ops({"action": "create", "team_id": team_id, **raw_t})

        self._maybe_persist()
        return {"ok": True, "team": self._team_summary(team)}

    def member_ops(self, args: dict[str, Any]) -> dict[str, Any]:
        team, err = self._get_team(str(args.get("team_id", "")))
        if err or team is None:
            return {"ok": False, "error": err}
        action = str(args.get("action", "list")).strip().lower()

        if action == "list":
            return {"ok": True, "team_id": team["team_id"], "members": list(team["members"].values())}

        name = str(args.get("name", "")).strip()
        if not name:
            return {"ok": False, "error": "member name is required"}
        if name == team["captain"]:
            return {"ok": False, "error": "Member name cannot collide with captain"}

        if action == "add":
            if name in team["members"] and team["members"][name]["status"] != "removed":
                return {"ok": False, "error": f"Member '{name}' already active in team"}
            tool_filter, policy_err = _resolve_tool_policy(args.get("tool_policy"))
            if policy_err:
                return {"ok": False, "error": policy_err}
            member = {
                "name": name,
                "role": str(args.get("role", "contributor")).strip(),
                "route": str(args.get("route", "default")).strip(),
                "status": "idle",
                "tool_policy": tool_filter["policy_id"] if tool_filter else None,
                "tool_filter": tool_filter,
                "active_task_id": None,
                "joined_at": _utc_now(),
            }
            team["members"][name] = member
            team["updated_at"] = _utc_now()
            self._log_event(team["team_id"], "member_added", team["captain"], f"Added member '{name}' ({member['role']}).")
            self._maybe_persist()
            return {"ok": True, "member": member}

        if action == "remove":
            if name not in team["members"]:
                return {"ok": False, "error": f"Unknown member: {name}"}
            member = team["members"][name]
            member["status"] = "removed"
            member["active_task_id"] = None
            for task in team["tasks"].values():
                if task.get("assignee") == name and task["status"] in {"claimed", "in_progress"}:
                    task["status"] = "pending"
                    task["assignee"] = None
                    task["attempt_id"] = None
                    task["updated_at"] = _utc_now()
            team["updated_at"] = _utc_now()
            self._log_event(team["team_id"], "member_removed", team["captain"], f"Removed member '{name}'.")
            self._maybe_persist()
            return {"ok": True, "member": member}

        return {"ok": False, "error": f"Unsupported member action: {action}"}

    def task_ops(self, args: dict[str, Any]) -> dict[str, Any]:
        team, err = self._get_team(str(args.get("team_id", "")))
        if err or team is None:
            return {"ok": False, "error": err}
        action = str(args.get("action", "list")).strip().lower()

        if action == "list":
            return {"ok": True, "team_id": team["team_id"], "tasks": list(team["tasks"].values())}

        if action == "create":
            subject = str(args.get("subject", "")).strip()
            if not subject:
                return {"ok": False, "error": "subject is required"}
            kind = str(args.get("kind", "work")).strip().lower()
            if kind not in TASK_KINDS:
                return {"ok": False, "error": f"Invalid kind '{kind}'. Expected one of {list(TASK_KINDS)}"}
            deps_raw = args.get("dependencies", [])
            deps = [str(d).strip() for d in deps_raw if str(d).strip()] if isinstance(deps_raw, list) else []
            for dep in deps:
                if dep not in team["tasks"]:
                    return {"ok": False, "error": f"Unknown dependency task_id: {dep}"}
            team["task_seq"] += 1
            task_id = str(args.get("task_id") or f"t{team['task_seq']}").strip()
            if task_id in team["tasks"]:
                return {"ok": False, "error": f"Task '{task_id}' already exists"}
            assignee = str(args.get("assignee", "")).strip() or None
            if assignee and assignee != team["captain"] and assignee not in team["members"]:
                return {"ok": False, "error": f"Unknown assignee: {assignee}"}
            task = {
                "task_id": task_id,
                "subject": subject,
                "description": str(args.get("description", "")).strip(),
                "kind": kind,
                "status": "pending",
                "assignee": assignee,
                "dependencies": deps,
                "attempt": 0,
                "attempt_id": None,
                "output": None,
                "verdict": None,
                "findings": [],
                "created_at": _utc_now(),
                "updated_at": _utc_now(),
            }
            team["tasks"][task_id] = task
            if _has_cycle(team["tasks"]):
                del team["tasks"][task_id]
                return {"ok": False, "error": "dependency_cycle_detected"}
            team["updated_at"] = _utc_now()
            self._log_event(team["team_id"], "task_created", team["captain"], f"Task {task_id} created: {subject}")
            self._maybe_persist()
            return {"ok": True, "task": task}

        task_id = str(args.get("task_id", "")).strip()
        if not task_id or task_id not in team["tasks"]:
            return {"ok": False, "error": f"Unknown task_id: {task_id}"}
        task = team["tasks"][task_id]

        if action == "reassign":
            new_owner = str(args.get("assignee", "")).strip()
            if not new_owner or (new_owner != team["captain"] and new_owner not in team["members"]):
                return {"ok": False, "error": f"Unknown assignee: {new_owner}"}
            if task["status"] in TERMINAL_STATUSES:
                return {"ok": False, "error": f"Cannot reassign terminal task ({task['status']})"}
            old_owner = task.get("assignee")
            if old_owner and old_owner in team["members"]:
                team["members"][old_owner]["status"] = "idle"
                team["members"][old_owner]["active_task_id"] = None
            revoked = task.get("attempt_id")
            task["assignee"] = new_owner
            task["status"] = "pending"
            task["attempt_id"] = None
            task["updated_at"] = _utc_now()
            self._log_event(
                team["team_id"],
                "task_reassigned",
                team["captain"],
                f"Task {task_id} reassigned {old_owner or 'unassigned'} -> {new_owner} (revoked {revoked or 'none'}).",
            )
            self._maybe_persist()
            return {"ok": True, "task": task, "revoked_attempt_id": revoked}

        if action == "update":
            if task["status"] in TERMINAL_STATUSES:
                return {"ok": False, "error": f"Task {task_id} is already terminal ({task['status']})"}
            new_status = str(args.get("status", "")).strip().lower()
            if new_status not in TASK_STATUSES:
                return {"ok": False, "error": f"Invalid status '{new_status}'"}
            presented = args.get("attempt_id")
            if task.get("attempt_id") and str(presented or "") != task["attempt_id"]:
                return {
                    "ok": False,
                    "error": "attempt_id_mismatch",
                    "expected_attempt_id": task["attempt_id"],
                    "presented_attempt_id": presented,
                }
            verdict = str(args.get("verdict", "")).strip().lower() or None
            if verdict and verdict not in REVIEW_VERDICTS:
                return {"ok": False, "error": f"Invalid verdict '{verdict}'"}
            if new_status == "completed" and task["kind"] in GATE_KINDS:
                if verdict and verdict != "pass":
                    new_status = "failed"
                elif verdict is None:
                    return {"ok": False, "error": f"Gate task '{task_id}' ({task['kind']}) requires verdict='pass' to complete"}
            findings = args.get("findings")
            if isinstance(findings, list):
                cleaned_findings = []
                for idx, f in enumerate(findings):
                    if isinstance(f, dict):
                        sev = str(f.get("severity", "medium")).lower()
                        cleaned_findings.append(
                            {
                                "id": str(f.get("id", f"F-{idx + 1:03d}")),
                                "severity": sev if sev in FINDING_SEVERITIES else "medium",
                                "problem": str(f.get("problem", "")),
                                "required_fix": str(f.get("required_fix", "")),
                            }
                        )
                task["findings"] = cleaned_findings
            if "output" in args:
                task["output"] = str(args["output"])
            if verdict:
                task["verdict"] = verdict
            task["status"] = new_status
            task["updated_at"] = _utc_now()
            if new_status in TERMINAL_STATUSES:
                owner = task.get("assignee")
                if owner and owner in team["members"] and team["members"][owner].get("active_task_id") == task_id:
                    team["members"][owner]["status"] = "idle"
                    team["members"][owner]["active_task_id"] = None
            actor = str(args.get("actor") or task.get("assignee") or team["captain"])
            self._log_event(team["team_id"], f"task_{new_status}", actor, f"Task {task_id} -> {new_status}" + (f" ({verdict})" if verdict else ""))
            self._maybe_persist()
            return {"ok": True, "task": task}

        return {"ok": False, "error": f"Unsupported task action: {action}"}

    def _deps_ready(self, team: dict[str, Any], task: dict[str, Any]) -> bool:
        return all(
            dep in team["tasks"] and team["tasks"][dep]["status"] == "completed"
            for dep in task.get("dependencies", [])
        )

    def collect_dependency_outputs(self, team: dict[str, Any], task_id: str) -> list[dict[str, Any]]:
        seen: set[str] = set()
        ordered: list[dict[str, Any]] = []
        total_chars = 0

        def _visit(tid: str) -> None:
            nonlocal total_chars
            if tid in seen or tid not in team["tasks"]:
                return
            seen.add(tid)
            task = team["tasks"][tid]
            for dep in task.get("dependencies", []):
                _visit(dep)
            if tid != task_id and task["status"] == "completed":
                out_text = str(task.get("output") or "")[:DEPENDENCY_OUTPUT_MAX_CHARS]
                if total_chars + len(out_text) > DEPENDENCY_OUTPUTS_TOTAL_MAX_CHARS:
                    out_text = out_text[: max(0, DEPENDENCY_OUTPUTS_TOTAL_MAX_CHARS - total_chars)]
                total_chars += len(out_text)
                ordered.append(
                    {
                        "task_id": tid,
                        "subject": task["subject"],
                        "output": out_text,
                        "verdict": task.get("verdict"),
                    }
                )

        _visit(task_id)
        return ordered

    def schedule_ops(self, args: dict[str, Any]) -> dict[str, Any]:
        team, err = self._get_team(str(args.get("team_id", "")))
        if err or team is None:
            return {"ok": False, "error": err}
        action = str(args.get("action", "kick")).strip().lower()

        if action == "approve":
            if team["phase"] != "staged":
                return {"ok": False, "error": f"Team is already in phase '{team['phase']}'"}
            team["phase"] = "running"
            team["approved_at"] = _utc_now()
            team["updated_at"] = _utc_now()
            self._log_event(team["team_id"], "plan_approved", team["captain"], "Staged plan approved; scheduling enabled.")
            kicked = self._kick_team(team)
            self._maybe_persist()
            return {"ok": True, "phase": "running", "dispatched": kicked}

        if action == "halt":
            team["halted"] = True
            team["updated_at"] = _utc_now()
            for task in team["tasks"].values():
                if task["status"] in {"claimed", "in_progress"}:
                    task["status"] = "cancelled"
                    task["attempt_id"] = None
                    task["updated_at"] = _utc_now()
            for member in team["members"].values():
                if member["status"] == "working":
                    member["status"] = "idle"
                    member["active_task_id"] = None
            self._log_event(team["team_id"], "team_halted", team["captain"], "Team halted; active attempts cancelled.")
            self._maybe_persist()
            return {"ok": True, "halted": True}

        if action == "resume":
            team["halted"] = False
            team["updated_at"] = _utc_now()
            self._log_event(team["team_id"], "team_resumed", team["captain"], "Team resumed.")
            kicked = self._kick_team(team) if team["phase"] == "running" else []
            self._maybe_persist()
            return {"ok": True, "halted": False, "dispatched": kicked}

        if action == "collect_deps":
            tid = str(args.get("task_id", "")).strip()
            if tid not in team["tasks"]:
                return {"ok": False, "error": f"Unknown task_id: {tid}"}
            return {"ok": True, "task_id": tid, "dependencies": self.collect_dependency_outputs(team, tid)}

        if action == "kick":
            if team["phase"] != "running":
                return {"ok": False, "error": "Cannot schedule tasks while team is staged; approve plan first"}
            if team["halted"]:
                return {"ok": False, "error": "Team is halted; resume before scheduling"}
            dispatched = self._kick_team(team)
            self._maybe_persist()
            return {"ok": True, "dispatched_count": len(dispatched), "dispatched": dispatched}

        if action == "claim":
            if team["phase"] != "running" or team["halted"]:
                return {"ok": False, "error": "Team is not running"}
            tid = str(args.get("task_id", "")).strip()
            member_name = str(args.get("member", "")).strip()
            if tid not in team["tasks"]:
                return {"ok": False, "error": f"Unknown task_id: {tid}"}
            if member_name not in team["members"] or team["members"][member_name]["status"] != "idle":
                return {"ok": False, "error": f"Member '{member_name}' is not idle"}
            task = team["tasks"][tid]
            if task["status"] != "pending":
                return {"ok": False, "error": f"Task {tid} is not pending ({task['status']})"}
            if not self._deps_ready(team, task):
                return {"ok": False, "error": f"Dependencies for {tid} are not completed"}
            ticket = self._assign_task(team, team["members"][member_name], task)
            self._maybe_persist()
            return {"ok": True, "ticket": ticket}

        return {"ok": False, "error": f"Unsupported schedule action: {action}"}

    def _assign_task(self, team: dict[str, Any], member: dict[str, Any], task: dict[str, Any]) -> dict[str, Any]:
        task["attempt"] += 1
        attempt_id = _make_attempt_id(team["team_id"], task["task_id"], task["attempt"])
        task["attempt_id"] = attempt_id
        task["assignee"] = member["name"]
        task["status"] = "claimed"
        task["updated_at"] = _utc_now()
        member["status"] = "working"
        member["active_task_id"] = task["task_id"]
        self._log_event(team["team_id"], "task_claimed", member["name"], f"{member['name']} claimed {task['task_id']} ({attempt_id}).")
        return {
            "task_id": task["task_id"],
            "subject": task["subject"],
            "member": member["name"],
            "attempt": task["attempt"],
            "attempt_id": attempt_id,
            "dependency_outputs": self.collect_dependency_outputs(team, task["task_id"]),
        }

    def _kick_team(self, team: dict[str, Any]) -> list[dict[str, Any]]:
        tickets: list[dict[str, Any]] = []
        idle_members = [m for m in team["members"].values() if m["status"] == "idle"]
        for member in idle_members:
            candidate = None
            for task in team["tasks"].values():
                if task["status"] != "pending" or not self._deps_ready(team, task):
                    continue
                if task.get("assignee") in {None, member["name"]}:
                    candidate = task
                    if task.get("assignee") == member["name"]:
                        break
            if candidate is not None:
                tickets.append(self._assign_task(team, member, candidate))
        return tickets

    def message_ops(self, args: dict[str, Any]) -> dict[str, Any]:
        team, err = self._get_team(str(args.get("team_id", "")))
        if err or team is None:
            return {"ok": False, "error": err}
        action = str(args.get("action", "read")).strip().lower()
        inbox = self.messages.setdefault(team["team_id"], [])

        if action == "send":
            sender = str(args.get("sender", "")).strip()
            recipient = str(args.get("recipient", "")).strip()
            content = str(args.get("content", "")).strip()
            if not sender or not recipient or not content:
                return {"ok": False, "error": "sender, recipient, and content are required"}
            msg = {
                "message_id": self._next_id("msg"),
                "from": sender,
                "to": recipient,
                "content": content,
                "task_id": args.get("task_id"),
                "attempt_id": args.get("attempt_id"),
                "read": False,
                "timestamp": _utc_now(),
            }
            inbox.append(msg)
            self._log_event(team["team_id"], "message_sent", sender, f"{sender} -> {recipient}: {content[:80]}")
            self._maybe_persist()
            return {"ok": True, "message": msg}

        if action == "read":
            recipient = str(args.get("recipient", "")).strip()
            current_only = bool(args.get("current_only", True))
            mark_read = bool(args.get("mark_read", False))
            results: list[dict[str, Any]] = []
            for msg in inbox:
                if recipient and msg["to"] != recipient:
                    continue
                if current_only and msg.get("task_id") and msg.get("attempt_id"):
                    task = team["tasks"].get(str(msg["task_id"]))
                    if task and task.get("attempt_id") != msg.get("attempt_id"):
                        continue
                if mark_read:
                    msg["read"] = True
                results.append(msg)
            return {"ok": True, "count": len(results), "messages": results}

        return {"ok": False, "error": f"Unsupported message action: {action}"}

    def _team_summary(self, team: dict[str, Any]) -> dict[str, Any]:
        counts = {st: 0 for st in TASK_STATUSES}
        for task in team["tasks"].values():
            counts[task["status"]] = counts.get(task["status"], 0) + 1
        total_tasks = len(team["tasks"])
        done_tasks = counts["completed"]
        pct = round((done_tasks / total_tasks) * 100.0, 1) if total_tasks else 0.0
        return {
            "team_id": team["team_id"],
            "name": team["name"],
            "goal": team["goal"],
            "captain": team["captain"],
            "phase": team["phase"],
            "halted": team["halted"],
            "profile": team["profile"],
            "progress_pct": pct,
            "status_counts": counts,
            "dag_layers": _topo_layers(team["tasks"]),
            "members": list(team["members"].values()),
            "tasks": list(team["tasks"].values()),
            "message_count": len(self.messages.get(team["team_id"], [])),
            "timeline": list(self.timeline.get(team["team_id"], [])[-25:]),
        }

    def status(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        opts = args or {}
        team_id = str(opts.get("team_id", "")).strip()
        if team_id:
            team, err = self._get_team(team_id)
            if err or team is None:
                return {"ok": False, "error": err}
            return {"ok": True, **self._team_summary(team)}
        return {
            "ok": True,
            "plugin_id": PLUGIN_ID,
            "version": PLUGIN_VERSION,
            "team_count": len(self.teams),
            "profiles": sorted(PROFILE_TEMPLATES.keys()),
            "tool_policies": sorted(TOOL_POLICIES.keys()),
            "teams": [
                {
                    "team_id": t["team_id"],
                    "name": t["name"],
                    "phase": t["phase"],
                    "halted": t["halted"],
                    "member_count": len(t["members"]),
                    "task_count": len(t["tasks"]),
                }
                for t in self.teams.values()
            ],
        }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "agent_team_create",
        "description": "Create a captain-led multi-agent team (staged approval or automatic run) with optional profile template, members, and DAG tasks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "goal": {"type": "string"},
                "team_id": {"type": "string"},
                "captain": {"type": "string", "default": "captain"},
                "approval": {"type": "string", "enum": ["required", "automatic"], "default": "required"},
                "profile": {"type": "string"},
                "members": {"type": "array"},
                "tasks": {"type": "array"},
            },
            "required": ["name", "goal"],
        },
    },
    {
        "name": "agent_team_member",
        "description": "Add, list, or remove durable team members with roles, route labels, and owner-declared tool_policy IDs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "list", "remove"], "default": "list"},
                "team_id": {"type": "string"},
                "name": {"type": "string"},
                "role": {"type": "string"},
                "route": {"type": "string"},
                "tool_policy": {"type": "string"},
            },
        },
    },
    {
        "name": "agent_team_task",
        "description": "Create DAG tasks with cycle checks, reassign with attempt revocation, or update status/verdicts with attempt_id fencing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "list", "update", "reassign"], "default": "list"},
                "team_id": {"type": "string"},
                "task_id": {"type": "string"},
                "subject": {"type": "string"},
                "description": {"type": "string"},
                "kind": {"type": "string", "enum": list(TASK_KINDS), "default": "work"},
                "assignee": {"type": "string"},
                "dependencies": {"type": "array", "items": {"type": "string"}},
                "status": {"type": "string", "enum": list(TASK_STATUSES)},
                "attempt_id": {"type": "string"},
                "output": {"type": "string"},
                "verdict": {"type": "string", "enum": list(REVIEW_VERDICTS)},
                "findings": {"type": "array"},
            },
        },
    },
    {
        "name": "agent_team_schedule",
        "description": "Approve staged plans, kick the shared DAG scheduler, claim ready tasks, halt/resume teams, or collect dependency outputs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["approve", "kick", "claim", "halt", "resume", "collect_deps"], "default": "kick"},
                "team_id": {"type": "string"},
                "task_id": {"type": "string"},
                "member": {"type": "string"},
            },
        },
    },
    {
        "name": "agent_team_message",
        "description": "Send direct mailbox messages or read generation-scoped inbox messages between captain and members.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["send", "read"], "default": "read"},
                "team_id": {"type": "string"},
                "sender": {"type": "string"},
                "recipient": {"type": "string"},
                "content": {"type": "string"},
                "task_id": {"type": "string"},
                "attempt_id": {"type": "string"},
                "current_only": {"type": "boolean", "default": True},
                "mark_read": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "agent_team_status",
        "description": "Inspect team summary, roster, DAG layers, progress percentage, mailbox count, and chronological event timeline.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "team_id": {"type": "string"},
            },
        },
    },
]

_DEFAULT_ENGINE = AgentTeamsEngine()


def handle_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    engine: AgentTeamsEngine | None = None,
) -> dict[str, Any]:
    """Dispatch an MCP tool call to the Agent Teams engine."""
    args = arguments if isinstance(arguments, dict) else {}
    target = engine if engine is not None else _DEFAULT_ENGINE
    if name == "agent_team_create":
        return target.create_team(args)
    if name == "agent_team_member":
        return target.member_ops(args)
    if name == "agent_team_task":
        return target.task_ops(args)
    if name == "agent_team_schedule":
        return target.schedule_ops(args)
    if name == "agent_team_message":
        return target.message_ops(args)
    if name == "agent_team_status":
        return target.status(args)
    return {"ok": False, "error": f"Unknown tool: {name}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Agent Teams CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC JSON and exit.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON string of tool arguments.")
    parser.add_argument("--store", type=str, default=None, help="Optional JSON snapshot file path.")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0

    if not parsed.tool:
        parser.error("Provide --list-tools or --tool <name>")

    try:
        tool_args = json.loads(parsed.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"Invalid --args JSON: {exc}"}, ensure_ascii=False))
        return 2

    if not isinstance(tool_args, dict):
        print(json.dumps({"ok": False, "error": "--args must decode to a JSON object"}, ensure_ascii=False))
        return 2

    engine = AgentTeamsEngine(storage_path=parsed.store) if parsed.store else _DEFAULT_ENGINE
    result = handle_tool(parsed.tool, tool_args, engine=engine)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", False) else 1


if __name__ == "__main__":
    sys.exit(main())
