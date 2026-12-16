"""Private, read-only evidence for comparing agent spend with recorded results."""
from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict

from .agent_metadata import AGENT_ROLE_NAMES

_WRITERS = {"shadow_observer", "archivist", "candidate_reviewer", "dialectic_validator"}
_PROPOSAL_TYPES = {
    "reject_candidate": "candidates_filtered",
    "lesson_append": "lessons_added",
    "lesson_patch": "lessons_changed",
    "skill_manage": "skill_actions",
    "dialectic_claim": "claims",
    "dialectic_evidence": "evidence",
}


def _runs(conn, since, now):
    runs = conn.execute("""
        SELECT role, COUNT(*) AS runs, COUNT(*)-COUNT(tokens_total) AS missing,
               COALESCE(SUM(tokens_total),0) AS tokens,
               COUNT(CASE WHEN return_code=0 THEN 1 END) AS completed,
               COUNT(CASE WHEN return_code<>0 THEN 1 END) AS errors,
               NULLIF(SUM(ended_at IS NULL),0) AS running,
               NULLIF(COUNT(retry_of),0) AS retries,
               SUM(CASE WHEN retry_of IS NOT NULL THEN tokens_total END) AS retry_tokens,
               SUM(CASE WHEN return_code<>0 THEN tokens_total END) AS failed_tokens,
               NULLIF(SUM(chosen_cli='claude'),0) AS claude_runs,
               NULLIF(SUM(chosen_cli='claude')-COUNT(cache.target),0) AS unverified_claude,
               SUM(CAST(cache.summary AS INTEGER)) AS cache_reads
        FROM tasks t LEFT JOIN (
            SELECT target, MAX(summary) AS summary FROM events
            WHERE kind='claude_cache_read' AND created_at BETWEEN ? AND ? GROUP BY target
        ) cache ON cache.target=t.id AND t.chosen_cli='claude'
        WHERE COALESCE(ended_at,started_at) BETWEEN ? AND ? GROUP BY role
    """, (since, now, since, now))
    roles = defaultdict(Counter)
    fields = [column[0] for column in runs.description[1:]]
    for role, *values in runs:
        stats = roles[role if role in AGENT_ROLE_NAMES else "other"]
        stats.update({name: value for name, value in zip(fields, values, strict=True)
                      if value is not None})
    n, known, tokens, ok, errors = conn.execute("""
        SELECT COUNT(*), COUNT(tokens_total), SUM(tokens_total), SUM(succeeded), SUM(succeeded=0)
        FROM caliper_usage WHERE recorded_at BETWEEN ? AND ?
    """, (since, now)).fetchone()
    roles["caliper"].update(runs=n, missing=n-known, tokens=tokens or 0,
                            completed=ok or 0, errors=errors or 0)
    return dict(roles)


def _proposals(conn, since, now, results):
    rows = conn.execute("""
        SELECT t.role, t.id, t.tokens_total, p.tool_name, p.status, p.decided_at,
               CASE WHEN p.status='accepted' AND p.tool_name IN ('lesson_append','lesson_patch')
                    THEN substr(p.result,1,240) END
        FROM memory_proposals p JOIN tasks t ON t.spawned_cid=p.child_cid
        WHERE COALESCE(t.ended_at,t.started_at) BETWEEN ? AND ?
          AND p.created_at BETWEEN t.started_at AND ? AND p.child_cid<>''
    """, (since, now, now))
    proposing = defaultdict(dict)
    used = dict(conn.execute(
        "SELECT slug, last_used_at FROM lesson_usage WHERE last_used_at BETWEEN ? AND ?", (since, now)
    ))
    for role, task, tokens, tool, status, decided, response in rows:
        if role not in _WRITERS:
            continue
        proposing[role][task] = tokens
        stats = results[role]
        stats["proposals"] += 1
        if not decided or decided > now or status not in {"accepted", "failed", "rejected"}:
            stats["pending"] += 1
            continue
        stats[status] += 1
        if status != "accepted":
            continue
        stats[_PROPOSAL_TYPES.get(tool, "other_actions")] += 1
        match = re.match(r"ok slug=(\S+)", response or "")
        if match and used.get(match[1], 0) > decided:
            stats["lesson_changes_used_later"] += 1
    for role, tasks in proposing.items():
        results[role]["runs_with_proposals"] = len(tasks)
        results[role]["known_tokens_with_proposals"] = sum(v or 0 for v in tasks.values())


def _linked(conn, since, now, results):
    rows = conn.execute("""
        SELECT t.role, source.outcome, COUNT(DISTINCT t.id)
        FROM tasks t JOIN (
            SELECT task_id AS task, 'reports' AS outcome FROM curator_batches
                WHERE state='complete' AND report_written_at<=:now
            UNION ALL SELECT verify_task_id, 'verified_batches' FROM curator_batches
                WHERE verify_state='complete'
            UNION ALL SELECT research_task_id, 'research_delivered' FROM curator_batches
                WHERE research_state='complete'
            UNION ALL SELECT task_id, 'reviews' FROM model_router_passes
                WHERE status='complete' AND ended_at<=:now
            UNION ALL SELECT target, kind FROM events
                WHERE kind IN ('evolve_audit_complete','evolve_audit_incomplete')
                  AND created_at BETWEEN :since AND :now
        ) source ON source.task=t.id
        WHERE COALESCE(t.ended_at,t.started_at) BETWEEN :since AND :now
        GROUP BY t.role, source.outcome
    """, {"since": since, "now": now})
    for role, key, n in rows:
        results[role][key] = n
    results["model_router"]["routes_reviewed"] = conn.execute("""
        SELECT COUNT(*) FROM model_routes r JOIN model_router_passes p ON p.pass_id=r.pass_id
        JOIN tasks t ON t.id=p.task_id
        WHERE t.role='model_router' AND COALESCE(t.ended_at,t.started_at) BETWEEN ? AND ?
          AND p.status='complete' AND p.ended_at<=? AND r.decided_at<=?
    """, (since, now, now, now)).fetchone()[0]
    results["evolve_researcher"]["handed_off"] = conn.execute("""
        SELECT COUNT(DISTINCT t.id) FROM tasks t JOIN evolve_research_handoffs h
            ON h.owner_cid=t.spawned_cid AND h.owner_cid<>''
        WHERE t.role='evolve_researcher' AND COALESCE(t.ended_at,t.started_at) BETWEEN ? AND ?
          AND h.status='accepted' AND h.completed_at<=?
    """, (since, now, now)).fetchone()[0]


def _verdicts(conn, since, now, results):
    rows = conn.execute("""
        SELECT e.target, substr(e.summary,1,7)
        FROM events e JOIN tasks t ON t.spawned_cid=substr(e.target,1,instr(e.target,':')-1)
        JOIN events batch ON batch.target=t.id AND batch.kind='proposal_review_batch'
        JOIN json_each(CASE WHEN json_valid(batch.summary) THEN batch.summary ELSE '[]' END) j
          ON j.type='integer' AND e.target=t.spawned_cid||':'||j.value
        WHERE e.kind='memory_proposal_verdict' AND t.role='proposal_verifier' AND e.id>batch.id
          AND COALESCE(t.ended_at,t.started_at) BETWEEN ? AND ?
          AND e.created_at BETWEEN t.started_at AND ? ORDER BY e.id
    """, (since, now, now))
    last = {key: choice for key, choice in rows if choice in ('accept:', 'reject:')}
    stats = results["proposal_verifier"]
    accepts = sum(v == "accept:" for v in last.values())
    stats.update(verdicts=len(last), accepts=accepts, rejects=len(last)-accepts)


def _window_events(conn, since, now, window):
    """Activity by event time. No task attribution for older events without a task id."""
    rows = conn.execute("""
        SELECT kind, target, substr(summary,1,200) FROM events
        WHERE created_at BETWEEN ? AND ? AND kind IN (
            'evolve_issue_filed','roadmap_issue_applied','evolve_pr_landing',
            'curator_destructive_action','caliper_comparison')
        ORDER BY created_at, id
    """, (since, now))
    filed, opened, merged = set(), {}, set()
    for kind, target, summary in rows:
        if kind == "evolve_issue_filed" and target:
            filed.add(target)
        elif kind == "roadmap_issue_applied" and target:
            match = re.search(r"/pull/(\d+)/?$", summary or "")
            if match:
                opened[target] = match[1]
        elif kind == "evolve_pr_landing" and (summary or "").startswith("merged "):
            merged.add(target)
        elif kind == "curator_destructive_action":
            window["curator"]["changes"] += 1
        elif kind == "caliper_comparison" and target in ("improved", "no_improvement"):
            window["caliper"][target] += 1
    delivered = {issue for issue, pr in opened.items() if pr in merged}
    window["evolve_reviewer"].update(filed=len(filed), with_pr=len(filed & opened.keys()),
                                     with_merge=len(filed & delivered))
    window["evolve_applier"].update(issues_with_pr=len(opened), with_merge=len(delivered))
    grades, passed = conn.execute("""
        SELECT COUNT(*), SUM(success) FROM probe_results
        WHERE created_at BETWEEN ? AND ? AND note LIKE 'daemon-graded %' AND deleted=0
    """, (since, now)).fetchone()
    window["probe_runner"].update(graded=grades, passed=passed or 0)


def _unit(role, linked, window):
    if role in _WRITERS:
        return "accepted", linked["accepted"]
    units = {
        "curator": ("change", window["changes"]),
        "curator_researcher": ("handoff", linked["research_delivered"]),
        "proposal_verifier": ("verdict", linked["verdicts"]),
        "evolve_reviewer": ("filed", window["filed"]),
        "evolve_researcher": ("handoff", linked["handed_off"]),
        "evolve_applier": ("merged", window["with_merge"]),
        "model_router": ("review", linked["reviews"]),
        "probe_runner": ("grade", window["graded"]),
        "caliper": ("comparison", window["improved"] + window["no_improvement"]),
    }
    return units.get(role, ("", 0))


def usage_by_role(conn: sqlite3.Connection, since: int, now: int) -> dict:
    roles = _runs(conn, since, now)
    linked, window = defaultdict(Counter), defaultdict(Counter)
    _proposals(conn, since, now, linked)
    _linked(conn, since, now, linked)
    _verdicts(conn, since, now, linked)
    _window_events(conn, since, now, window)
    for role, stats in roles.items():
        if role in _WRITERS:
            linked[role].setdefault("proposals", 0)
            linked[role].setdefault("accepted", 0)
        if linked[role]:
            stats["linked"] = dict(linked[role])
        if window[role]:
            stats["window"] = dict(window[role])
        unit, count = _unit(role, linked[role], window[role])
        known = stats["runs"] - stats["missing"]
        if not known or stats["unverified_claude"]:
            continue
        stats["tokens_per_measured_run"] = round(stats["tokens"] / known)
        if count:
            stats["known_tokens_per_" + unit] = round(stats["tokens"] / count)
    return {role: dict(stats) for role, stats in roles.items()}
