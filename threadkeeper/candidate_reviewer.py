"""Candidate-reviewer daemon — closes the extract → SKILL.md gap.

Architecture position relative to the other four loops:

  extract_daemon       — harvests heuristic candidates from
                         dialog_messages → extract_candidates.status='pending'
  candidate_reviewer   — THIS LOOP. Periodically wakes, reads the
                         pending queue, spawns an LLM child to decide
                         per candidate: SKILL.create / SKILL.patch /
                         NOTE / VERBATIM / REJECT.
  shadow_review        — parallel path: scans dialog_messages directly
                         for class-level signals (doesn't touch
                         extract_candidates).
  close_thread auto-review — fires on thread close with rich notes,
                         materializes from notes dump.
  curator              — audits the EXISTING library, doesn't generate
                         new entries.

Before this loop landed, pending candidates accumulated indefinitely:
extract harvested them, but materialization required the agent to call
`accept_candidate` / `skill_manage` manually — which the audit on
2026-05-16 confirmed agents rarely do. This daemon is the missing
consumer.

Trigger: every CANDIDATE_REVIEW_INTERVAL_S seconds (0 = off,
recommended 3600 = 1h — extract typically adds ~10 candidates/h so
hourly review keeps the queue from backing up).

Hardstops:
- Below CANDIDATE_REVIEW_MIN candidates → skip the spawn; not enough
  signal to justify the cost.
- Slim children must NOT start this daemon (cascade prevention via
  SEMANTIC_AVAILABLE).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time

from .config import (
    CANDIDATE_REVIEW_CANARY_EVERY,
    CANDIDATE_REVIEW_FLUSH_AGE_S,
    CANDIDATE_REVIEW_INTERVAL_S,
    CANDIDATE_REVIEW_MIN,
    CANDIDATE_REVIEW_BATCH_SIZE,
)
from .db import get_db
from .project_scope import format_provenance, learning_input_where
from .helpers import daemon_sleep, single_flight_lock
from . import daemon_state, identity
from .review_prompts import SKILL_WRITING_RULES
from . import reviewer_canaries

logger = logging.getLogger(__name__)

_started = False

CANDIDATE_REVIEW_PROMPT_PREFIX = "You are a CANDIDATE REVIEWER"

CANDIDATE_REVIEW_PROMPT = (
    CANDIDATE_REVIEW_PROMPT_PREFIX
    + """ for thread-keeper's extract queue.

The extract daemon harvests heuristic candidates from agent dialog
into the `extract_candidates` table (status='pending'). Your job is to
decide each candidate's fate. Inventory below lists every pending
candidate with its kind heuristic, rationale, session, day and content
snippet, PLUS the SKILL CATALOG of every installed skill (name and
description), so you can tell a real gap from a duplicate.

PROCEDURE — for each candidate (or coherent cluster of candidates),
choose exactly one action:

  1. SKILL.create — a cluster of related candidates from at least two
     distinct sessions or days expresses a
     class-level rule worth a durable SKILL.md, and no catalog skill
     covers that task class. Call:
        skill_manage(
            action='create',
            name='<kebab-case-class-name>',
            description='Use when <triggers>; not for <boundary>.',
            content='<body with ## Steps, ## Check, ## Not for, ## Why>',
            evidence_sessions='<session>,<session>'
        )
     Then for every candidate id that fed into this skill, call:
        reject_candidate(id=<id>, reason='materialized as skill:<name>')
     The skill IS the materialization; the candidates are no longer
     pending business.

  2. SKILL.patch — candidate refines a skill from the catalog with the
     same task class and the same trigger: that skill was used and failed,
     was corrected by the user, or is contradicted by new facts. Call:
        skill_manage(
            action='patch', name=..., old_string=..., new_string=...,
            patch_reason='used_failed'|'used_corrected'|'contradicted',
            evidence='<one line>'
        )
     Then reject the underlying candidate(s).

  3. SKILL.write_file — candidate is a related detail with a different
     trigger, worth keeping under an existing skill but not in its main
     SKILL.md. First patch SKILL.md with a line that points to the new
     file, then add it as a references/ sub-file:
        skill_manage(
            action='write_file', name=..., sub_path='references/<topic>.md',
            content=...
        )
     Then reject the underlying candidate.

  4. NOTE — per-incident decision worth keeping but NOT skill-level
     (one-off observation, in-flight bug repro). Requires a
     thread_id; if no fitting open thread exists, skip and leave
     pending. Call:
        accept_candidate(id=..., target_kind='note', thread_id=...)

  5. VERBATIM — user quote / statement worth preserving verbatim in
     brief(). Call:
        accept_candidate(id=..., target_kind='verbatim')

  6. LESSON — only when a compact lesson is a better fallback than a
     SKILL.md. Before a new `lesson_append`, call:
        lesson_neighbors(title=<prospective>, summary=<prospective>,
                         body=<prospective>, k=3)
     Read relevant suggested slugs. Patch/consolidate an incumbent when it
     covers the rule; otherwise add `[[suggested-slug]]` to the new body when
     the lessons are related, then call `lesson_append(...)`. If an existing
     lesson already covers the rule and the candidate shows it was broken
     again, call `lesson_violation(slug=<existing>, evidence=<one line>)`
     and accept the candidate as that lesson instead of duplicating it.

  7. REJECT — false positive that slipped past extract's noise
     filters (system prompt fragment, log dump, etc.). Call:
        reject_candidate(id=..., reason='<one-line>')

DECISION RULES:

- A single episode is not a skill. When a cluster comes from one
  session and one day, prefer a LESSON, or leave it pending until the
  task repeats.
- MERGE before CREATE. If 2-5 candidates form a coherent cluster
  (same domain, same rule, paraphrased), create ONE skill that
  covers all of them. Don't spawn N narrow skills.
- LIMIT 2 new skills per pass. If the queue suggests more, pick the
  2 highest-leverage clusters; leave the rest pending for next pass.
- NEVER touch [PROTECTED] or [PLUGIN] skills in the catalog — those
  are pinned, foreground-authored, or owned by a plugin. If a candidate seems to belong
  to a protected skill, REJECT the candidate (don't patch protected).
- For action=NOTE without a clear thread_id — DON'T guess. Leave the
  candidate pending; an agent may pick the right thread later.
- NOTE and VERBATIM keep the candidate's scope. A candidate marked
  scope=unresolved came from a session outside any known project, where
  recall never reaches, so resolve it as SKILL, LESSON or REJECT.
- An `operational_recovery` candidate is bounded metadata, not a transcript.
  Never infer or request raw arguments, raw output, paths, secrets, or an
  unrecorded causal link. If it becomes a LESSON, pass
  `source='action_outcome_candidate:<candidate id>'` to `lesson_append` so
  source deletion can invalidate that lesson.
- Skip-and-leave-pending IS a valid action — but ONLY when no other
  action fits, not as a default. Most candidates should resolve to
  one of REJECT / NOTE / VERBATIM / SKILL.

""" + SKILL_WRITING_RULES + """

OUTPUT — write a one-paragraph summary at the end of your run:
   "Processed N candidates: K created skills, P patched skills,
   M notes, V verbatim, R rejected, S left-pending. Reason for any
   created skill: ..."

"""
)


# ──────────────────────────────────────────────────────────────────────
# Pure functions: cursor + inventory collection
# ──────────────────────────────────────────────────────────────────────

def _last_review_ts(conn: sqlite3.Connection) -> int:
    """High-water timestamp of the most recent candidate review pass."""
    try:
        row = conn.execute(
            "SELECT target FROM events WHERE kind='candidate_review_pass' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    if not row or not row["target"]:
        return 0
    try:
        return int(row["target"])
    except (ValueError, TypeError):
        return 0


def _record_review_pass(conn: sqlite3.Connection, ts: int,
                       outcome: str) -> None:
    try:
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, "
            "created_at) VALUES (?, 'candidate_review_pass', ?, ?, ?)",
            (identity._session_id or "", str(ts), outcome[:300],
             int(time.time())),
        )
        conn.commit()
    except sqlite3.OperationalError:
        logger.debug("candidate_reviewer: record_pass failed",
                     exc_info=True)


def _pass_due(conn: sqlite3.Connection, now_t: int) -> bool:
    last = _last_review_ts(conn)
    return last <= 0 or now_t >= last + int(CANDIDATE_REVIEW_INTERVAL_S)


def _format_candidate(row: dict) -> str:
    """One inventory line per pending candidate.

    The full source session and its day let the reviewer pass real
    evidence_sessions when a cluster repeats across sessions.
    """
    snip = (row.get("content") or "")[:300].replace("\n", " ")
    if len(row.get("content") or "") > 300:
        snip += "…"
    day = time.strftime("%Y-%m-%d", time.gmtime(int(row.get("created_at") or 0)))
    scope = format_provenance(row.get("memory_scope"), row.get("project_id"))
    return (
        f"  #{row['id']} kind={row['kind']} {scope} "
        f"session={row.get('source_cid') or '-'} day={day} "
        f"why={(row.get('rationale') or '?')[:60]}\n"
        f"    content: {snip}"
    )


def _active_skills_dump(conn: sqlite3.Connection) -> str:
    """Every installed skill (name + description) for the reviewer."""
    from .skill_catalog import catalog_prompt_block

    try:
        return catalog_prompt_block(conn)
    except (OSError, sqlite3.OperationalError):
        logger.debug("candidate_reviewer: catalog unavailable", exc_info=True)
        return ""


# The reviewer already proposed a fate for these candidates: the proposal is
# still waiting, or the user declined to keep the candidate.
_DISPOSITION_OPEN = (
    "EXISTS (SELECT 1 FROM memory_proposals p "
    "WHERE p.tool_name IN ('accept_candidate','reject_candidate') "
    "AND CAST(json_extract(p.arguments, '$.id') AS INTEGER)=extract_candidates.id "
    "AND (p.status IN ('pending','applying') "
    "OR (p.status='rejected' AND p.tool_name='accept_candidate')))"
)


def _reviewable_where(stale_cutoff: int) -> tuple[str, tuple]:
    """Pending, fresh candidates of any scope with no disposition in flight."""
    scope, params = learning_input_where("extract_candidates")
    return (
        f"status='pending' AND created_at > ? AND {scope} "
        f"AND NOT {_DISPOSITION_OPEN}",
        (stale_cutoff, *params),
    )


def _collect_pending(conn: sqlite3.Connection) -> tuple[str, int]:
    """Build the inventory the reviewer child will read.

    Returns (dump_text, n_pending) where n_pending counts every surfaced
    candidate. Only candidates within last 30 days are surfaced — older =
    stale, likely already overtaken by fresh dialog. At most
    CANDIDATE_REVIEW_BATCH_SIZE of them, oldest first, go into one prompt;
    the rest stay pending for the next pass instead of growing the prompt
    without bound (#24).
    """
    where, params = _reviewable_where(int(time.time()) - 30 * 86400)
    limit = max(1, int(CANDIDATE_REVIEW_BATCH_SIZE))
    try:
        total = int(conn.execute(
            f"SELECT COUNT(*) FROM extract_candidates WHERE {where}", params,
        ).fetchone()[0])
        rows = conn.execute(
            "SELECT id, kind, source_uuid, source_cid, content, "
            "       rationale, created_at, project_id, memory_scope "
            f"FROM extract_candidates WHERE {where} "
            "ORDER BY created_at ASC, id ASC LIMIT ?",
            (*params, limit),
        ).fetchall()
    except sqlite3.OperationalError:
        return ("", 0)
    if not rows:
        return ("", 0)
    shown = (
        f"n={len(rows)}" if len(rows) == total
        else f"n={len(rows)} of {total}; the rest stay pending for the next pass"
    )
    parts: list[str] = [f"PENDING CANDIDATES ({shown})\n"]
    parts.extend(_format_candidate(dict(r)) for r in rows)
    return ("\n".join(parts), total)


def _oldest_pending_ts(conn: sqlite3.Connection) -> int:
    """created_at of the oldest surfaced (non-stale) pending candidate, or 0."""
    where, params = _reviewable_where(int(time.time()) - 30 * 86400)
    try:
        row = conn.execute(
            f"SELECT MIN(created_at) FROM extract_candidates WHERE {where}", params,
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row[0]) if row and row[0] else 0


def _reviewer_rejections(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Pending reject proposals made by candidate-reviewer children."""
    return conn.execute(
        "SELECT id, arguments FROM memory_proposals "
        "WHERE status='pending' AND tool_name='reject_candidate' "
        "AND child_cid IN (SELECT spawned_cid FROM tasks WHERE prompt LIKE ?) "
        "ORDER BY id",
        (CANDIDATE_REVIEW_PROMPT_PREFIX + "%",),
    ).fetchall()


def _proposal_arguments(raw: str) -> dict:
    try:
        arguments = json.loads(raw or "{}")
    except ValueError:
        return {}
    return arguments if isinstance(arguments, dict) else {}


def _candidate_id(arguments: dict) -> int:
    try:
        return int(arguments.get("id") or 0)
    except (ValueError, TypeError):
        return 0


def apply_reviewer_rejections(conn: sqlite3.Connection) -> int:
    """Apply the reviewer's reject proposals; return how many candidates closed.

    The reviewer child only proposes. A rejection closes a queue entry and
    creates no durable memory, so the trusted loop owner applies it here.
    Acceptances, skills and lessons are decided by the proposal reviewer.
    """
    from .tools.extract import reject_pending_candidate

    closed = 0
    for row in _reviewer_rejections(conn):
        arguments = _proposal_arguments(row["arguments"])
        result = reject_pending_candidate(
            conn, _candidate_id(arguments), str(arguments.get("reason") or ""),
        )
        status = "failed" if result.startswith("ERR") else "accepted"
        conn.execute(
            "UPDATE memory_proposals SET status=?, decided_at=?, result=? "
            "WHERE id=? AND status='pending'",
            (status, int(time.time()), result, row["id"]),
        )
        conn.commit()
        closed += status == "accepted"
    return closed


def _running_reviewer_children(conn: sqlite3.Connection) -> list[str]:
    """Running candidate-review task ids, reaping dead rows.

    Candidate review consumes one global queue. Two reviewers launched from
    different foreground MCP servers will read the same candidates and burn
    memory doing duplicate work, so this loop is machine-wide single-flight.
    """
    from .helpers import alive
    try:
        rows = conn.execute(
            "SELECT id, pid FROM tasks WHERE ended_at IS NULL "
            "AND prompt LIKE ?",
            (CANDIDATE_REVIEW_PROMPT_PREFIX + "%",),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    now = int(time.time())
    running: list[str] = []
    touched = False
    for r in rows:
        pid = int(r["pid"] or 0)
        if pid > 0 and not alive(pid):
            conn.execute(
                "UPDATE tasks SET ended_at=? WHERE id=? AND ended_at IS NULL",
                (now, r["id"]),
            )
            touched = True
            continue
        running.append(r["id"])
    if touched:
        conn.commit()
    return running


def _review_spawn_lock():
    """Cross-process guard for check-running-then-spawn.

    The tasks-table running check is not atomic across foreground MCP
    processes. A short file lock prevents two daemon ticks from both observing
    no reviewer and spawning duplicate children for the same pending queue.
    """
    return single_flight_lock("candidate-reviewer")


# ──────────────────────────────────────────────────────────────────────
# Synchronous pass + daemon loop
# ──────────────────────────────────────────────────────────────────────

def _canaries_for_this_pass(conn: sqlite3.Connection) -> list:
    due, number = reviewer_canaries.canary_due(conn, int(CANDIDATE_REVIEW_CANARY_EVERY))
    return reviewer_canaries.canaries_for_pass(number) if due else []


def run_review_pass(force: bool = False, *, scheduled: bool = False) -> str:
    """Execute one candidate review pass synchronously.

    Returns a short status string:
      - 'disabled'             — env knob off and not forced
      - 'not_due'              — checked recently; interval high-water not due
      - 'below_threshold n=X'  — fewer than CANDIDATE_REVIEW_MIN
                                 pending; skip the spawn
      - 'spawned task_id=…'    — reviewer child launched
      - 'spawn_error: …'       — spawn() rejected (budget cap, etc.)
    """
    if CANDIDATE_REVIEW_INTERVAL_S <= 0 and not force:
        return "disabled"
    conn = get_db()
    now = int(time.time())
    if not force and not _pass_due(conn, now):
        _record_review_pass(conn, _last_review_ts(conn), "not_due")
        return "not_due"
    if not daemon_state.claim_pass(
        "candidate_review", CANDIDATE_REVIEW_INTERVAL_S, scheduled=scheduled,
        conn=conn, now=now,
    ):
        _record_review_pass(conn, _last_review_ts(conn), "not_due")
        return "not_due"
    with _review_spawn_lock() as locked:
        if not locked:
            return "candidate_review_running n=1 (single-flight lock)"

        reviewer_canaries.evaluate_finished(conn)
        apply_reviewer_rejections(conn)
        if reviewer_canaries.reviewer_paused(conn) and not force:
            out = (
                "paused_lenient_reviewer: the reviewer accepted known-bad canary "
                "candidates twice in a row; run candidate_review_run(force=True) "
                "after fixing its prompt or model"
            )
            _record_review_pass(conn, now, out)
            return out

        running = _running_reviewer_children(conn)
        if running:
            out = f"candidate_review_running n={len(running)} (single-flight)"
            _record_review_pass(conn, now, out)
            return out

        inventory, n_pending = _collect_pending(conn)
        if n_pending < CANDIDATE_REVIEW_MIN:
            flush_age = float(CANDIDATE_REVIEW_FLUSH_AGE_S or 0)
            oldest = _oldest_pending_ts(conn)
            aged_out = (
                n_pending > 0 and flush_age > 0
                and oldest and now - oldest >= flush_age
            )
            if not aged_out:
                _record_review_pass(
                    conn, now,
                    f"below_threshold pending={n_pending} "
                    f"min={CANDIDATE_REVIEW_MIN}",
                )
                return f"below_threshold n={n_pending}"
            # Age-flush: a trickle of candidates must not be starved by the
            # min-count gate until the 30-day stale window silently drops
            # them — review the undersized queue anyway.

        canaries = _canaries_for_this_pass(conn)
        if canaries:
            inventory += "\n" + "\n".join(reviewer_canaries.inventory_lines(conn, canaries))
        active_skills = _active_skills_dump(conn)
        # The harvested candidate `content` snippets are untrusted observed
        # dialog (issue #76) — fence them as data. The active-skills list
        # is our own DB state, so it stays outside the fence.
        from .review_prompts import DATA_FENCE, fence_observed
        full_prompt = (
            CANDIDATE_REVIEW_PROMPT
            + DATA_FENCE + "\n\n"
            + active_skills
            + fence_observed(inventory, "pending candidate snippets")
        )

        from .spawn_result import parse_spawn_result
        from .tools.spawn import spawn  # type: ignore
        try:
            result = spawn(
                prompt=full_prompt,
                visible=False,
                capture_output=True,
                permission_mode="auto",
                role="candidate_reviewer",
                write_origin="candidate_review",
                memory_access="propose",
                slim=True,
                # De-privileged (issue #76): path-scoped skill/lesson/
                # candidate tools only — no bare Read/Write. Reference
                # files go through skill_manage(action='write_file').
                extra_allowed_tools=(
                    "mcp__thread-keeper__skill_manage,"
                    "mcp__thread-keeper__skill_list,"
                    "mcp__thread-keeper__accept_candidate,"
                    "mcp__thread-keeper__reject_candidate,"
                    "mcp__thread-keeper__lesson_append,"
                    "mcp__thread-keeper__lesson_neighbors,"
                    "mcp__thread-keeper__lesson_violation,"
                    "mcp__thread-keeper__mark_skill_materialized"
                ),
            )
        except Exception as e:
            _record_review_pass(
                conn, _last_review_ts(conn), f"spawn_error: {e}"
            )
            return f"spawn_error: {e}"

        spawn_result = parse_spawn_result(result)
        if not spawn_result.ok:
            out = f"spawn_error: {spawn_result.reason}"
            _record_review_pass(conn, _last_review_ts(conn), out)
            return out

        _record_review_pass(
            conn, now,
            f"spawned pending={n_pending} :: {spawn_result.text[:140]}",
        )
        if canaries and spawn_result.task_id:
            reviewer_canaries.record_canary_pass(conn, spawn_result.task_id, canaries)
        return spawn_result.text


def _serve_loop() -> None:
    """Daemon body. Sleep → tick → sleep, until process dies."""
    while True:
        try:
            run_review_pass(scheduled=True)
        except Exception:
            logger.debug("candidate_reviewer tick failed", exc_info=True)
        daemon_sleep(CANDIDATE_REVIEW_INTERVAL_S)


def start_candidate_reviewer_daemon() -> None:
    """Idempotent daemon starter. Uses the same spawned/background child
    cascade prevention as shadow_review / curator / extract."""
    global _started
    from .daemon_liveness import daemon_thread_alive, start_daemon_thread
    if _started and daemon_thread_alive("candidate_reviewer"):
        return
    if CANDIDATE_REVIEW_INTERVAL_S <= 0:
        return
    from .config import BACKGROUND_DAEMONS_ALLOWED, SEMANTIC_AVAILABLE
    if not BACKGROUND_DAEMONS_ALLOWED:
        return
    if not SEMANTIC_AVAILABLE:
        return
    start_daemon_thread("candidate_reviewer", _serve_loop)
    _started = True
