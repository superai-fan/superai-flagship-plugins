"""SuperAI Forge Orchestrator — pure stdlib multi-agent coordination engine.

Implements a Lead/Member relay orchestrator with:
- ActivationPool concurrency limiter (default 6, hard cap 30)
- RelayJournal bounded inbox & epoch handoff commits with stale-epoch fencing
- Review-gated workboard (pending -> running -> review -> completed/failed)
- Context watermark meter (65% compact threshold, 85% handoff warning) + cooldown
- Pure session GC planner (drain/archive grace windows + newest-N retention)
- Incident fingerprinting/deduplication ledger (open -> fixing -> fixed/needs_human)
- Lessons library with ranked relevance injection (<= 3 concise entries)

Zero third-party dependencies and zero network/shell calls.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import time
from typing import Any

PLUGIN_ID = "superai-forge-orchestrator"
PLUGIN_VERSION = "1.0.0"

DEFAULT_CONCURRENCY = 6
MAX_CONCURRENCY = 30
COMPACT_THRESHOLD_PCT = 65.0
HANDOFF_THRESHOLD_PCT = 85.0
COMPACT_COOLDOWN_SEC = 300.0
WORKER_TIMEOUT_SEC = 25 * 60.0
CONTROLLER_TIMEOUT_SEC = 15 * 60.0
DRAIN_GRACE_SEC = 2 * 60.0
ARCHIVE_GRACE_SEC = 30 * 60.0
KEEP_TERMINAL = 20
MAX_CONTROLLER_HISTORY = 300
MAX_INBOX_CHARS = 20000
MAX_HANDOFF_CHARS = 20000
MAX_INCIDENTS = 100
MAX_REPAIR_ATTEMPTS = 3
MAX_LESSONS = 200

_TERMINAL_STATES = frozenset({"completed", "failed"})
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_HEX_RE = re.compile(r"\b[0-9a-f]{8,}\b", re.I)
_MULTI_PATH_RE = re.compile(r"[A-Za-z0-9_.-]+(?:[/\\][A-Za-z0-9_.-]+){2,}")
_TOKEN_SPLIT_RE = re.compile(r"[\s,，。;；:：!?！？、/\\|()（）\[\]{}<>\"'`]+")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now_sec() -> float:
    return round(time.time(), 3)


def _validate_id(value: str, label: str = "id") -> str:
    cleaned = str(value or "").strip()
    if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned or not _ID_RE.match(cleaned):
        raise ValueError(f"Invalid {label}: {value!r}")
    return cleaned


def _clamp_concurrency(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = DEFAULT_CONCURRENCY
    return max(1, min(MAX_CONCURRENCY, parsed))


def fingerprint_error(kind: str, message: str) -> str:
    """Normalize dynamic IDs, paths, hex strings, and numbers into a stable fingerprint."""
    norm = str(message or "")
    norm = _UUID_RE.sub("<id>", norm)
    norm = _MULTI_PATH_RE.sub("<path>", norm)
    norm = _HEX_RE.sub("<hex>", norm)
    norm = re.sub(r"\d+", "<n>", norm)
    norm = re.sub(r"\s+", " ", norm).strip().lower()[:160]
    return f"{str(kind or 'error').strip().lower()[:40]}:{norm}"


_STOP_TERMS = frozenset({"the", "and", "for", "with", "that", "this", "from", "are", "was", "not", "at", "id", "in", "on", "to", "of", "by", "or", "is", "it", "an", "as", "hex", "path"})


def _tokenize_terms(text: str) -> list[str]:
    terms: list[str] = []
    for raw in _TOKEN_SPLIT_RE.split(str(text or "")):
        tok = raw.strip().lower()
        if len(tok) >= 3 and tok not in _STOP_TERMS:
            terms.append(tok)
    return terms[:60]


class ActivationPool:
    """Bounded concurrency slot limiter capped at MAX_CONCURRENCY (30)."""

    def __init__(self, limit: int = DEFAULT_CONCURRENCY) -> None:
        self.limit = _clamp_concurrency(limit)
        self._active: dict[str, dict[str, Any]] = {}
        self.peak_active = 0

    @property
    def active_count(self) -> int:
        return len(self._active)

    def set_limit(self, limit: int) -> int:
        self.limit = _clamp_concurrency(limit)
        return self.limit

    def acquire(self, key: str, role: str = "member", meta: dict[str, Any] | None = None) -> dict[str, Any]:
        clean_key = str(key or "").strip()
        if not clean_key:
            return {"accepted": False, "code": "E_EMPTY_KEY", "active": self.active_count, "limit": self.limit}
        if clean_key in self._active:
            return {"accepted": False, "code": "E_ALREADY_ACTIVE", "active": self.active_count, "limit": self.limit}
        if self.active_count >= self.limit:
            return {"accepted": False, "code": "E_CAPACITY_FULL", "active": self.active_count, "limit": self.limit}
        self._active[clean_key] = {"key": clean_key, "role": role, "started_at": _now_sec(), "meta": dict(meta or {})}
        if self.active_count > self.peak_active:
            self.peak_active = self.active_count
        return {"accepted": True, "code": "OK", "key": clean_key, "active": self.active_count, "limit": self.limit}

    def release(self, key: str) -> bool:
        return self._active.pop(str(key or "").strip(), None) is not None

    def snapshot(self) -> dict[str, Any]:
        return {
            "active": self.active_count,
            "limit": self.limit,
            "available": max(0, self.limit - self.active_count),
            "peak_active": self.peak_active,
            "utilization_pct": round((self.active_count / max(1, self.limit)) * 100.0, 1),
            "slots": list(self._active.values()),
        }


def evaluate_watermark(used_tokens: int, window_tokens: int, last_compact_at: float = 0.0, now_sec: float | None = None) -> dict[str, Any]:
    """Classify context watermark and decide compaction / handoff recommendations."""
    now = _now_sec() if now_sec is None else float(now_sec)
    used = max(0, int(used_tokens))
    window = max(1, int(window_tokens))
    pct = round(min(100.0, (used / window) * 100.0), 1)
    cooldown_left = max(0.0, COMPACT_COOLDOWN_SEC - (now - float(last_compact_at or 0.0))) if last_compact_at > 0 else 0.0

    if pct >= HANDOFF_THRESHOLD_PCT:
        action = "handoff_required"
    elif pct >= COMPACT_THRESHOLD_PCT and cooldown_left <= 0:
        action = "compact_now"
    elif pct >= COMPACT_THRESHOLD_PCT:
        action = "compact_cooldown"
    else:
        action = "ok"

    return {
        "used_tokens": used,
        "window_tokens": window,
        "watermark_pct": pct,
        "action": action,
        "compact_eligible": pct >= COMPACT_THRESHOLD_PCT and cooldown_left <= 0,
        "handoff_recommended": pct >= HANDOFF_THRESHOLD_PCT,
        "cooldown_remaining_sec": round(cooldown_left, 1),
    }


def plan_gc(
    team: dict[str, Any],
    *,
    now_sec: float | None = None,
    drain_grace_sec: float = DRAIN_GRACE_SEC,
    archive_grace_sec: float = ARCHIVE_GRACE_SEC,
    keep_terminal: int = KEEP_TERMINAL,
    force: bool = False,
) -> dict[str, Any]:
    """Pure planner deciding which finished child sessions may be drained or archived."""
    now = _now_sec() if now_sec is None else float(now_sec)
    relay = team.get("relay") or {}
    live_controller = relay.get("controller_id")

    candidates: list[dict[str, Any]] = []
    for task in relay.get("work") or []:
        cid = task.get("child_id")
        if cid and task.get("status") in _TERMINAL_STATES:
            settled = float(task.get("ended_at") or task.get("started_at") or 0.0)
            candidates.append({"child_id": cid, "kind": "worker", "settled_at": settled, "gc": task.get("gc") or {}})
    for ctrl in relay.get("controllers") or []:
        cid = ctrl.get("child_id")
        if cid:
            settled = float(ctrl.get("ended_at") or ctrl.get("started_at") or 0.0)
            candidates.append({"child_id": cid, "kind": "controller", "settled_at": settled, "gc": ctrl.get("gc") or {}})

    ordered = sorted(candidates, key=lambda r: r["settled_at"], reverse=True)
    protected_ids = set() if force else {r["child_id"] for r in ordered[: max(0, int(keep_terminal))]}
    if live_controller:
        protected_ids.add(live_controller)

    drain: list[str] = []
    archive: list[str] = []
    adopt: list[str] = []
    for row in ordered:
        cid = row["child_id"]
        if cid in protected_ids:
            continue
        if row["settled_at"] <= 0 and not force:
            adopt.append(cid)
            continue
        age = (archive_grace_sec + 1.0) if force else (now - row["settled_at"])
        if age < drain_grace_sec:
            continue
        if not row["gc"].get("drained_at"):
            drain.append(cid)
        if age >= archive_grace_sec and not row["gc"].get("archived_at"):
            archive.append(cid)

    return {
        "drain": sorted(set(drain)),
        "archive": sorted(set(archive)),
        "adopt": sorted(set(adopt)),
        "terminal_total": len(candidates),
        "kept": len(protected_ids),
    }


def _close_controller(relay: dict[str, Any], now_sec: float) -> bool:
    cid = relay.get("controller_id")
    if not cid or relay.get("status") == "starting":
        return False
    history = relay.setdefault("controllers", [])
    if any(entry.get("child_id") == cid for entry in history):
        return False
    history.append(
        {
            "child_id": cid,
            "epoch": relay.get("epoch", 0),
            "started_at": float(relay.get("controller_started_at") or now_sec),
            "ended_at": now_sec,
            "gc": {},
        }
    )
    if len(history) > MAX_CONTROLLER_HISTORY:
        del history[: len(history) - MAX_CONTROLLER_HISTORY]
    return True


def _default_team(team_id: str, goal: str = "", concurrency: int = DEFAULT_CONCURRENCY, window_tokens: int = 200000) -> dict[str, Any]:
    return {
        "id": team_id,
        "goal": str(goal or "").strip(),
        "paused": False,
        "auto_repair": False,
        "concurrency": _clamp_concurrency(concurrency),
        "window_tokens": max(1000, int(window_tokens)),
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "sessions": {
            "lead": {"session_id": f"{team_id}-lead", "used_tokens": 0, "last_compact_at": 0.0, "compactions": 0},
            "members": {},
        },
        "relay": {
            "epoch": 0,
            "status": "idle",
            "controller_id": None,
            "controller_started_at": 0.0,
            "inbox": [],
            "next_inbox_id": 1,
            "handoff": None,
            "work": [],
            "controllers": [],
        },
        "incidents": [],
        "lessons": [],
    }


class ForgeOrchestrator:
    """Persistent or in-memory Lead/Member multi-agent orchestrator."""

    def __init__(self, store_dir: str | Path | None = None) -> None:
        self.teams: dict[str, dict[str, Any]] = {}
        self.pools: dict[str, ActivationPool] = {}
        self.store_dir: Path | None = Path(store_dir).resolve() if store_dir else None
        if self.store_dir:
            self.store_dir.mkdir(parents=True, exist_ok=True)
            self._load_all()

    def _team_file(self, team_id: str) -> Path:
        if not self.store_dir:
            raise RuntimeError("store_dir is not configured.")
        tid = _validate_id(team_id, "team_id")
        target = (self.store_dir / f"{tid}.json").resolve()
        if target.parent != self.store_dir:
            raise ValueError(f"Path traversal blocked for team_id: {team_id!r}")
        return target

    def _load_all(self) -> None:
        if not self.store_dir:
            return
        for path in sorted(self.store_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("id"):
                    self.teams[data["id"]] = data
                    self.pools[data["id"]] = ActivationPool(data.get("concurrency", DEFAULT_CONCURRENCY))
            except (OSError, json.JSONDecodeError):
                continue

    def _save(self, team: dict[str, Any]) -> None:
        team["updated_at"] = _utc_now()
        self.teams[team["id"]] = team
        if self.store_dir:
            self._team_file(team["id"]).write_text(json.dumps(team, ensure_ascii=False, indent=2), encoding="utf-8")

    def _ensure_team(self, team_id: str, goal: str = "") -> tuple[dict[str, Any], ActivationPool]:
        tid = _validate_id(team_id, "team_id")
        if tid not in self.teams:
            self.teams[tid] = _default_team(tid, goal=goal)
            self.pools[tid] = ActivationPool(self.teams[tid]["concurrency"])
        elif goal and not self.teams[tid].get("goal"):
            self.teams[tid]["goal"] = str(goal).strip()
        pool = self.pools.setdefault(tid, ActivationPool(self.teams[tid]["concurrency"]))
        return self.teams[tid], pool

    # --- Relay Journal ---
    def relay_enqueue(self, team_id: str, message: str, goal: str = "") -> dict[str, Any]:
        team, _ = self._ensure_team(team_id, goal=goal)
        text = str(message or "")
        if not text.strip():
            return {"ok": False, "code": "E_EMPTY_MESSAGE", "error": "Relay message must not be empty."}
        if len(text) > MAX_INBOX_CHARS:
            return {"ok": False, "code": "E_INPUT_TOO_LARGE", "error": f"Message exceeds {MAX_INBOX_CHARS} chars."}
        relay = team["relay"]
        msg_id = int(relay.get("next_inbox_id", 1))
        relay["next_inbox_id"] = msg_id + 1
        relay["inbox"].append({"id": msg_id, "text": text, "ts": _utc_now()})
        self._save(team)
        return {"ok": True, "team_id": team["id"], "message_id": msg_id, "inbox_size": len(relay["inbox"])}

    def relay_begin(self, team_id: str, controller_id: str) -> dict[str, Any]:
        team, pool = self._ensure_team(team_id)
        cid = _validate_id(controller_id, "controller_id")
        acq = pool.acquire(cid, role="lead")
        if not acq["accepted"]:
            return {"ok": False, "code": acq["code"], "error": f"Slot rejected for {cid}: {acq['code']}", "pool": pool.snapshot()}
        relay = team["relay"]
        now = _now_sec()
        _close_controller(relay, now)
        relay["epoch"] = int(relay.get("epoch", 0)) + 1
        relay["controller_id"] = cid
        relay["status"] = "starting"
        relay["controller_started_at"] = now
        self._save(team)
        return {
            "ok": True,
            "epoch": relay["epoch"],
            "controller_id": cid,
            "goal": team["goal"],
            "handoff": relay["handoff"],
            "messages": list(relay["inbox"]),
            "pool": pool.snapshot(),
        }

    def relay_commit(self, team_id: str, epoch: int, handoff: dict[str, Any]) -> dict[str, Any]:
        team, pool = self._ensure_team(team_id)
        relay = team["relay"]
        if int(epoch) != int(relay.get("epoch", 0)):
            return {"ok": False, "code": "E_STALE_EPOCH", "error": f"Epoch {epoch} does not match active epoch {relay.get('epoch', 0)}."}
        if not isinstance(handoff, dict) or not isinstance(handoff.get("summary"), str):
            return {"ok": False, "code": "E_INVALID_HANDOFF", "error": "Handoff must be an object containing string 'summary'."}
        if len(json.dumps(handoff, ensure_ascii=False)) > MAX_HANDOFF_CHARS:
            return {"ok": False, "code": "E_HANDOFF_TOO_LARGE", "error": f"Handoff exceeds {MAX_HANDOFF_CHARS} chars."}
        relay["handoff"] = dict(handoff)
        ack = int(handoff.get("acknowledged_through", 0) or 0)
        relay["inbox"] = [m for m in relay["inbox"] if int(m["id"]) > ack]
        relay["status"] = "checkpointed"
        if relay.get("controller_id"):
            pool.release(relay["controller_id"])
        self._save(team)
        return {"ok": True, "epoch": relay["epoch"], "remaining_inbox": len(relay["inbox"]), "status": "checkpointed"}

    # --- Review-gated Workboard ---
    def work_add(self, team_id: str, task_id: str, subject: str, scope: str = "") -> dict[str, Any]:
        team, _ = self._ensure_team(team_id)
        tid = _validate_id(task_id, "task_id")
        work = team["relay"]["work"]
        if any(w["id"] == tid for w in work):
            return {"ok": False, "code": "E_DUPLICATE_TASK", "error": f"Task already exists: {tid!r}"}
        task = {
            "id": tid,
            "subject": str(subject or tid).strip(),
            "scope": str(scope or "").strip(),
            "status": "pending",
            "child_id": None,
            "started_at": 0.0,
            "ended_at": 0.0,
            "summary": "",
            "gc": {},
        }
        work.append(task)
        self._save(team)
        return {"ok": True, "task": task}

    def work_dispatch(self, team_id: str, task_id: str, child_id: str) -> dict[str, Any]:
        team, pool = self._ensure_team(team_id)
        if team.get("paused"):
            return {"ok": False, "code": "E_PAUSED", "error": "Team dispatch is paused."}
        tid = _validate_id(task_id, "task_id")
        cid = _validate_id(child_id, "child_id")
        task = next((w for w in team["relay"]["work"] if w["id"] == tid), None)
        if not task:
            return {"ok": False, "code": "E_TASK_NOT_FOUND", "error": f"Task not found: {tid!r}"}
        if task["status"] != "pending":
            return {"ok": False, "code": "E_INVALID_STATE", "error": f"Task {tid!r} is {task['status']!r}, expected 'pending'."}
        acq = pool.acquire(cid, role="member", meta={"task_id": tid})
        if not acq["accepted"]:
            return {"ok": False, "code": acq["code"], "error": f"Cannot acquire slot: {acq['code']}", "pool": pool.snapshot()}
        task["status"] = "running"
        task["child_id"] = cid
        task["started_at"] = _now_sec()
        team["sessions"]["members"][cid] = {"session_id": cid, "task_id": tid, "used_tokens": 0, "last_compact_at": 0.0, "compactions": 0}
        self._save(team)
        return {"ok": True, "task": task, "pool": pool.snapshot()}

    def work_report(self, team_id: str, task_id: str, summary: str, failed: bool = False) -> dict[str, Any]:
        """Worker results enter 'review' (never 'completed' directly) until controller verifies."""
        team, pool = self._ensure_team(team_id)
        tid = _validate_id(task_id, "task_id")
        task = next((w for w in team["relay"]["work"] if w["id"] == tid), None)
        if not task:
            return {"ok": False, "code": "E_TASK_NOT_FOUND", "error": f"Task not found: {tid!r}"}
        if task["status"] != "running":
            return {"ok": False, "code": "E_INVALID_STATE", "error": f"Task {tid!r} must be 'running' to report."}
        task["summary"] = str(summary or "").strip()
        if task.get("child_id"):
            pool.release(task["child_id"])
        if failed:
            task["status"] = "failed"
            task["ended_at"] = _now_sec()
            self.record_incident(team_id, kind="worker", message=summary or f"Worker failed on {tid}", target=tid)
        else:
            task["status"] = "review"
        self._save(team)
        return {"ok": True, "task": task, "pool": pool.snapshot()}

    def work_review(self, team_id: str, task_id: str, approved: bool, note: str = "") -> dict[str, Any]:
        team, _ = self._ensure_team(team_id)
        tid = _validate_id(task_id, "task_id")
        task = next((w for w in team["relay"]["work"] if w["id"] == tid), None)
        if not task:
            return {"ok": False, "code": "E_TASK_NOT_FOUND", "error": f"Task not found: {tid!r}"}
        if task["status"] != "review":
            return {"ok": False, "code": "E_INVALID_STATE", "error": f"Task {tid!r} must be in 'review' state."}
        task["status"] = "completed" if approved else "failed"
        task["ended_at"] = _now_sec()
        task["review_note"] = str(note or "").strip()
        if not approved:
            self.record_incident(team_id, kind="review_reject", message=note or f"Review rejected {tid}", target=tid)
        self._save(team)
        return {"ok": True, "task": task}

    # --- Control, Reap, GC & Compaction ---
    def control(self, team_id: str, action: str, value: Any = None, now_sec: float | None = None) -> dict[str, Any]:
        team, pool = self._ensure_team(team_id)
        act = str(action or "").strip().lower()
        now = _now_sec() if now_sec is None else float(now_sec)

        if act == "concurrency":
            new_limit = pool.set_limit(value)
            team["concurrency"] = new_limit
            self._save(team)
            return {"ok": True, "action": act, "concurrency": new_limit, "pool": pool.snapshot()}
        if act == "pause":
            team["paused"] = True
            self._save(team)
            return {"ok": True, "action": act, "paused": True}
        if act == "resume":
            team["paused"] = False
            self._save(team)
            return {"ok": True, "action": act, "paused": False}
        if act == "autorepair":
            team["auto_repair"] = bool(value)
            self._save(team)
            return {"ok": True, "action": act, "auto_repair": team["auto_repair"]}
        if act == "reap":
            reaped: list[str] = []
            for task in team["relay"]["work"]:
                if task["status"] == "running":
                    age = now - float(task.get("started_at") or now)
                    if bool(value) or age >= WORKER_TIMEOUT_SEC:
                        task["status"] = "failed"
                        task["ended_at"] = now
                        task["stop_reason"] = "timeout"
                        if task.get("child_id"):
                            pool.release(task["child_id"])
                        reaped.append(task["id"])
                        self.record_incident(team_id, kind="timeout", message=f"Task {task['id']} timed out", target=task["id"])
            relay = team["relay"]
            ctrl_reaped = False
            if relay.get("status") == "starting" and (bool(value) or now - float(relay.get("controller_started_at") or now) >= CONTROLLER_TIMEOUT_SEC):
                if relay.get("controller_id"):
                    pool.release(relay["controller_id"])
                relay["status"] = "timed_out"
                _close_controller(relay, now)
                ctrl_reaped = True
            self._save(team)
            return {"ok": True, "action": act, "reaped_tasks": reaped, "controller_reaped": ctrl_reaped, "pool": pool.snapshot()}
        if act == "gc":
            plan = plan_gc(team, now_sec=now, force=bool(value))
            for task in team["relay"]["work"]:
                cid = task.get("child_id")
                if cid in plan["adopt"]:
                    task["ended_at"] = now
                if cid in plan["drain"]:
                    task.setdefault("gc", {})["drained_at"] = now
                if cid in plan["archive"]:
                    task.setdefault("gc", {})["archived_at"] = now
            for ctrl in team["relay"]["controllers"]:
                cid = ctrl.get("child_id")
                if cid in plan["adopt"]:
                    ctrl["ended_at"] = now
                if cid in plan["drain"]:
                    ctrl.setdefault("gc", {})["drained_at"] = now
                if cid in plan["archive"]:
                    ctrl.setdefault("gc", {})["archived_at"] = now
            self._save(team)
            return {"ok": True, "action": act, "gc_plan": plan}
        if act == "status":
            return self.status(team_id, now_sec=now)
        return {"ok": False, "code": "E_UNKNOWN_ACTION", "error": f"Unknown control action: {act!r}"}

    def update_watermark(self, team_id: str, session_role: str, session_id: str, used_tokens: int, auto_compact: bool = False, now_sec: float | None = None) -> dict[str, Any]:
        team, _ = self._ensure_team(team_id)
        now = _now_sec() if now_sec is None else float(now_sec)
        window = int(team.get("window_tokens", 200000))
        if session_role == "lead":
            rec = team["sessions"]["lead"]
        else:
            sid = _validate_id(session_id, "session_id")
            rec = team["sessions"]["members"].setdefault(sid, {"session_id": sid, "used_tokens": 0, "last_compact_at": 0.0, "compactions": 0})
        rec["used_tokens"] = max(0, int(used_tokens))
        meter = evaluate_watermark(rec["used_tokens"], window, last_compact_at=rec.get("last_compact_at", 0.0), now_sec=now)
        compacted = False
        if auto_compact and meter["compact_eligible"]:
            # Deterministic pressure compaction retaining ~35% active working set
            rec["used_tokens"] = max(1000, int(rec["used_tokens"] * 0.35))
            rec["last_compact_at"] = now
            rec["compactions"] = int(rec.get("compactions", 0)) + 1
            compacted = True
            meter = evaluate_watermark(rec["used_tokens"], window, last_compact_at=rec["last_compact_at"], now_sec=now)
        self._save(team)
        return {"ok": True, "role": session_role, "session_id": rec["session_id"], "compacted": compacted, "compactions": rec["compactions"], "meter": meter}

    # --- Incidents & Lessons ---
    def record_incident(self, team_id: str, kind: str, message: str, target: str = "") -> dict[str, Any]:
        team, _ = self._ensure_team(team_id)
        fp = fingerprint_error(kind, message)
        incidents = team["incidents"]
        entry = next((i for i in incidents if i["fingerprint"] == fp), None)
        if not entry:
            slug = re.sub(r"[^a-z0-9]+", "-", fp.lower()).strip("-")[:24] or "err"
            entry = {
                "id": f"i{len(incidents) + 1}-{slug}",
                "fingerprint": fp,
                "kind": str(kind or "error")[:40],
                "message": str(message or "")[:600],
                "target": str(target or "")[:120],
                "count": 0,
                "status": "open",
                "attempts": 0,
                "reopened": 0,
                "fixes": [],
                "created_at": _utc_now(),
            }
            incidents.append(entry)
            if len(incidents) > MAX_INCIDENTS:
                del incidents[: len(incidents) - MAX_INCIDENTS]
        entry["count"] += 1
        entry["message"] = str(message or "")[:600]
        entry["updated_at"] = _utc_now()
        if entry["status"] == "fixed":
            entry["status"] = "open"
            entry["reopened"] += 1
        self._save(team)
        return {"ok": True, "incident": entry}

    def resolve_incident(self, team_id: str, incident_key: str, verdict: str, note: str = "", files: list[str] | None = None) -> dict[str, Any]:
        team, _ = self._ensure_team(team_id)
        entry = next((i for i in team["incidents"] if i["id"] == incident_key or i["fingerprint"] == incident_key), None)
        if not entry:
            return {"ok": False, "code": "E_INCIDENT_NOT_FOUND", "error": f"Incident not found: {incident_key!r}"}
        v = str(verdict or "").strip().lower()
        if v == "fixing":
            entry["attempts"] += 1
            entry["status"] = "needs_human" if entry["attempts"] > MAX_REPAIR_ATTEMPTS else "fixing"
        elif v in ("fixed", "wontfix", "needs_human", "open"):
            entry["status"] = v
        else:
            return {"ok": False, "code": "E_INVALID_VERDICT", "error": f"Unknown verdict: {verdict!r}"}
        if note:
            entry["fixes"].append({"ts": _utc_now(), "note": str(note)[:600], "files": list(files or [])[:20]})
        self._save(team)
        return {"ok": True, "incident": entry}

    def add_lesson(self, team_id: str, fingerprint: str, root_cause: str, fix: str, files: list[str] | None = None) -> dict[str, Any]:
        team, _ = self._ensure_team(team_id)
        rc = str(root_cause or "").strip()[:400]
        fx = str(fix or "").strip()[:600]
        if not rc and not fx:
            return {"ok": False, "code": "E_EMPTY_LESSON", "error": "root_cause or fix is required."}
        lessons = team["lessons"]
        fp = str(fingerprint or "").strip()[:240]
        existing = next((l for l in lessons if (fp and l["fingerprint"] == fp) or (not fp and l["root_cause"] == rc and l["fix"] == fx)), None)
        if existing:
            existing.update({"root_cause": rc, "fix": fx, "files": list(files or [])[:20], "updated_at": _utc_now()})
            entry = existing
        else:
            entry = {
                "id": f"l{len(lessons) + 1}",
                "fingerprint": fp,
                "root_cause": rc,
                "fix": fx,
                "files": list(files or [])[:20],
                "hits": 0,
                "updated_at": _utc_now(),
            }
            lessons.append(entry)
            if len(lessons) > MAX_LESSONS:
                del lessons[: len(lessons) - MAX_LESSONS]
        self._save(team)
        return {"ok": True, "lesson": entry}

    def select_lessons(self, team_id: str, query: str = "", fingerprint: str = "", limit: int = 3, max_chars: int = 1200) -> dict[str, Any]:
        team, _ = self._ensure_team(team_id)
        q_tokens = _tokenize_terms(f"{query} {fingerprint}")
        scored: list[tuple[float, dict[str, Any]]] = []
        for entry in team["lessons"]:
            val = 10.0 if (fingerprint and entry["fingerprint"] == fingerprint) else 0.0
            hay_terms = set(_tokenize_terms(f"{entry['root_cause']} {entry['fix']} {' '.join(entry['files'])}"))
            for tok in set(q_tokens):
                if tok in hay_terms:
                    val += 1.0
            if val > 0:
                val += min(3, int(entry.get("hits", 0))) * 0.1
                scored.append((val, entry))
        scored.sort(key=lambda item: item[0], reverse=True)
        picked: list[dict[str, Any]] = []
        lines: list[str] = []
        used = 0
        for _, entry in scored:
            if len(picked) >= max(1, int(limit)):
                break
            line = f"- {entry['root_cause']} -> {entry['fix']}"
            if lines and used + len(line) > max_chars:
                break
            picked.append(entry)
            lines.append(line)
            used += len(line)
            entry["hits"] = int(entry.get("hits", 0)) + 1
        if picked:
            self._save(team)
        return {"ok": True, "lessons": picked, "text": "\n".join(lines)}

    def status(self, team_id: str, now_sec: float | None = None) -> dict[str, Any]:
        team, pool = self._ensure_team(team_id)
        now = _now_sec() if now_sec is None else float(now_sec)
        work = team["relay"]["work"]
        counts = {s: sum(1 for w in work if w["status"] == s) for s in ("pending", "running", "review", "completed", "failed")}
        lead = team["sessions"]["lead"]
        lead_meter = evaluate_watermark(lead["used_tokens"], team["window_tokens"], lead.get("last_compact_at", 0.0), now_sec=now)
        open_incidents = sum(1 for i in team["incidents"] if i["status"] == "open")
        return {
            "ok": True,
            "team_id": team["id"],
            "goal": team["goal"],
            "paused": team["paused"],
            "auto_repair": team["auto_repair"],
            "epoch": team["relay"]["epoch"],
            "relay_status": team["relay"]["status"],
            "inbox_size": len(team["relay"]["inbox"]),
            "work_counts": counts,
            "pool": pool.snapshot(),
            "lead_meter": lead_meter,
            "open_incidents": open_incidents,
            "lessons_count": len(team["lessons"]),
            "gc_preview": plan_gc(team, now_sec=now),
        }


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "forge_relay",
        "description": "Enqueue messages, begin a new Lead relay epoch, or commit a bounded handoff snapshot.",
        "inputSchema": {
            "type": "object",
            "required": ["team_id", "op"],
            "properties": {
                "team_id": {"type": "string"},
                "op": {"type": "string", "enum": ["enqueue", "begin", "commit"]},
                "message": {"type": "string"},
                "goal": {"type": "string"},
                "controller_id": {"type": "string"},
                "epoch": {"type": "integer"},
                "handoff": {"type": "object"},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_workboard",
        "description": "Manage review-gated tasks (add, dispatch, report to review, approve/reject).",
        "inputSchema": {
            "type": "object",
            "required": ["team_id", "op", "task_id"],
            "properties": {
                "team_id": {"type": "string"},
                "op": {"type": "string", "enum": ["add", "dispatch", "report", "review"]},
                "task_id": {"type": "string"},
                "subject": {"type": "string"},
                "scope": {"type": "string"},
                "child_id": {"type": "string"},
                "summary": {"type": "string"},
                "failed": {"type": "boolean"},
                "approved": {"type": "boolean"},
                "note": {"type": "string"},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_control",
        "description": "Control team concurrency (1..30, default 6), pause/resume, autorepair, reap timeouts, run GC, or inspect status.",
        "inputSchema": {
            "type": "object",
            "required": ["team_id", "action"],
            "properties": {
                "team_id": {"type": "string"},
                "action": {"type": "string", "enum": ["concurrency", "pause", "resume", "autorepair", "reap", "gc", "status"]},
                "value": {},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_compact",
        "description": "Record context token usage, evaluate 65%/85% watermarks, and optionally run cooldown-gated auto-compaction.",
        "inputSchema": {
            "type": "object",
            "required": ["team_id", "used_tokens"],
            "properties": {
                "team_id": {"type": "string"},
                "session_role": {"type": "string", "enum": ["lead", "member"], "default": "lead"},
                "session_id": {"type": "string"},
                "used_tokens": {"type": "integer"},
                "auto_compact": {"type": "boolean", "default": False},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_incident",
        "description": "Record a deduplicated error incident or update its repair verdict (open/fixing/fixed/wontfix/needs_human).",
        "inputSchema": {
            "type": "object",
            "required": ["team_id", "op"],
            "properties": {
                "team_id": {"type": "string"},
                "op": {"type": "string", "enum": ["record", "resolve", "list"]},
                "kind": {"type": "string"},
                "message": {"type": "string"},
                "target": {"type": "string"},
                "incident_key": {"type": "string"},
                "verdict": {"type": "string"},
                "note": {"type": "string"},
                "files": {"type": "array", "items": {"type": "string"}},
                "store_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_lessons",
        "description": "Add a verified root-cause lesson or select top <=3 relevant lessons for prompt injection.",
        "inputSchema": {
            "type": "object",
            "required": ["team_id", "op"],
            "properties": {
                "team_id": {"type": "string"},
                "op": {"type": "string", "enum": ["add", "select"]},
                "fingerprint": {"type": "string"},
                "root_cause": {"type": "string"},
                "fix": {"type": "string"},
                "files": {"type": "array", "items": {"type": "string"}},
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 3},
                "store_dir": {"type": "string"},
            },
        },
    },
]

_DEFAULT_ORCH = ForgeOrchestrator()


def _resolve_orch(args: dict[str, Any]) -> ForgeOrchestrator:
    store_dir = args.get("store_dir")
    return ForgeOrchestrator(store_dir=str(store_dir)) if store_dir else _DEFAULT_ORCH


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the Forge orchestrator engine."""
    args = dict(arguments or {})
    try:
        orch = _resolve_orch(args)
        team_id = args.get("team_id", "")
        if name == "forge_relay":
            op = str(args.get("op", "")).strip().lower()
            if op == "enqueue":
                return orch.relay_enqueue(team_id, args.get("message", ""), args.get("goal", ""))
            if op == "begin":
                return orch.relay_begin(team_id, args.get("controller_id", ""))
            if op == "commit":
                return orch.relay_commit(team_id, int(args.get("epoch", 0)), args.get("handoff") or {})
            return {"ok": False, "code": "E_UNKNOWN_OP", "error": f"Unknown forge_relay op: {op!r}"}
        if name == "forge_workboard":
            op = str(args.get("op", "")).strip().lower()
            tid = args.get("task_id", "")
            if op == "add":
                return orch.work_add(team_id, tid, args.get("subject", ""), args.get("scope", ""))
            if op == "dispatch":
                return orch.work_dispatch(team_id, tid, args.get("child_id", ""))
            if op == "report":
                return orch.work_report(team_id, tid, args.get("summary", ""), bool(args.get("failed", False)))
            if op == "review":
                return orch.work_review(team_id, tid, bool(args.get("approved", False)), args.get("note", ""))
            return {"ok": False, "code": "E_UNKNOWN_OP", "error": f"Unknown forge_workboard op: {op!r}"}
        if name == "forge_control":
            return orch.control(team_id, args.get("action", "status"), args.get("value"))
        if name == "forge_compact":
            return orch.update_watermark(
                team_id=team_id,
                session_role=args.get("session_role", "lead"),
                session_id=args.get("session_id", ""),
                used_tokens=int(args.get("used_tokens", 0)),
                auto_compact=bool(args.get("auto_compact", False)),
            )
        if name == "forge_incident":
            op = str(args.get("op", "list")).strip().lower()
            if op == "record":
                return orch.record_incident(team_id, args.get("kind", "error"), args.get("message", ""), args.get("target", ""))
            if op == "resolve":
                return orch.resolve_incident(team_id, args.get("incident_key", ""), args.get("verdict", ""), args.get("note", ""), args.get("files"))
            if op == "list":
                team, _ = orch._ensure_team(team_id)
                return {"ok": True, "incidents": list(team["incidents"])}
            return {"ok": False, "code": "E_UNKNOWN_OP", "error": f"Unknown forge_incident op: {op!r}"}
        if name == "forge_lessons":
            op = str(args.get("op", "select")).strip().lower()
            if op == "add":
                return orch.add_lesson(team_id, args.get("fingerprint", ""), args.get("root_cause", ""), args.get("fix", ""), args.get("files"))
            if op == "select":
                return orch.select_lessons(team_id, args.get("query", ""), args.get("fingerprint", ""), int(args.get("limit", 3)))
            return {"ok": False, "code": "E_UNKNOWN_OP", "error": f"Unknown forge_lessons op: {op!r}"}
        return {"ok": False, "code": "E_UNKNOWN_TOOL", "error": f"Unknown tool: {name!r}"}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return {"ok": False, "code": "E_INVALID_INPUT", "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Forge Orchestrator CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON.")
    parser.add_argument("--tool", type=str, help="Tool name to invoke.")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments.")
    parser.add_argument("--store-dir", type=str, default="", help="Optional team state directory.")
    ns = parser.parse_args(argv)

    if ns.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0
    if not ns.tool:
        parser.print_help()
        return 1
    try:
        parsed_args = json.loads(ns.args) if ns.args else {}
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "code": "E_BAD_JSON", "error": str(exc)}), file=sys.stderr)
        return 1
    if not isinstance(parsed_args, dict):
        print(json.dumps({"ok": False, "code": "E_BAD_ARGS", "error": "--args must be a JSON object"}), file=sys.stderr)
        return 1
    if ns.store_dir and "store_dir" not in parsed_args:
        parsed_args["store_dir"] = ns.store_dir
    result = handle_tool(ns.tool, parsed_args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
