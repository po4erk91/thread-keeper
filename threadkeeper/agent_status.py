"""Structured status snapshots for thread-keeper autonomous loops.

The MCP tools already expose human-readable task, loop, and RSS summaries.
This module is the stable, scriptable shape used by external UI clients such
as the macOS menu-bar widget.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from typing import Any

from .config import TASK_LOG_DIR
from .task_spool import open_spool_binary_read
from .db import get_db, read_db
from .github_budget import format_github_budget, github_budget_state
from .github_safety import sanitize_presentation_text
from .helpers import alive, fmt_age
from .read_context import is_read_only_call
from .agent_metadata import role_metadata
from .daemon_liveness import daemon_thread_status


_ROLE_HINTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bCANDIDATE REVIEWER\b", re.I), "candidate_reviewer"),
    (re.compile(r"\bPROPOSAL VERIFIER\b", re.I), "proposal_verifier"),
    (re.compile(r"\bDIALECTIC VALIDATOR\b", re.I), "dialectic_validator"),
    (re.compile(r"\bEVOLVE REVIEWER\b", re.I), "evolve_reviewer"),
    (re.compile(r"\bEVOLVE APPLIER\b", re.I), "evolve_applier"),
    (re.compile(r"\bPROBE RUNNER\b", re.I), "probe_runner"),
    (re.compile(r"\bMODEL ROUTER\b", re.I), "model_router"),
    (re.compile(r"\bCURATOR\b", re.I), "curator"),
    (re.compile(r"\bSHADOW LEARNING OBSERVER\b", re.I), "shadow_observer"),
    (re.compile(r"\bSHADOW REVIEW\b", re.I), "shadow_observer"),
    (re.compile(r"\bEXTRACT\b", re.I), "extract"),
    (re.compile(r"\bARCHIVIST\b", re.I), "archivist"),
)

_ROLE_DESCRIPTIONS: dict[str, str] = {
    "archivist": (
        "Imports and normalizes historical conversation data so older work "
        "can be searched and reused."
    ),
    "candidate_reviewer": (
        "Reviews extracted conversation candidates and decides what should "
        "become memory, a skill update, or a rejected false positive."
    ),
    "curator": (
        "Audits existing lessons and skills, looking for stale, duplicate, "
        "or patch-worthy knowledge."
    ),
    "dialectic_validator": (
        "Turns buffered user-model observations into evidence-backed claims "
        "about preferences, constraints, and working style."
    ),
    "model_router": (
        "Weekly reviews which CLI, model and effort each auto role runs on, "
        "and re-assigns them."
    ),
    "proposal_verifier": (
        "Tries to refute each memory write that background and session "
        "agents proposed, then accepts or rejects it."
    ),
    "evolve_applier": (
        "Repairs conflicted applier PRs first, then implements one roadmap "
        "issue at a time, then falls back to Curator memory-maintenance reports "
        "and promoted evolve suggestions."
    ),
    "evolve_reviewer": (
        "Audits thread-keeper for safety, leaks, optimization, and new ideas; "
        "updates the roadmap and opens GitHub issues."
    ),
    "extract": (
        "Converts decision-shaped conversation moments into pending review "
        "candidates for the learning pipeline."
    ),
    "probe_runner": (
        "Runs isolated reliability probes and records whether the system still "
        "handles known failure cases."
    ),
    "shadow_observer": (
        "Scans recent dialog for durable lessons, workflow corrections, and "
        "skill materialization opportunities."
    ),
    "auto_update": (
        "Checks the installed thread-keeper package or git checkout and applies "
        "safe daily updates when a newer version is available."
    ),
    "skill_update": (
        "Checks installed Skill.md directories for local mirror drift and "
        "source-tracked upstream updates, then mirrors successful updates."
    ),
}

_LOOP_DEFS: tuple[dict[str, Any], ...] = (
    {
        "id": "ingest",
        "name": "Ingest",
        "event": "ingest_pass",
        "interval": "INGEST_INTERVAL_S",
        "description": (
            "Watches CLI transcript files and imports new conversation messages "
            "into thread-keeper's dialog store."
        ),
        "work": "Reads CLI transcripts into dialog memory",
    },
    {
        "id": "retention",
        "name": "Retention",
        "event": "retention_pass",
        "interval": "RETENTION_INTERVAL_S",
        "description": (
            "Prunes opted-in high-volume SQLite tables and runs checkpoint/"
            "VACUUM maintenance for the local store."
        ),
        "work": "Prunes aged DB rows and compacts SQLite storage",
    },
    {
        "id": "shadow_review",
        "name": "Shadow review",
        "event": "shadow_review_pass",
        "interval": "SHADOW_REVIEW_INTERVAL_S",
        "role": "shadow_observer",
        "description": _ROLE_DESCRIPTIONS["shadow_observer"],
        "work": "Scans recent dialog for durable skills and lessons",
    },
    {
        "id": "extract",
        "name": "Extract",
        "event": "extract_pass",
        "interval": "EXTRACT_INTERVAL_S",
        "role": "extract",
        "description": _ROLE_DESCRIPTIONS["extract"],
        "work": "Harvests decision-shaped dialog into review candidates",
        "backlog_sql": "SELECT COUNT(*) FROM extract_candidates WHERE status='pending'",
        "backlog_label": "pending candidates",
    },
    {
        "id": "candidate_reviewer",
        "name": "Candidate reviewer",
        "event": "candidate_review_pass",
        "interval": "CANDIDATE_REVIEW_INTERVAL_S",
        "threshold": "CANDIDATE_REVIEW_MIN",
        "role": "candidate_reviewer",
        "description": _ROLE_DESCRIPTIONS["candidate_reviewer"],
        "work": "Reviews pending candidates into skills, notes, or rejects",
        "backlog_sql": "SELECT COUNT(*) FROM extract_candidates WHERE status='pending'",
        "backlog_label": "pending candidates",
    },
    {
        "id": "proposal_reviewer",
        "name": "Proposal reviewer",
        "event": "proposal_review_pass",
        "interval": "PROPOSAL_REVIEW_INTERVAL_S",
        "role": "proposal_verifier",
        "description": _ROLE_DESCRIPTIONS["proposal_verifier"],
        "work": "Decides proposed memory writes and applies the accepted ones",
        "backlog_sql": "SELECT COUNT(*) FROM memory_proposals WHERE status='pending'",
        "backlog_label": "pending proposals",
    },
    {
        "id": "curator",
        "name": "Curator",
        "event": "curator_pass",
        "interval": "CURATOR_INTERVAL_S",
        "threshold": "CURATOR_MIN_LESSONS",
        "role": "curator",
        "description": _ROLE_DESCRIPTIONS["curator"],
        "work": "Audits lessons and skills for patch, prune, consolidate",
        "backlog_sql": "SELECT COUNT(*) FROM skill_usage WHERE classification='production'",
        "backlog_label": "tracked skills",
    },
    {
        "id": "dialectic_miner",
        "name": "Dialectic miner",
        "event": "dialectic_mine_pass",
        "interval": "DIALECTIC_MINE_INTERVAL_S",
        "description": (
            "Mechanically captures user replies and nearby context into a "
            "buffer before any LLM interpretation happens."
        ),
        "work": "Captures user replies into dialectic observation buffer",
        "backlog_sql": (
            "SELECT COUNT(*) FROM dialectic_observations "
            "WHERE status='pending' AND claimed_at IS NULL"
        ),
        "backlog_label": "pending observations",
    },
    {
        "id": "dialectic_validator",
        "name": "Dialectic validator",
        "event": "dialectic_validate_pass",
        "interval": "DIALECTIC_VALIDATE_INTERVAL_S",
        "threshold": "DIALECTIC_VALIDATE_MIN",
        "role": "dialectic_validator",
        "description": _ROLE_DESCRIPTIONS["dialectic_validator"],
        "work": "Turns pending observations into user-model claims",
        "backlog_sql": (
            "SELECT COUNT(*) FROM dialectic_observations "
            "WHERE status='pending' AND claimed_at IS NULL"
        ),
        "backlog_label": "pending observations",
    },
    {
        "id": "model_router",
        "name": "Model router",
        "event": "model_router_pass",
        "interval": "MODEL_ROUTER_INTERVAL_S",
        "role": "model_router",
        "description": _ROLE_DESCRIPTIONS["model_router"],
        "work": "Re-assigns CLI, model and effort for roles set to auto",
    },
    {
        "id": "evolve_review",
        "name": "Evolve reviewer",
        "event": "evolve_review_pass",
        "interval": "EVOLVE_REVIEW_INTERVAL_S",
        "threshold": "EVOLVE_REVIEW_MIN",
        "role": "evolve_reviewer",
        "description": _ROLE_DESCRIPTIONS["evolve_reviewer"],
        "work": "Audits thread-keeper and creates roadmap issues",
        "backlog_sql": (
            "SELECT COUNT(*) FROM evolve WHERE applied=0 "
            "AND COALESCE(status,'pending')='pending'"
        ),
        "backlog_label": "legacy pending suggestions",
        "ready_on_due": True,
    },
    {
        "id": "evolve_apply",
        "name": "Evolve applier",
        "event": "evolve_apply_pass",
        "result_events": (
            "evolve_apply_pass",
            "curator_report_applied",
            "evolve_applied",
        ),
        "interval": "EVOLVE_APPLY_INTERVAL_S",
        "role": "evolve_applier",
        "description": _ROLE_DESCRIPTIONS["evolve_applier"],
        "work": "Implements one open roadmap issue",
        "backlog_metric": "evolve_apply",
        "backlog_label": "apply work items",
        "ready_backlog_min": 1,
    },
    {
        "id": "probe",
        "name": "Probe",
        "event": "probe_pass",
        "interval": "PROBE_INTERVAL_S",
        "role": "probe_runner",
        "description": _ROLE_DESCRIPTIONS["probe_runner"],
        "work": "Runs isolated reliability probes and grades results",
        "backlog_metric": "probe_due",
        "backlog_label": "due probes",
        "ready_backlog_min": 1,
    },
    {
        "id": "thread_janitor",
        "name": "Thread janitor",
        "event": "janitor_pass",
        "interval": "THREAD_JANITOR_INTERVAL_S",
        "description": (
            "Closes stale active threads so completed work can be reviewed, "
            "learned from, and removed from the active queue."
        ),
        "work": "Closes stale threads so review/learning can fire",
        "backlog_sql": "SELECT COUNT(*) FROM threads WHERE state IN ('active','idle')",
        "backlog_label": "open or idle threads",
    },
    {
        "id": "auto_update",
        "name": "Auto update",
        "event": "auto_update_pass",
        "interval": "AUTO_UPDATE_INTERVAL_S",
        "description": _ROLE_DESCRIPTIONS["auto_update"],
        "work": "Checks for and applies safe thread-keeper updates",
    },
    {
        "id": "skill_update",
        "name": "Skill updater",
        "event": "skill_update_pass",
        "interval": "SKILL_UPDATE_INTERVAL_S",
        "description": _ROLE_DESCRIPTIONS["skill_update"],
        "work": "Checks installed skills for updates and mirrors them",
        "backlog_sql": "SELECT COUNT(*) FROM skill_usage WHERE classification='production'",
        "backlog_label": "tracked skills",
    },
    {
        "id": "spawn_budget", "name": "Spawn watchdog",
        "event": "spawn_budget_pass", "interval": "SPAWN_BUDGET_POLL_S",
        "enable_any": ("SPAWN_BUDGET_MB", "SPAWN_MAX_RUNTIME_S"),
        "liveness_only": True,
        "work": "Monitors child memory and runtime limits",
    },
    {
        "id": "memory_guard", "name": "Memory guard",
        "event": "memory_guard_pass", "interval": "MEMORY_GUARD_POLL_S",
        "enable_any": ("MEMORY_GUARD_WARN_MB", "MEMORY_GUARD_KILL_MB",
                       "MEMORY_GUARD_AGG_WARN_MB", "MEMORY_GUARD_AGG_KILL_MB"),
        "liveness_only": True,
        "work": "Monitors server memory limits",
    },
)

# This is the daemon registry as well as the status-loop registry.  Imports
# remain lazy in the supervisor so merely rendering status never imports every
# daemon module (or starts a background loop as a side effect).
_DAEMON_BINDINGS: dict[str, tuple[str, str, str]] = {
    "spawn_budget": ("spawn_budget", "spawn_budget", "start_budget_daemon"),
    "memory_guard": ("memory_guard", "memory_guard", "start_memory_guard_daemon"),
    "ingest": ("thread-keeper-live-ingest", "ingest", "_start_background_ingester"),
    "retention": ("retention", "retention", "start_retention_daemon"),
    "shadow_review": ("shadow_review", "shadow_review", "start_shadow_daemon"),
    "extract": ("extract_daemon", "extract_daemon", "start_extract_daemon"),
    "candidate_reviewer": (
        "candidate_reviewer", "candidate_reviewer", "start_candidate_reviewer_daemon",
    ),
    "proposal_reviewer": (
        "proposal_reviewer", "proposal_reviewer", "start_proposal_reviewer_daemon",
    ),
    "curator": ("curator", "curator", "start_curator_daemon"),
    "dialectic_miner": (
        "dialectic_miner", "dialectic_miner", "start_dialectic_miner_daemon",
    ),
    "dialectic_validator": (
        "dialectic_validator", "dialectic_validator", "start_dialectic_validator_daemon",
    ),
    "model_router": ("model_router", "model_router", "start_model_router_daemon"),
    "evolve_review": ("evolve_daemon", "evolve_daemon", "start_evolve_daemon"),
    "evolve_apply": (
        "evolve_applier_daemon", "evolve_applier", "start_evolve_applier_daemon",
    ),
    "probe": ("probe_daemon", "probe_daemon", "start_probe_daemon"),
    "thread_janitor": ("thread_janitor", "thread_janitor", "start_thread_janitor"),
    "auto_update": ("auto_update_daemon", "auto_update", "start_auto_update_daemon"),
    "skill_update": ("skill_update_daemon", "skill_updater", "start_skill_update_daemon"),
}
for _loop_def in _LOOP_DEFS:
    _thread_name, _module_name, _start_name = _DAEMON_BINDINGS[_loop_def["id"]]
    _loop_def.update(
        thread_name=_thread_name,
        starter_module=_module_name,
        starter_name=_start_name,
    )


def daemon_enabled(loop: dict[str, Any], settings: Any) -> bool:
    """Apply the registry's interval and optional safety enable conditions."""
    if float(getattr(settings, loop["interval"], 0) or 0) <= 0:
        return False
    conditions = loop.get("enable_any")
    if conditions is None:
        return True
    return bool(settings.BACKGROUND_DAEMONS_ALLOWED and any(
        float(getattr(settings, name, 0) or 0) > 0 for name in conditions
    ))


_RESULT_WINDOW_S = 3600
_RESULT_SUMMARY_LIMIT = 240
_ISSUE_BACKLOG_CACHE: dict[str, int] = {"at": 0, "count": 0}
_APPLIER_PR_CACHE: dict[str, int] = {"at": 0, "count": 0}


def _detect_role(prompt: str) -> str:
    haystack = (prompt or "")[:1200]
    for pattern, role in _ROLE_HINTS:
        if pattern.search(haystack):
            return role
    return ""


def _task_role(role: str | None, prompt: str | None) -> str:
    """Use stored metadata; infer roles only for legacy rows without one."""
    return (role or "").strip() or _detect_role(prompt or "")


def _task_classification(role: str | None, prompt: str | None) -> tuple[str, str, str]:
    resolved_role = _task_role(role, prompt)
    loop = _role_to_loop().get(resolved_role)
    if loop:
        return resolved_role, loop["id"], loop["name"]
    return resolved_role, "", resolved_role or "child"


def _compact_work(prompt: str, limit: int = 140) -> str:
    text = " ".join(line.strip() for line in prompt.splitlines() if line.strip())
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "..."


def _description_for_role(role: str) -> str:
    if role in _ROLE_DESCRIPTIONS:
        return _ROLE_DESCRIPTIONS[role]
    return "Spawned child task; inspect the current work line for its prompt."


def _status_for(pid: int | None, ended_at: int | None) -> str:
    if ended_at:
        return "done"
    if not pid or pid <= 0:
        return "visible"
    return "running" if alive(pid) else "dead?"


def _refresh_rss(conn) -> None:
    """Refresh task liveness/RSS in observation-only mode.

    Status reads measure only and never kill or respawn; lifecycle
    enforcement stays daemon-owned.
    """
    try:
        from .spawn_budget import _refresh_all_running

        _refresh_all_running(conn, enforce=False)
    except Exception:
        # A status widget should degrade to the last cached RSS instead of
        # failing when ps is briefly unavailable or the DB is locked.
        return


def _running_agents(conn, now: int, limit: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, pid, parent_cid, spawned_cid, cwd, prompt, role, started_at, "
        "ended_at, return_code, rss_kb, rss_updated_at "
        "FROM tasks WHERE ended_at IS NULL "
        "ORDER BY started_at DESC, id DESC LIMIT ?",
        (max(0, int(limit)),),
    ).fetchall()

    agents: list[dict[str, Any]] = []
    for row in rows:
        prompt = row["prompt"] or ""
        role, loop_id, loop_name = _task_classification(row["role"], prompt)
        cid = row["spawned_cid"] or ""
        name = role or (cid[:8] if cid else row["id"])
        rss_kb = row["rss_kb"] or 0
        elapsed_s = max(0, now - int(row["started_at"] or now))
        agents.append({
            "task_id": row["id"],
            "name": name,
            "role": role,
            "loop_id": loop_id,
            "loop_name": loop_name,
            "description": _description_for_role(role),
            "status": _status_for(row["pid"], row["ended_at"]),
            "work": _compact_work(prompt),
            "pid": row["pid"],
            "parent_cid": row["parent_cid"],
            "spawned_cid": row["spawned_cid"],
            "cwd": row["cwd"],
            "started_at": row["started_at"],
            "elapsed_s": elapsed_s,
            "elapsed": fmt_age(elapsed_s),
            "rss_kb": rss_kb,
            "rss_mb": rss_kb // 1024,
            "rss_updated_at": row["rss_updated_at"],
            "return_code": row["return_code"],
        })

    return agents


def _running_summary(conn) -> dict[str, dict[str, int]]:
    """Aggregate cached workers, reading prompt prefixes only for legacy roles."""
    whitespace = (
        " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680"
        "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
        "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
    )
    rows = conn.execute(
        "SELECT role, CASE WHEN TRIM(COALESCE(role, ''), ?) = '' "
        "THEN SUBSTR(prompt, 1, 1200) ELSE '' END AS legacy_prompt, "
        "COUNT(*) AS count, SUM(COALESCE(rss_kb, 0)) AS rss_kb, "
        "SUM(COALESCE(rss_kb, 0) / 1024) AS rss_mb "
        "FROM tasks WHERE ended_at IS NULL GROUP BY role, legacy_prompt",
        (whitespace,),
    )
    summary: dict[str, dict[str, int]] = {}
    for row in rows:
        role = _task_role(row["role"], row["legacy_prompt"])
        totals = summary.setdefault(role, {"count": 0, "rss_kb": 0, "rss_mb": 0})
        for key in totals:
            totals[key] += row[key]
    return summary


def _scalar(conn, sql: str) -> int:
    try:
        row = conn.execute(sql).fetchone()
    except Exception:
        return 0
    if not row:
        return 0
    value = row[0]
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _probe_due_count(conn, now: int) -> int:
    from . import config

    cutoff = int(now) - int(getattr(config, "PROBE_COOLDOWN_S", 0) or 0)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM probes p "
            "WHERE p.enabled = 1 "
            "  AND p.grader IN ('regex','exact') "
            "  AND p.expected_pattern IS NOT NULL AND p.expected_pattern != '' "
            "  AND NOT EXISTS ("
            "    SELECT 1 FROM probe_results r "
            "    WHERE r.category = p.category AND r.created_at >= ?"
            "  )",
            (cutoff,),
        ).fetchone()
    except Exception:
        return 0
    return int((row[0] if row else 0) or 0)


def _curator_report_apply_count(conn) -> int:
    try:
        from .evolve_applier import _pending_curator_reports

        return len(_pending_curator_reports(conn))
    except Exception:
        return 0


def _roadmap_issue_apply_count(conn, now: int) -> int:
    if now - _ISSUE_BACKLOG_CACHE["at"] < 300:
        return _ISSUE_BACKLOG_CACHE["count"]
    try:
        from .evolve_applier import _open_roadmap_issues

        issues, err = _open_roadmap_issues(conn)
    except Exception:
        return _ISSUE_BACKLOG_CACHE["count"]
    if err:
        return _ISSUE_BACKLOG_CACHE["count"]
    _ISSUE_BACKLOG_CACHE["at"] = int(now)
    _ISSUE_BACKLOG_CACHE["count"] = len(issues)
    return len(issues)


def _applier_pr_apply_count(now: int) -> int:
    """Open applier PRs the applier will act on: repair, update, or merge."""
    if now - _APPLIER_PR_CACHE["at"] < 300:
        return _APPLIER_PR_CACHE["count"]
    try:
        from .evolve_applier import _applier_pr_queue

        queue, err = _applier_pr_queue()
    except Exception:
        return _APPLIER_PR_CACHE["count"]
    if err:
        return _APPLIER_PR_CACHE["count"]
    count = sum(1 for action, _pr in queue if action != "wait")
    _APPLIER_PR_CACHE["at"] = int(now)
    _APPLIER_PR_CACHE["count"] = count
    return count


def _backlog_count(
    conn,
    loop: dict[str, Any],
    now: int,
    *,
    allow_external: bool = True,
) -> int:
    if loop.get("backlog_metric") == "probe_due":
        return _probe_due_count(conn, now)
    if loop.get("backlog_metric") == "evolve_apply":
        local_backlog = _scalar(
            conn,
            "SELECT COUNT(*) FROM evolve WHERE applied=0 "
            "AND COALESCE(status,'pending')='promoted'",
        )
        if not allow_external:
            return local_backlog
        if is_read_only_call():
            return (
                local_backlog
                + _APPLIER_PR_CACHE["count"]
                + _curator_report_apply_count(conn)
                + _ISSUE_BACKLOG_CACHE["count"]
            )
        return (
            _applier_pr_apply_count(now)
            + local_backlog
            + _curator_report_apply_count(conn)
            + _roadmap_issue_apply_count(conn, now)
        )
    if loop.get("backlog_sql"):
        return _scalar(conn, loop["backlog_sql"])
    return 0


def _last_event(conn, kind: str | tuple[str, ...], now: int) -> dict[str, Any]:
    kinds = (kind,) if isinstance(kind, str) else tuple(k for k in kind if k)
    if not kinds:
        kinds = ("",)
    placeholders = ",".join("?" for _ in kinds)
    try:
        row = conn.execute(
            f"SELECT summary, created_at FROM events WHERE kind IN ({placeholders}) "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            kinds,
        ).fetchone()
    except Exception:
        return {
            "summary": "",
            "at": None,
            "age_s": None,
            "age": "never",
        }
    if not row:
        return {
            "summary": "",
            "at": None,
            "age_s": None,
            "age": "never",
        }
    age_s = max(0, now - int(row["created_at"] or now))
    return {
        "summary": row["summary"] or "",
        "at": row["created_at"],
        "age_s": age_s,
        "age": fmt_age(age_s),
    }


def _last_successful_pass(conn, kind: str | tuple[str, ...], now: int) -> dict[str, Any]:
    """Latest non-failing completed pass.

    Running/lock rows only prove that the scheduler woke up. ``ERR`` and spawn
    failures prove the opposite of health and must not refresh the success
    clock; otherwise a permanently blocked loop reports ``verdict=ok`` forever.
    """
    kinds = (kind,) if isinstance(kind, str) else tuple(k for k in kind if k)
    if not kinds:
        kinds = ("",)
    placeholders = ",".join("?" for _ in kinds)
    from .notify import classify_summary
    try:
        rows = conn.execute(
            f"SELECT summary, created_at FROM events WHERE kind IN ({placeholders}) "
            "AND lower(COALESCE(summary, '')) NOT LIKE '%_running%' "
            "AND lower(COALESCE(summary, '')) NOT LIKE '%single-flight lock%' "
            "ORDER BY created_at DESC, id DESC",
            kinds,
        )
        row = next(
            (r for r in rows if classify_summary(r["summary"] or "") != "failure"),
            None,
        )
    except Exception:
        row = None
    if not row:
        return {"summary": "", "at": None, "age_s": None, "age": "never"}
    age_s = max(0, now - int(row["created_at"] or now))
    return {
        "summary": row["summary"] or "",
        "at": row["created_at"],
        "age_s": age_s,
        "age": fmt_age(age_s),
    }


def _daemon_health(
    conn, loop: dict[str, Any], interval_s: float, now: int
) -> dict[str, Any]:
    """Return local-or-host daemon liveness plus a non-destructive verdict."""
    from . import config

    enabled = daemon_enabled(loop, config)

    local = daemon_thread_status(loop["thread_name"])
    observed_at = None
    # Thin servers cannot enumerate the daemon host's threads.  Prefer a fresh
    # host observation when no local live thread exists.
    if (
        not local["thread_alive"]
        and config.DAEMON_HOST_ENABLED
        and config.PROCESS_ROLE == "server"
    ):
        try:
            row = conn.execute(
                "SELECT thread_alive, thread_started_at, observed_at "
                "FROM daemon_health WHERE name=?",
                (loop["id"],),
            ).fetchone()
        except Exception:
            row = None
        if row:
            local = {
                "thread_alive": bool(row["thread_alive"]),
                "thread_started_at": row["thread_started_at"],
            }
            observed_at = row["observed_at"]
            max_age = max(2.0, float(config.DAEMON_SUPERVISOR_INTERVAL_S or 0) * 2)
            if now - int(observed_at or 0) > max_age:
                local["thread_alive"] = False

    successful = _last_successful_pass(
        conn, loop.get("result_events", loop["event"]), now
    )
    started_at = local["thread_started_at"]
    success_at = successful["at"]
    if success_at is not None and started_at is not None and success_at < started_at:
        success_at = None  # a restart gets a full stale grace window
    if success_at is None and started_at is not None:
        success_age_s: int | None = max(0, now - int(started_at))
    elif success_at is None:
        success_age_s = None
    else:
        success_age_s = max(0, now - int(success_at))

    if not enabled:
        verdict = "disabled"
    elif not local["thread_alive"]:
        verdict = "dead"
    else:
        intervals = max(1, int(getattr(config, "DAEMON_STALE_INTERVALS", 3) or 3))
        stale_after_s = max(1.0, interval_s) * intervals
        stale = (
            not loop.get("liveness_only")
            and success_age_s is not None
            and success_age_s > stale_after_s
        )
        verdict = "stale" if stale else "ok"
    return {
        "thread_alive": bool(local["thread_alive"]),
        "thread_started_at": started_at,
        "thread_observed_at": observed_at,
        "last_success_at": successful["at"],
        "last_success_age_s": success_age_s,
        "last_success_age": fmt_age(success_age_s) if success_age_s is not None else "never",
        "verdict": verdict,
    }


_BUDGET_BLOCK_LABELS = {
    "memory": "Spawn blocked: memory budget",
    "tokens": "Spawn blocked: daily token budget",
    "cost": "Spawn blocked: daily cost budget",
}


def _human_summary(summary: str, fallback: str) -> str:
    from .notify import budget_refusal_kind

    s = (summary or "").strip()
    if not s:
        return fallback
    if "research_unavailable reason=" in s:
        if s.startswith("spawned audit"):
            return "Repository audit started; public research unavailable"
        return "Public research unavailable; repository audit remains available"
    if s.startswith("spawn_error"):
        if budget := budget_refusal_kind(s):
            return _BUDGET_BLOCK_LABELS[budget]
        if "Argument list too long" in s:
            return "Spawn failed: prompt too large"
        return "Spawn failed"
    if ":: ERR" in s:
        if budget := budget_refusal_kind(s):
            return _BUDGET_BLOCK_LABELS[budget]
        if "Argument list too long" in s:
            return "Spawn failed: prompt too large"
        return "Spawn failed"
    if "spawn_failed" in s:
        if "Argument list too long" in s:
            return "Spawn failed: prompt too large"
        return "Spawn failed"
    if " ok task=" in s or s.startswith("ok task=") or s.startswith("spawned"):
        m = re.search(r"pending_batch=(\d+)\s+total=(\d+)", s)
        if m:
            return f"Spawned reviewer for {m.group(1)} of {m.group(2)} pending items"
        if "pending=" in s:
            m = re.search(r"pending=(\d+)", s)
            if m:
                return f"Spawned reviewer for {m.group(1)} pending items"
        if "lessons=" in s or "skills=" in s or "concepts=" in s:
            bits = " ".join(re.findall(r"(?:lessons|skills|concepts)=\d+", s))
            return f"Spawned curator ({bits})" if bits else "Spawned curator"
        return "Spawned child worker"
    if s == "no_pending":
        return "No pending work"
    if s == "no_promoted":
        return "No promoted suggestions"
    if s == "no_apply_work":
        return "No apply work"
    if s == "no_due":
        return "No due work"
    if s == "no_stale":
        return "No stale threads"
    if s == "no_user_dialog":
        return "No new user dialog"
    if s.startswith("low_signal reason=routine_user_turns"):
        return "Only routine user replies in the new dialog"
    if s == "unchanged_inputs":
        return "Audit inputs unchanged"
    if s.startswith("graded=") or s.startswith("ok "):
        return s
    if s.startswith("curator_report="):
        return "Applying curator report"
    if s.startswith("below_threshold"):
        return s.replace("_", " ")
    return s[:140]


def _loop_status(
    conn,
    loop: dict[str, Any],
    agents_by_role: dict[str, list[dict[str, Any]]],
    summary_by_role: dict[str, dict[str, int]],
    now: int,
    *,
    allow_external: bool = True,
) -> dict[str, Any]:
    from . import config

    interval_s = float(getattr(config, loop["interval"], 0) or 0)
    enabled = daemon_enabled(loop, config)
    threshold = int(getattr(config, loop.get("threshold", ""), 0) or 0)
    ready_backlog_min = int(loop.get("ready_backlog_min", 0) or 0)
    backlog = _backlog_count(conn, loop, now, allow_external=allow_external)
    last = _last_event(conn, loop.get("result_events", loop["event"]), now)
    health = _daemon_health(conn, loop, interval_s, now)
    running = agents_by_role.get(loop.get("role", ""), [])
    totals = summary_by_role.get(loop.get("role", ""), {}) if loop.get("role") else {}
    running_count = totals.get("count", 0)
    rss_mb = totals.get("rss_mb", 0)
    due = False
    if enabled and not loop.get("liveness_only"):
        last_at = last["at"]
        if last_at is None:
            due = loop.get("event") != "ingest_pass"
        else:
            due = now >= int(last_at) + int(interval_s)

    if running_count:
        status = "running"
    elif not enabled:
        status = "off"
    elif loop.get("ready_on_due") and due:
        status = "ready"
    elif ready_backlog_min and backlog >= ready_backlog_min:
        status = "ready"
    elif threshold and backlog >= threshold and due:
        status = "ready"
    else:
        status = "idle"

    work = loop["work"]
    last_summary = sanitize_presentation_text(last["summary"])
    if running_count:
        work = running[0]["work"] if running else loop["work"]
    elif status == "ready":
        work = loop["work"]
    elif last_summary:
        work = _human_summary(last_summary, loop["work"])

    curator_batches: dict[str, object] = {}
    if loop["id"] == "curator":
        try:
            from .curator import curator_pass_status

            curator_batches = curator_pass_status(conn)
        except Exception:
            curator_batches = {}

    return {
        "id": loop["id"],
        "name": loop["name"],
        "description": loop.get("description", loop["work"]),
        "status": status,
        "enabled": enabled,
        "due": due,
        "interval_s": interval_s,
        "threshold": threshold,
        "ready_backlog_min": ready_backlog_min,
        "work": work,
        "last_summary": last_summary,
        "last_at": last["at"],
        "last_age_s": last["age_s"],
        "last_age": last["age"],
        "backlog_count": backlog,
        "backlog_label": loop.get("backlog_label", ""),
        "running_agents": running,
        "running_agent_count": running_count,
        "rss_mb": rss_mb,
        "rss_kb": totals.get("rss_kb", 0),
        **({"batches": curator_batches} if curator_batches else {}),
        **health,
    }


def _loop_statuses(
    conn,
    agents: list[dict[str, Any]],
    summary_by_role: dict[str, dict[str, int]],
    now: int,
    *,
    allow_external: bool = True,
) -> list[dict[str, Any]]:
    agents_by_role: dict[str, list[dict[str, Any]]] = {}
    for agent in agents:
        role = agent.get("role") or ""
        if role:
            agents_by_role.setdefault(role, []).append(agent)
    loops: list[dict[str, Any]] = []
    for index, loop in enumerate(_LOOP_DEFS):
        row = _loop_status(
            conn,
            loop,
            agents_by_role,
            summary_by_role,
            now,
            allow_external=allow_external,
        )
        row["_order"] = index
        loops.append(row)

    status_order = {"running": 0, "ready": 1, "idle": 2, "off": 3}
    loops.sort(key=lambda row: (status_order.get(row["status"], 9), row["_order"]))
    for row in loops:
        row.pop("_order", None)
    return loops


def daemon_liveness_statuses(conn=None, now: int | None = None) -> list[dict[str, Any]]:
    """Read-only daemon-thread liveness rows for status tools and dashboards."""
    own_conn = conn is None
    if conn is None:
        conn = get_db()
    at = int(time.time() if now is None else now)
    try:
        from . import config

        rows = []
        for loop in _LOOP_DEFS:
            interval_s = float(getattr(config, loop["interval"], 0) or 0)
            rows.append({
                "id": loop["id"],
                "name": loop["name"],
                "enabled": interval_s > 0,
                "interval_s": interval_s,
                **_daemon_health(conn, loop, interval_s, at),
            })
        return rows
    finally:
        if own_conn:
            conn.close()


def _role_to_loop() -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for loop in _LOOP_DEFS:
        role = loop.get("role")
        if role:
            out[role] = {"id": loop["id"], "name": loop["name"]}
    return out


def _read_log_sample(task_id: str, max_head: int = 16_384, max_tail: int = 65_536) -> str:
    path = TASK_LOG_DIR / f"{task_id}.log"
    try:
        with open_spool_binary_read(path) as f:
            head = f.read(max_head)
            try:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - max_tail))
                tail = f.read(max_tail)
            except OSError:
                tail = b""
    except OSError:
        return ""
    if tail and tail != head:
        data = head + b"\n" + tail
    else:
        data = head
    return data.decode("utf-8", errors="replace")


def _clean_result_line(line: str) -> str:
    line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line)
    line = re.sub(r"\s+", " ", line).strip()
    return sanitize_presentation_text(line)


# Enumerated / bulleted lines ("d. …", "4) …", "- …") are prompt formatting
# echoed into the child log, never the child's own final result line. Without
# this gate the shadow prompt's own instruction — "d. Output `MATERIALIZED:
# <slug-or-skill>` on success." — matched the materialized heuristic below and
# surfaced as a completed-result notification.
_PROMPT_BULLET_RE = re.compile(r"^(?:[a-z0-9]{1,2}[.)]|[-*•])\s")


def _is_result_line(line: str) -> bool:
    clean = _clean_result_line(line)
    if not clean:
        return False
    lower = clean.lower()
    if lower.startswith(("skip:", "output", "do,", "hard constraints")):
        return False
    if _PROMPT_BULLET_RE.match(lower):
        return False
    if "mark_skill_materialized" in lower or "<slug" in lower:
        # Tool-name / placeholder mentions are prompt instructions, not output.
        return False
    if "write the report.md" in lower or "close with the literal" in lower:
        return False
    if "not inside a trusted directory" in lower:
        return False
    if re.search(r"\bprocessed\s+\d+\s+candidates\b", lower):
        return True
    if lower.startswith("materialized:"):
        return True
    if "curator pass complete" in lower:
        return True
    if "report written" in lower or "report is at" in lower:
        return True
    if "evolve_apply_complete" in lower:
        return True
    if "materialized" in lower and ("skill" in lower or "lesson" in lower):
        return True
    if re.search(r"\b(created|patched|updated)\s+(a\s+)?skill\b", lower):
        return True
    return False


def extract_useful_result(task_id: str) -> str:
    sample = _read_log_sample(task_id)
    if not sample:
        return ""
    lines = [_clean_result_line(line) for line in sample.splitlines()]
    lines = [line for line in lines if line]

    # Prefer final summaries near the end, but still catch one-line outputs at
    # the top of short logs such as "Report written to ...".
    for line in reversed(lines):
        if _is_result_line(line):
            return line[:_RESULT_SUMMARY_LIMIT]
    for line in lines[:40]:
        if _is_result_line(line):
            return line[:_RESULT_SUMMARY_LIMIT]
    return ""


def _recent_materializations(conn, now: int, limit: int) -> list[dict[str, Any]]:
    """Name actual writes, including foreground writes without a child task."""
    from . import config
    from .notify import _fmt_skill, _fmt_lesson

    enabled = float(getattr(config, "NOTIFY_POLL_S", 0) or 0) > 0
    rows = conn.execute(
        "SELECT id, kind, target, summary, created_at FROM events "
        "WHERE kind IN ('skill_create', 'skill_materialized', 'lesson_append') "
        "AND NOT EXISTS (SELECT 1 FROM skill_usage s WHERE s.name=events.target "
        "AND s.classification='fixture' AND events.kind LIKE 'skill_%') "
        "AND created_at>=? ORDER BY created_at DESC, id DESC LIMIT ?",
        (now - _RESULT_WINDOW_S, int(limit)),
    ).fetchall()
    results = []
    for row in rows:
        skill = row["kind"] != "lesson_append"
        title, summary = (_fmt_skill if skill else _fmt_lesson)(dict(row))
        if not summary:
            continue
        age_s = max(0, now - row["created_at"])
        results.append({
            "id": f"materialization:{row['id']}",
            "task_id": "",
            "role": "skill" if skill else "lesson",
            "loop_id": "",
            "loop_name": "Skill" if skill else "Lesson",
            "title": title,
            "summary": summary,
            "ended_at": row["created_at"],
            "age_s": age_s,
            "age": fmt_age(age_s),
            "notify": enabled and bool(
                config.NOTIFY_SKILL_MATERIALIZED if skill else config.NOTIFY_LESSON
            ),
        })
    return results


def _recent_results(conn, now: int, limit: int = 10) -> list[dict[str, Any]]:
    # Event-backed materializations carry names and per-category toggles.
    # Generic completion reports remain in history without duplicate banners.
    materializations = _recent_materializations(conn, now, limit)
    rows = conn.execute(
        "SELECT id, prompt, role, ended_at, return_code FROM tasks "
        "WHERE ended_at IS NOT NULL AND return_code=0 AND ended_at>=? "
        "ORDER BY ended_at DESC LIMIT ?",
        (now - _RESULT_WINDOW_S, int(limit) * 3),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        prompt = row["prompt"] or ""
        role, loop_id, label = _task_classification(row["role"], prompt)
        summary = extract_useful_result(row["id"])
        if not summary and not (row["role"] or "").strip():
            continue
        summary = summary or "Task completed."
        ended_at = int(row["ended_at"] or now)
        age_s = max(0, now - ended_at)
        results.append({
            "id": f"{row['id']}:{ended_at}",
            "task_id": row["id"],
            "role": role,
            "loop_id": loop_id,
            "loop_name": label,
            "title": f"{label} completed",
            "summary": summary,
            "ended_at": ended_at,
            "age_s": age_s,
            "age": fmt_age(age_s),
            "notify": False,
        })
        if len(results) >= limit:
            break
    return sorted(materializations + results, key=lambda r: r["ended_at"],
                  reverse=True)[:limit]


def _recent_failures(conn, now: int, limit: int = 10) -> list[dict[str, Any]]:
    """Loop/spawn failures for the menu-bar app's notification pipeline (#257).

    Two sources, mirroring `notify.py`: dead children (a spawned child that
    ended non-zero — the subscription-died-mid-run case that stays silent
    otherwise) and loop admission failures (a `*_pass` whose summary classifies
    as a failure). Each item carries a `notify` flag so the app posts a banner
    only when `NOTIFY_LOOP_FAILURE` is on; the menu lists them regardless.
    """
    from . import config
    from .notify import (
        _LOOP_PASS_KINDS,
        _failure_event,
        _reason_from_task_log,
    )
    from .spawn_budget import SPAWN_TIMEOUT_RETURN_CODE

    # Master gate (NOTIFY_POLL_S) AND the per-category toggle. The menu lists
    # every failure; only flagged ones post a banner.
    enabled = float(getattr(config, "NOTIFY_POLL_S", 0) or 0) > 0
    notify_flag = enabled and bool(getattr(config, "NOTIFY_LOOP_FAILURE", True))
    floor = now - _RESULT_WINDOW_S
    results: list[dict[str, Any]] = []

    # SOURCE 2 — dead children (the key case behind the reported scenario).
    try:
        rows = conn.execute(
            "SELECT id, prompt, role, chosen_cli, return_code, ended_at "
            "FROM tasks WHERE ended_at IS NOT NULL AND ended_at>=? "
            "AND return_code IS NOT NULL AND return_code!=0 AND return_code!=? "
            "AND timeout_respawned_as IS NULL ORDER BY ended_at DESC LIMIT ?",
            (floor, SPAWN_TIMEOUT_RETURN_CODE, int(limit) * 2),
        ).fetchall()
    except Exception:
        rows = []
    for row in rows:
        role, loop_id, label = _task_classification(row["role"], row["prompt"])
        if not role:
            label = row["chosen_cli"] or "child"
        ended_at = int(row["ended_at"] or now)
        age_s = max(0, now - ended_at)
        results.append({
            "id": f"fail:{row['id']}:{ended_at}",
            "task_id": row["id"],
            "kind": "failure",
            "role": role,
            "loop_id": loop_id,
            "loop_name": label,
            "title": f"{label} failed (rc={row['return_code']})",
            "summary": _reason_from_task_log(row["id"]),
            "ended_at": ended_at,
            "age_s": age_s,
            "age": fmt_age(age_s),
            "notify": notify_flag,
        })

    # SOURCE 1 — loop admission failures (spawn_error / budget / ERR summaries).
    ph = ",".join("?" for _ in _LOOP_PASS_KINDS)
    try:
        erows = conn.execute(
            f"SELECT e.id, e.kind, e.summary, e.target, e.created_at, t.role, t.prompt "
            f"FROM events e LEFT JOIN tasks t ON t.id=e.target "
            f"WHERE e.created_at>=? AND e.kind IN ({ph}) "
            f"ORDER BY e.created_at DESC LIMIT ?",
            (floor, *_LOOP_PASS_KINDS, int(limit) * 3),
        ).fetchall()
    except Exception:
        erows = []
    for row in erows:
        failure = _failure_event(row)
        if failure is None:
            continue
        label = failure["label"]
        created = int(row["created_at"] or now)
        age_s = max(0, now - created)
        results.append({
            "id": f"failev:{row['id']}",
            "task_id": failure.get("task_id", ""),
            "kind": "failure",
            "role": failure.get("role", ""),
            "loop_id": failure.get("loop_id", ""),
            "loop_name": label,
            "title": f"{label} could not run",
            "summary": failure["reason"],
            "ended_at": created,
            "age_s": age_s,
            "age": fmt_age(age_s),
            "notify": notify_flag,
        })

    results.sort(key=lambda r: r["ended_at"], reverse=True)
    return results[:limit]


def _timed_out_count(conn, now: int) -> int:
    """Children the wall-clock watchdog killed in the recent window (#80).

    The watchdog stamps `return_code = SPAWN_TIMEOUT_RETURN_CODE` (124) on a
    child it kills for running past `SPAWN_MAX_RUNTIME_S`. Counting them here
    makes a runtime kill observable in the status surface instead of silent."""
    from .spawn_budget import SPAWN_TIMEOUT_RETURN_CODE
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM tasks "
            "WHERE return_code=? AND ended_at>=?",
            (SPAWN_TIMEOUT_RETURN_CODE, now - _RESULT_WINDOW_S),
        ).fetchone()
    except Exception:
        return 0
    return int(row[0] or 0) if row else 0


def memory_cleanup(dry_run: bool = False, force: bool = False) -> dict[str, Any]:
    """Run the safe ThreadKeeper memory cleanup path.

    This trims peer server caches, applies the configured memory guard, and
    removes orphaned MCP server processes. It does not kill active spawned child
    agents; use task_kill() when ending active agent work is intentional.
    """
    conn = get_db()
    _refresh_rss(conn)

    from . import memory_guard, process_health

    before = agent_status_snapshot(refresh=False)
    if dry_run:
        trim_request = {
            "requested": [],
            "count": 0,
            "reason": "agent_status_cleanup",
        }
    else:
        trim_request = memory_guard.request_reclaim(reason="agent_status_cleanup")
    guard = memory_guard.check_once(dry_run=dry_run, notify=False)
    orphan_cleanup = process_health.cleanup(dry_run=dry_run, force=force)
    after = agent_status_snapshot(refresh=True)

    return {
        "dry_run": dry_run,
        "force": force,
        "before": {
            "running_count": before["running_count"],
            "child_rss_mb": before["total_rss_mb"],
        },
        "after": {
            "running_count": after["running_count"],
            "child_rss_mb": after["total_rss_mb"],
        },
        "peer_trim_requested": trim_request,
        "guard": {
            "warn": len(guard.get("warn", [])),
            "kill": len(guard.get("kill", [])),
            "killed": guard.get("killed", []),
            "retired": guard.get("retired", []),
            "failed": guard.get("failed", []),
            "skipped": guard.get("skipped", []),
            "aggregate": guard.get("aggregate", {}),
            "reclaim_requests": guard.get("reclaim_requests", {}),
            "local_reclaim": guard.get("local_reclaim"),
            "handled_controls": guard.get("handled_controls", []),
        },
        "orphans": {
            "count": len(orphan_cleanup.get("orphans", [])),
            "killed": orphan_cleanup.get("killed", []),
            "failed": orphan_cleanup.get("failed", []),
            "skipped": orphan_cleanup.get("skipped", []),
        },
    }


def format_memory_cleanup(result: dict[str, Any]) -> str:
    action = "dry_run" if result.get("dry_run") else "applied"
    before = result["before"]
    after = result["after"]
    trim = result["peer_trim_requested"]
    guard = result["guard"]
    orphans = result["orphans"]
    lines = [
        (
            f"{action}: child_agents "
            f"{before['running_count']}->{after['running_count']} "
            f"child_rss {before['child_rss_mb']}MB->{after['child_rss_mb']}MB"
        ),
        (
            f"peer_trim_requested={trim.get('count', 0)} "
            f"pids={','.join(str(p) for p in trim.get('requested', [])) or '-'}"
        ),
        (
            f"guard warn={guard['warn']} kill={guard['kill']} "
            f"killed={len(guard['killed'])} retired={len(guard['retired'])} "
            f"skipped={len(guard.get('skipped', []))} "
            f"failed={len(guard['failed'])}"
        ),
        (
            f"orphans={orphans['count']} killed={len(orphans['killed'])} "
            f"skipped={len(orphans.get('skipped', []))} "
            f"failed={len(orphans['failed'])}"
        ),
    ]
    local = guard.get("local_reclaim")
    if local:
        lines.append(
            f"local_reclaim before={local['before_mb']}MB "
            f"after={local['after_mb']}MB freed={local['freed_mb']}MB"
        )
    return "\n".join(lines)


def _agent_status_snapshot(
    conn,
    now: int,
    limit: int,
    *,
    freshness: str,
    include_recent: bool = True,
    allow_external: bool = True,
) -> dict[str, Any]:
    agents = _running_agents(conn, now, limit)
    summary = _running_summary(conn)
    loops = _loop_statuses(conn, agents, summary, now, allow_external=allow_external)
    running_count = sum(totals["count"] for totals in summary.values())
    github_budget = github_budget_state(
        conn,
        now_t=now,
        ensure_schema=False,
    )

    return {
        "generated_at": now,
        "rss_freshness": freshness,
        "running_count": running_count,
        "displayed_agent_count": len(agents),
        "omitted_agent_count": max(0, running_count - len(agents)),
        "total_rss_kb": sum(totals["rss_kb"] for totals in summary.values()),
        "total_rss_mb": sum(totals["rss_mb"] for totals in summary.values()),
        "enabled_loop_count": sum(1 for loop in loops if loop["enabled"]),
        "running_loop_count": sum(1 for loop in loops if loop["status"] == "running"),
        "ready_loop_count": sum(1 for loop in loops if loop["status"] == "ready"),
        "loops": loops,
        "github_budget": github_budget,
        "recent_results": _recent_results(conn, now) if include_recent else [],
        "recent_failures": _recent_failures(conn, now) if include_recent else [],
        "timed_out_count": _timed_out_count(conn, now),
        "agents": agents,
    }


def agent_status_snapshot(
    refresh: bool = False,
    limit: int = 50,
    *,
    conn=None,
    include_recent: bool = True,
    allow_external: bool = True,
) -> dict[str, Any]:
    """Return a JSON-ready snapshot of autonomous loops and running children.

    ``refresh=True`` is for explicit write callers (the CLI and refresh tool).
    Observational callers receive only the last persisted RSS/lifecycle cache.
    A display-only caller may supply a query-only connection and disable
    external backlog checks and recent task-log reads.
    """
    now = int(time.time())
    if conn is not None:
        if refresh:
            _refresh_rss(conn)
        return _agent_status_snapshot(
            conn,
            now,
            limit,
            freshness="refreshed" if refresh else "cached",
            include_recent=include_recent,
            allow_external=allow_external,
        )
    if refresh:
        conn = get_db()
        try:
            _refresh_rss(conn)
            return _agent_status_snapshot(
                conn,
                now,
                limit,
                freshness="refreshed",
                include_recent=include_recent,
                allow_external=allow_external,
            )
        finally:
            conn.close()
    with read_db() as conn:
        return _agent_status_snapshot(
            conn,
            now,
            limit,
            freshness="cached",
            include_recent=include_recent,
            allow_external=allow_external,
        )


def format_agent_status(snapshot: dict[str, Any]) -> str:
    timed_out = snapshot.get("timed_out_count", 0)
    timed_out_disp = f" timed_out={timed_out}" if timed_out else ""
    lines = [
        f"loops enabled={snapshot.get('enabled_loop_count', 0)} "
        f"running={snapshot.get('running_loop_count', 0)} "
        f"ready={snapshot.get('ready_loop_count', 0)} "
        f"child_rss={snapshot['total_rss_mb']}MB "
        f"rss_freshness={snapshot.get('rss_freshness', 'cached')}{timed_out_disp} "
        f"{format_github_budget(snapshot.get('github_budget') or {})}"
    ]
    for loop in snapshot.get("loops", []):
        backlog = ""
        if loop.get("backlog_label"):
            backlog = f" backlog={loop['backlog_count']} {loop['backlog_label']}"
        lines.append(
            f"  {loop['name']} status={loop['status']} "
            f"verdict={loop.get('verdict', 'unknown')} "
            f"thread_alive={loop.get('thread_alive', False)} "
            f"last={loop['last_age']} success={loop.get('last_success_age', 'never')} "
            f"rss={loop['rss_mb']}MB{backlog} "
            f"desc={json.dumps(loop.get('description', ''), ensure_ascii=False)} "
            f"work={json.dumps(loop['work'], ensure_ascii=False)}"
        )
    if snapshot.get("running_count", 0):
        lines.append(
            f"agents={snapshot['running_count']} "
            f"displayed={snapshot.get('displayed_agent_count', len(snapshot['agents']))} "
            f"omitted={snapshot.get('omitted_agent_count', 0)} "
            f"rss_total={snapshot['total_rss_mb']}MB"
        )
    for agent in snapshot["agents"]:
        lines.append(
            f"  {agent['name']} task={agent['task_id']} "
            f"pid={agent['pid']} status={agent['status']} "
            f"rss={agent['rss_mb']}MB elapsed={agent['elapsed']} "
            f"desc={json.dumps(agent.get('description', ''), ensure_ascii=False)} "
            f"work={json.dumps(agent['work'], ensure_ascii=False)}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Show thread-keeper autonomous learning loop status."
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument(
        "--settings-catalog",
        action="store_true",
        help="print the CLI/model/effort and learning-agent settings catalog as JSON",
    )
    parser.add_argument(
        "--refresh-catalog",
        action="store_true",
        help="with --settings-catalog, bypass the runtime model cache",
    )
    parser.add_argument(
        "--update-cli",
        metavar="CLI",
        help="update one supported agent CLI through its vendor-supported updater",
    )
    parser.add_argument(
        "--no-refresh",
        action="store_true",
        help="use cached RSS values instead of measuring live processes",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="maximum number of running child agents to return",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="refresh continuously until interrupted",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=5.0,
        help="seconds between --watch refreshes",
    )
    parser.add_argument(
        "--cleanup-memory",
        action="store_true",
        help="trim ThreadKeeper caches and retire orphan/over-limit server processes",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="with --cleanup-memory, show the cleanup plan without applying it",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="with --cleanup-memory, use SIGKILL for orphan cleanup",
    )
    args = parser.parse_args(argv)

    if args.update_cli:
        from .model_catalog import update_cli
        try:
            result = update_cli(args.update_cli)
        except (RuntimeError, ValueError) as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0

    if args.settings_catalog:
        from .model_catalog import settings_catalog
        print(json.dumps(
            settings_catalog(refresh=args.refresh_catalog),
            ensure_ascii=False, sort_keys=True,
        ))
        return 0

    if args.cleanup_memory:
        result = memory_cleanup(dry_run=args.dry_run, force=args.force)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        else:
            print(format_memory_cleanup(result))
        return 0

    while True:
        snap = agent_status_snapshot(
            refresh=not args.no_refresh,
            limit=max(1, args.limit),
        )
        if args.json:
            print(json.dumps(snap, ensure_ascii=False, sort_keys=True))
        else:
            print(format_agent_status(snap))
        if not args.watch:
            return 0
        sys.stdout.flush()
        time.sleep(max(0.5, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
