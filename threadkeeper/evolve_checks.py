"""Read local counters for every audit. No free text crosses into the reviewer."""
from __future__ import annotations

import re
import sqlite3

from .agent_metadata import AGENT_ROLE_NAMES
from .db import legacy_connection_stats

DAY = 86400
CHECKS = ("system", "tokens", "memory", "security", "coordination")
CATEGORIES = (*CHECKS, "other")
IMPACTS = ("critical", "high", "normal")
_VERDICTS = {"clear", "finding", "tracked", "unknown"}
_MARKER = re.compile(r"^<!-- thread-keeper:priority ([a-z]+) ([a-z]+) -->")
_LEGACY = (
    ("security", r"security|privacy|credential|redact\w*|sanitiz\w*|vulnerabilit\w*|forgotten|expos\w*"),
    ("tokens", r"tokens?|quota|model cost|subscription windows?|repeated research"),
    ("memory", r"memory leaks?|rss|heap|out of memory|database connections?|allocation"),
    ("coordination", r"handoffs?|watchdog|dispatch|worker retr\w*|duplicate (?:issues?|work)"),
    ("system", r"fail\w*|broken|hangs?|crash\w*|regressions?|incorrect|stalled"),
)


def priority_marker(category: str, impact: str) -> str:
    if category not in CATEGORIES or impact not in IMPACTS:
        raise ValueError("invalid_issue_priority")
    return f"<!-- thread-keeper:priority {category} {impact} -->"


def issue_priority(issue: dict, labels: list[str]) -> tuple[int, int]:
    marker = _MARKER.match(issue.get("body") or "")
    if marker and marker[1] in CATEGORIES and marker[2] in IMPACTS:
        return CATEGORIES.index(marker[1]), IMPACTS.index(marker[2])
    text = " ".join([issue.get("title") or "", *labels]).lower()
    category = next((name for name, pattern in _LEGACY if re.search(rf"\b(?:{pattern})\b", text)),
                    "system" if "bug" in labels else "other")
    return CATEGORIES.index(category), IMPACTS.index("normal")


def valid_checks(text: str, category: str = "other") -> bool:
    fields = text.split()
    if len(fields) != len(CHECKS):
        return False
    for name, field in zip(CHECKS, fields):
        key, _, verdict = field.partition("=")
        if key != name or verdict not in _VERDICTS:
            return False
        if key == category and verdict != "finding":
            return False
    return True


def _counts(conn, query, *params):
    cursor = conn.execute(query, params)
    return {col[0]: int(value or 0) for col, value in zip(cursor.description, cursor.fetchone())}


def _usage(conn, since):
    rows = conn.execute(
        "SELECT role, COUNT(*), COUNT(tokens_total), SUM(tokens_total), "
        "SUM(return_code=0), SUM(return_code<>0) FROM tasks "
        "WHERE COALESCE(ended_at,started_at)>=? GROUP BY role", (since,),
    )
    roles = {}
    for role, runs, known, tokens, completed, errors in rows:
        key = role if role in AGENT_ROLE_NAMES else "other"
        totals = roles.setdefault(key, dict(runs=0, missing=0, tokens=0, completed=0, errors=0))
        totals["runs"] += runs
        totals["missing"] += runs - known
        totals["tokens"] += tokens or 0
        totals["completed"] += completed or 0
        totals["errors"] += errors or 0
    roles["caliper"] = _counts(conn, """
        SELECT COUNT(*) AS runs, COUNT(*)-COUNT(tokens_total) AS missing,
               SUM(tokens_total) AS tokens, SUM(succeeded) AS completed,
               SUM(succeeded=0) AS errors
        FROM caliper_usage WHERE recorded_at>=?""", since)
    return roles


def _tokens(conn, since, now):
    passes = _counts(conn, """
        SELECT COUNT(*) AS passes, MAX(expected_batches) AS largest_pass_batches,
               COUNT(*)-COUNT(DISTINCT inventory_fingerprint) AS repeated_inventories,
               COUNT(usage_limit_until) AS quota_pauses
        FROM curator_passes WHERE created_at>=?""", since)
    outcomes = _counts(conn, """
        SELECT SUM(kind='curator_pass' AND summary LIKE 'unchanged_inventory%') AS skipped_inventories,
               SUM(kind='shadow_review_pass' AND summary LIKE 'no_window reason=no_user_message%')
                   AS skipped_empty_windows,
               SUM(kind IN ('skill_materialized','skill_create')) AS skill_writes,
               SUM(kind='lesson_append') AS lesson_writes
        FROM events WHERE created_at>=?""", since)
    return {"24h": _usage(conn, now - DAY), "7d": _usage(conn, since),
            "curator_7d": passes, "outcomes_7d": outcomes}


def _system(conn, since, now):
    return _counts(conn, """
        SELECT COUNT(*) AS runs, SUM(return_code<>0) AS nonzero_exits,
               SUM(ended_at IS NOT NULL AND return_code IS NULL) AS missing_exit,
               SUM(ended_at IS NULL AND started_at<?) AS running_over_day,
               (SELECT COUNT(*) FROM events WHERE created_at>=? AND kind LIKE '%_pass'
                AND (summary LIKE 'ERR%' OR summary LIKE 'spawn_error%'
                    OR summary LIKE 'backlog_check_error%' OR summary LIKE 'inventory_error%'))
               AS failed_checks
        FROM tasks WHERE started_at>=? OR ended_at IS NULL""", now - DAY, since, since)


def _memory(conn, since, now):
    counters = _counts(conn, """
        SELECT COUNT(rss_kb) AS rss_samples, MAX(rss_kb) AS max_recorded_child_kb,
               SUM(CASE WHEN ended_at IS NULL THEN rss_kb ELSE 0 END) AS active_kb,
               (SELECT COUNT(*) FROM events WHERE created_at>=? AND kind IN
                ('memory_guard_warn','memory_guard_kill','memory_guard_aggregate_warn'))
               AS pressure_events
        FROM tasks WHERE started_at>=? OR ended_at IS NULL""", since, since)
    stats = legacy_connection_stats()
    counters.update(local_open_connections=stats["open"], local_writers=len(stats["write_holders"]))
    return counters


def _security(conn, since, now):
    return _counts(conn, """
        SELECT COUNT(*) AS public_research_runs,
               SUM(permission_mode='bypassPermissions') AS unrestricted,
               SUM(','||extra_allowed_tools||',' LIKE '%,Read,%'
                   OR ','||extra_allowed_tools||',' LIKE '%,Bash,%'
                   OR ','||extra_allowed_tools||',' LIKE '%,Grep,%'
                   OR ','||extra_allowed_tools||',' LIKE '%,Glob,%') AS local_reader_grants,
               (SELECT COUNT(*) FROM evolve_research_handoffs
                WHERE authorized_at>=? AND status='tampered') AS tampered
        FROM tasks WHERE started_at>=? AND role='evolve_researcher'""", since, since)


def _coordination(conn, since, now):
    return _counts(conn, """
        SELECT COUNT(*) AS handoffs, SUM(status='accepted') AS delivered,
               SUM(status IN ('failed','expired') OR
                   (status IN ('pending','writing') AND expires_at<?)) AS lost,
               (SELECT COUNT(*) FROM tasks WHERE started_at>=? AND retry_of IS NOT NULL) AS retries,
               (SELECT COUNT(*) FROM events WHERE created_at>=? AND kind='evolve_audit_incomplete')
               AS incomplete_audits,
               (SELECT COUNT(*) FROM events WHERE created_at>=? AND kind='evolve_issue_filed')
               AS issues_filed
        FROM evolve_research_handoffs WHERE authorized_at>=?""", now, since, since, since, since)


def audit_snapshot(conn, now: int) -> dict:
    snapshot = {}
    for name, check in zip(CHECKS, (_system, _tokens, _memory, _security, _coordination), strict=True):
        try:
            snapshot[name] = check(conn, now - 7 * DAY, now)
        except sqlite3.Error:
            snapshot[name] = {"unavailable": True}
    return snapshot
