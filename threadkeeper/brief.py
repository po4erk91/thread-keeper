"""Brief rendering and dialog log helper.

`render_brief` builds the multi-section ctx string returned by the
`brief()` MCP tool: ctx header, core_memory, inbox, tasks_running,
live_peers, worktree_safety, open/idle/closed threads, style, verbatim, query-relevant
hits, weak_spots, concepts, distill_pending, extract_pending,
pickup_top, evolve_pending, and the trailing user-facing reminder.

`_append_dialog_log` writes one line per cross-session signal to the
shared dialog log tailed by open_dialog_window().
"""

import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Optional

from .config import (
    SEMANTIC_AVAILABLE, DIALOG_LOG, BRIEF_LEAN, DB_PATH,
    PICKUP_CLAIM_TTL_S,
)
from .helpers import fmt_age, q
from .task_spool import append_spool_text
from . import identity
from .identity import _detect_self_cid, _ensure_cursor
from .retrieval import retrieve_notes
from .project_scope import recall_where, reviewable_where


# Parallelism cue regex: matches user-language signals that work
# decomposes into multiple independent units. The actual locale bundles
# (English + Russian + count-plural-noun families) live in i18n.py.
from .i18n import SPAWN_CUE_RE as _SPAWN_CUE_RE  # noqa: E402


# Lesson bodies use inline code for concrete commands, flags, and practices.
# Restricting reconciliation to those exact references keeps the brief cue
# useful without treating broad, loosely related prose as a contradiction.
_LESSON_CODE_RE = re.compile(r"`([^`\n]+)`")
_LESSON_DEBUNK_RE = re.compile(
    r"\b(?:never|do not|don't|must not|should not|avoid|no longer|"
    r"not (?:a |an )?(?:reliable|valid|fresh|safe)|"
    r"does not (?:prove|verify|validate|confirm)|"
    r"(?:is|are) cached)\b",
    re.IGNORECASE,
)
_LESSON_RECOMMEND_RE = re.compile(
    r"\b(?:use|run|invoke|execute|check|verify|validate|gate(?:\s+\w+){0,2}"
    r"\s+on|rely on|prefer|always|must|should)\b",
    re.IGNORECASE,
)


def _log_hint_event(render_conn: sqlite3.Connection, kind: str, target: str,
                    summary: str, now: int) -> None:
    """Best-effort hint telemetry without mutating a query-only renderer.

    Direct low-level callers can still record the event through their writable
    connection. Observational MCP calls use a query-only connection, so the
    telemetry is skipped for those calls.
    """
    def _write(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?,?,?,?,?)",
            (identity._session_id or "", kind, target, summary, now),
        )

    try:
        query_only = bool(render_conn.execute("PRAGMA query_only").fetchone()[0])
        if not query_only:
            _write(render_conn)
            render_conn.commit()
    except sqlite3.OperationalError:
        pass


def _lesson_reconciliation_candidates() -> list[tuple[str, str, str]]:
    """Return newer debunks paired with older lessons still recommending them.

    Lessons are append-ordered, but an in-place lesson patch keeps its file
    position. The timestamp is therefore primary, with file order as the
    same-second tie-breaker.
    """
    try:
        from .lessons import iter_lessons
        lesson_rows = list(iter_lessons())
    except (OSError, UnicodeError):
        return []

    def references(body: str) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for match in _LESSON_CODE_RE.finditer(body):
            reference = " ".join(match.group(1).split())
            if not reference:
                continue
            line_start = body.rfind("\n", 0, match.start()) + 1
            line_end = body.find("\n", match.end())
            if line_end < 0:
                line_end = len(body)
            found.setdefault(reference, []).append(body[line_start:line_end])
        return found

    rows = sorted(
        (
            (int(item.get("ts") or 0), index, item,
             references(str(item.get("body") or "")))
            for index, item in enumerate(lesson_rows)
        ),
        key=lambda row: (row[0], row[1]),
    )
    candidates: list[tuple[str, str, str]] = []
    recommended_by: dict[str, list[str]] = {}
    for _, _, newer, newer_refs in rows:
        debunked = {
            reference for reference, contexts in newer_refs.items()
            if any(_LESSON_DEBUNK_RE.search(context) for context in contexts)
        }
        newer_slug = str(newer.get("slug") or "?")
        for reference in debunked:
            for older_slug in recommended_by.get(reference, []):
                candidates.append((newer_slug, older_slug, reference))
        for reference, contexts in newer_refs.items():
            if any(
                _LESSON_RECOMMEND_RE.search(context)
                and not _LESSON_DEBUNK_RE.search(context)
                for context in contexts
            ):
                recommended_by.setdefault(reference, []).append(newer_slug)
    return candidates


_LESSON_PROPOSAL_TOOLS = ("lesson_append", "lesson_patch")


def _pending_proposal_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Pending proposals this session may review, by tool. Empty when the
    queue is unreadable (children are not authorized to read it)."""
    where, params = reviewable_where("memory_proposals")
    try:
        rows = conn.execute(
            "SELECT tool_name, COUNT(*) FROM memory_proposals "
            f"WHERE status='pending' AND {where} GROUP BY tool_name",
            params,
        ).fetchall()
    except sqlite3.DatabaseError:
        return {}
    return {str(row[0]): int(row[1]) for row in rows}


def _proposal_queue_line(counts: dict[str, int]) -> str:
    total = sum(counts.values())
    skills = counts.get("skill_manage", 0)
    lessons = sum(counts.get(tool, 0) for tool in _LESSON_PROPOSAL_TOOLS)
    other = total - skills - lessons
    return (
        f"memory_proposals pending={total} "
        f"(skills={skills} lessons={lessons} other={other}; "
        "decided by the proposal reviewer; list with memory_proposals)"
    )


def _unread_event_count(conn: sqlite3.Connection) -> int:
    session_id = identity._session_id
    if session_id is None:
        # A read-only SessionStart has no cursor and cannot have unread events.
        return 0
    _ensure_cursor(conn)
    cursor = conn.execute(
        "SELECT last_event_id FROM cursors WHERE session_id=?", (session_id,)
    ).fetchone()
    last_event_id = cursor["last_event_id"] if cursor else 0
    return conn.execute(
        "SELECT COUNT(*) FROM events WHERE id > ? AND session_id != ?",
        (last_event_id, session_id),
    ).fetchone()[0]


def render_brief(conn: sqlite3.Connection, query: str = "", k: int = 6,
                 scope: str = "full", lean: Optional[bool] = None,
                 consumer_cli: Optional[str] = None) -> str:
    now = int(time.time())
    out: list[str] = []
    thread_filter, thread_params = recall_where("threads")
    dialog_filter, dialog_params = recall_where("dialog_messages")
    core_filter, core_params = recall_where("core_memory")
    verbatim_filter, verbatim_params = recall_where("v")
    dialectic_filter, dialectic_params = recall_where("user_dialectic")

    # Footprint controls (default scope='full' + non-lean → byte-identical
    # output). `full` renders everything; any other scope ('query') renders
    # only the live working set (ctx, inbox, tasks, threads, query hits),
    # skipping the static memory the SessionStart hook already injected once.
    # `lean` (env THREADKEEPER_BRIEF_LEAN, set by the hook) drops the nudge/meta
    # sections from the always-on injection; each stays reachable on demand.
    # eff_lean folds both: any non-full scope is implicitly lean.
    full = scope == "full"
    if lean is None:
        lean = BRIEF_LEAN
    eff_lean = lean or not full

    # ── cross-provider egress gate (issue #74) ────────────────────────────
    # Personal-class sections (verbatim quotes + dialectic user-model) egress to
    # whatever LLM vendor backs the consuming CLI. Under a restricted
    # THREADKEEPER_MEMORY_EGRESS policy, omit them when the consumer is a
    # third-party vendor. Default ('all') keeps allow_personal True and never
    # resolves the consumer — output stays byte-identical to pre-#74.
    from . import egress
    egress_policy = egress.current_policy()
    allow_personal = True
    if egress_policy != "all":
        if consumer_cli is None:
            consumer_cli = (
                os.environ.get("THREADKEEPER_EGRESS_CONSUMER")
                or identity.active_cli()
            )
        allow_personal = egress.personal_allowed(consumer_cli, egress_policy)

    # ── ctx ───────────────────────────────────────────────────────────────
    last = conn.execute(
        "SELECT started_at, ended_at FROM sessions "
        "WHERE id IS NOT ? ORDER BY started_at DESC LIMIT 1",
        (identity._session_id,),
    ).fetchone()
    last_str = "first" if last is None else fmt_age(now - (last["ended_at"] or last["started_at"]))
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    sem = "on" if SEMANTIC_AVAILABLE else "off"

    # live=N: events from OTHER sessions since this session's cursor
    fresh = _unread_event_count(conn)
    self_cid = _detect_self_cid()

    # Without statistics SQLite can scan every visible project row twice.
    # Both peer queries only need the last five minutes, even on a new install.
    recent_dialog = (
        "FROM dialog_messages INDEXED BY idx_dialog_created "
        "WHERE created_at > ? AND session_id IS NOT NULL AND session_id != '' "
        "AND content NOT LIKE '[tool_result]%' AND content NOT LIKE '[Image%' "
        f"AND {dialog_filter}"
    )
    recent_params = (now - 300, *dialog_params)
    peers_n = conn.execute(
        f"SELECT COUNT(DISTINCT session_id) c {recent_dialog} AND session_id != ?",
        (*recent_params, self_cid or ""),
    ).fetchone()["c"]

    out.append(
        f"ctx sess={identity._session_id or '-'} last={last_str} sem={sem} "
        f"live={fresh} peers={peers_n} cid={self_cid[:8] if self_cid else '-'} "
        f"now={now_iso}"
    )

    # ── core_memory ───────────────────────────────────────────────────────
    # Letta-style RAM tier: always-shown, ordered by priority DESC. Use
    # sparingly — these are "what new-claude must know" lines.
    try:
        core_rows = conn.execute(
            "SELECT key, key_name, content, priority FROM core_memory "
            f"WHERE {core_filter} ORDER BY priority DESC, key ASC", core_params
        ).fetchall()
    except sqlite3.OperationalError:
        core_rows = []
    if core_rows and full:
        out.append("")
        out.append("core_memory")
        for r in core_rows:
            snip = r["content"][:120].replace("\n", " ")
            if len(r["content"]) > 120:
                snip += "…"
            out.append(f"  [P{r['priority']}] {r['key_name'] or r['key']}: {q(snip)}")

    # ── inbox (unread signals to me) ──────────────────────────────────────
    if self_cid:
        unread = conn.execute(
            "SELECT id, from_cid, to_cid, kind, content, created_at FROM signals "
            "WHERE (to_cid = ? OR to_cid IS NULL) AND from_cid != ? "
            "AND read_at IS NULL ORDER BY created_at DESC LIMIT 10",
            (self_cid, self_cid),
        ).fetchall()
        if unread:
            out.append("")
            out.append(f"inbox unread={len(unread)} (call inbox() to read+mark)")
            for s in unread[:5]:
                ago = fmt_age(now - s["created_at"])
                scope = "*" if s["to_cid"] is None else "→me"
                snip = s["content"][:90].replace("\n", " ")
                if len(s["content"]) > 90:
                    snip += "…"
                out.append(
                    f"  #{s['id']} {scope} from={s['from_cid'][:8]} "
                    f"+{s['kind']} {ago}_ago {q(snip)}"
                )

    # ── tasks_running ─────────────────────────────────────────────────────
    # Only my own spawned children that are still alive. This is deliberately
    # a cached view: reconciling task lifecycle belongs to tasks_refresh(), not
    # to a read-only brief render.
    if self_cid:
        running = conn.execute(
            "SELECT id, pid, prompt, started_at, spawned_cid FROM tasks "
            "WHERE parent_cid=? AND ended_at IS NULL "
            "ORDER BY started_at DESC LIMIT 5",
            (self_cid,),
        ).fetchall()
        if running:
            out.append("")
            out.append("tasks_running")
            for t in running:
                cid = (t["spawned_cid"] or "?")[:8]
                snip = t["prompt"][:60].replace("\n", " ")
                if len(t["prompt"]) > 60:
                    snip += "…"
                out.append(
                    f"  {t['id']} pid={t['pid']} cid={cid} "
                    f"age={fmt_age(now - t['started_at'])} {q(snip)}"
                )

    # ── spawn_hint ────────────────────────────────────────────────────────
    # Behavioral nudge: agents systematically under-use spawn(). They read
    # "tool exists" but never reach for it as a parallelism primitive.
    # Surface a one-line trigger when conditions suggest decomposition would
    # help (work piling up, never-spawned this conversation, or explicit
    # parallel cue in user message).
    if self_cid and not eff_lean:
        try:
            active_n = conn.execute(
                "SELECT COUNT(*) c FROM threads WHERE state='active'"
            ).fetchone()["c"]
            idle_n = conn.execute(
                "SELECT COUNT(*) c FROM threads WHERE state='idle'"
            ).fetchone()["c"]
            running_kids = conn.execute(
                "SELECT COUNT(*) c FROM tasks "
                "WHERE parent_cid=? AND ended_at IS NULL",
                (self_cid,),
            ).fetchone()["c"]
            ever_kids = conn.execute(
                "SELECT COUNT(*) c FROM tasks WHERE parent_cid=?",
                (self_cid,),
            ).fetchone()["c"]
        except sqlite3.OperationalError:
            active_n = idle_n = running_kids = ever_kids = 0

        cue_hit = None
        try:
            row = conn.execute(
                "SELECT content FROM dialog_messages "
                "WHERE session_id=? AND role='user' AND created_at > ? "
                "AND content NOT LIKE '[tool_result]%' "
                "ORDER BY created_at DESC LIMIT 1",
                (self_cid, now - 600),
            ).fetchone()
            if row:
                m = _SPAWN_CUE_RE.search(row["content"])
                if m:
                    cue_hit = m.group(0)
        except sqlite3.OperationalError:
            pass

        # Show hint only when not already parallelizing AND there's a real signal.
        show = running_kids == 0 and (active_n >= 3 or idle_n >= 3 or cue_hit)
        if show:
            # Count consecutive hint-shows since the last actual spawn() for
            # this cid. Escalates phrasing when the agent keeps ignoring.
            consecutive_ignored = 0
            try:
                last_spawn_at = conn.execute(
                    "SELECT MAX(started_at) m FROM tasks WHERE parent_cid=?",
                    (self_cid,),
                ).fetchone()["m"] or 0
                consecutive_ignored = conn.execute(
                    "SELECT COUNT(*) c FROM events "
                    "WHERE kind='spawn_hint_shown' AND target=? "
                    "AND created_at > ?",
                    (self_cid, last_spawn_at),
                ).fetchone()["c"]
            except sqlite3.OperationalError:
                pass

            parts = [
                f"active={active_n}",
                f"idle={idle_n}",
                f"children={running_kids}",
            ]
            if ever_kids == 0:
                parts.append("never_spawned=1")
            if cue_hit:
                parts.append(f"user_cue={q(cue_hit)}")
            if consecutive_ignored >= 3:
                parts.append(f"ignored={consecutive_ignored}x")
            out.append("")
            out.append("spawn_hint " + " ".join(parts))

            warn = "⚠️ " if consecutive_ignored >= 3 else ""
            if cue_hit:
                out.append(
                    f"  → {warn}user signaled decomposable work. DO NOT "
                    "answer linearly — spawn(prompt, role=...) each unit "
                    "NOW, sync via inbox/wait"
                )
            elif ever_kids == 0:
                out.append(
                    f"  → {warn}never spawned this convo. BEFORE answering: "
                    "does request split into ≥2 independent units? if yes → "
                    "spawn(prompt, role=...) each, don't go serial"
                )
            else:
                out.append(
                    f"  → {warn}work piling up. DECOMPOSE: "
                    "spawn(prompt, role=...) for each independent unit "
                    "before answering"
                )
            if consecutive_ignored >= 3:
                out.append(
                    f"  ⚠️ hint shown {consecutive_ignored}× without spawn — "
                    "reflex is FAILING. next response must spawn() or "
                    "explain why decomp doesn't apply"
                )

            # Log this show so the next render_brief can detect repeated ignore.
            _log_hint_event(conn, "spawn_hint_shown", self_cid, "", now)

    # ── live_peers ────────────────────────────────────────────────────────
    # Recent activity (last 5 min) from concurrent claude conversations.
    # Identity is jsonl conversation_id. Self is marked with `*`.
    peer_rows = conn.execute(
        "SELECT session_id, role, content, created_at "
        f"{recent_dialog} ORDER BY created_at DESC LIMIT 200",
        recent_params,
    ).fetchall()
    by_sess: dict[str, dict] = {}
    for r in peer_rows:
        sid = r["session_id"]
        d = by_sess.setdefault(sid, {"last_user": None, "last_at": 0, "msgs": 0})
        d["msgs"] += 1
        if r["created_at"] > d["last_at"]:
            d["last_at"] = r["created_at"]
        if r["role"] == "user" and d["last_user"] is None:
            d["last_user"] = dict(r)
    if by_sess and full:
        ordered = sorted(by_sess.items(), key=lambda x: x[1]["last_at"], reverse=True)
        out.append("")
        out.append("live_peers (* = you)")
        for sid, d in ordered[:6]:
            marker = "*" if sid == self_cid else " "
            u = d["last_user"]
            if u:
                snip = u["content"][:80].replace("\n", " ")
                if len(u["content"]) > 80:
                    snip += "…"
                out.append(
                    f" {marker}{sid[:8]} u={q(snip)} "
                    f"u_age={fmt_age(now - u['created_at'])} msgs={d['msgs']}"
                )
            else:
                out.append(
                    f" {marker}{sid[:8]} (no user msg) msgs={d['msgs']} "
                    f"last={fmt_age(now - d['last_at'])}_ago"
                )

    # ── worktree_safety ──────────────────────────────────────────────────
    # Concurrent sessions can otherwise stage, commit, or push each other's
    # work from a shared checkout. The spawn path must give every session its
    # own worktree; until that is true, make the boundary explicit in the
    # session-start snapshot where git actions are planned.
    if peers_n and full:
        out.append("")
        out.append(f"worktree_safety peers={peers_n}")
        out.append(
            "  → concurrent sessions detected. BEFORE commit/push: verify "
            "this session has its own git worktree. If it does not, do NOT "
            "stage broadly, commit, or push — move the work to an isolated "
            "worktree first"
        )

    # ── open ──────────────────────────────────────────────────────────────
    open_t = conn.execute(
        f"SELECT * FROM threads WHERE state='active' AND {thread_filter} "
        "ORDER BY last_touched_at DESC", thread_params
    ).fetchall()
    if open_t:
        out.append("")
        out.append("open")
        for t in open_t:
            parts = [f"  {t['id']}", f"q={q(t['question'])}"]
            if t["parent_id"]:
                parts.append(f"p={t['parent_id']}")
            if t["last_move"]:
                parts.append(f"last={q(t['last_move'][:90])}")
            parts.append(f"age={fmt_age(now - t['opened_at'])}")
            out.append(" ".join(parts))
            # failed_paths: kind='failed' notes are dead ends already walked
            # (tried X, broke because Y). They live flat in `notes` and never
            # reached the brief, so the agent kept re-walking them. Surface the
            # most recent few per thread as a compact field beneath the thread.
            fails = conn.execute(
                "SELECT content FROM notes WHERE thread_id=? AND kind='failed' "
                "ORDER BY created_at DESC LIMIT 3",
                (t["id"],),
            ).fetchall()
            if fails:
                joined = " ⋯ ".join(
                    f["content"][:80].replace("\n", " ") for f in fails
                )
                out.append(f"    failed_paths={q(joined)}")

    # ── idle ──────────────────────────────────────────────────────────────
    idle_t = conn.execute(
        f"SELECT * FROM threads WHERE state='idle' AND {thread_filter} "
        "ORDER BY last_touched_at DESC LIMIT 5", thread_params
    ).fetchall()
    if idle_t:
        out.append("")
        out.append("idle")
        for t in idle_t:
            out.append(
                f"  {t['id']} q={q(t['question'])} "
                f"dorm={fmt_age(now - t['last_touched_at'])}"
            )

    # ── closed (recent) ───────────────────────────────────────────────────
    closed_t = conn.execute(
        f"SELECT * FROM threads WHERE state='closed' AND {thread_filter} "
        "ORDER BY last_touched_at DESC LIMIT 3", thread_params
    ).fetchall()
    if closed_t:
        out.append("")
        out.append("closed_recent")
        for t in closed_t:
            out.append(f"  {t['id']} out={q((t['outcome'] or '-')[:120])}")

    # ── thread_hint (open-thread nudge for hook-less clients) ─────────────
    # Claude Code / Copilot get the open-thread reminder from the
    # UserPromptSubmit hook (tk-thread-nudge.sh); their SessionStart hook
    # sets THREADKEEPER_BRIEF_NO_THREAD_NUDGE so this path stays quiet and
    # doesn't double-fire. Clients with NO hook mechanism (Claude Desktop,
    # Codex, Antigravity CLI, VS Code) call brief() directly — they have no
    # env set, so the nudge surfaces here instead. See
    # nudges.compute_thread_nudge.
    if not eff_lean and not os.environ.get("THREADKEEPER_BRIEF_NO_THREAD_NUDGE"):
        try:
            from .nudges import compute_thread_nudge
            th_nudge = compute_thread_nudge(conn, identity._session_id or "")
        except (sqlite3.OperationalError, ImportError):
            th_nudge = None
        if th_nudge:
            out.append("")
            out.append(th_nudge)
            _log_hint_event(conn, "thread_hint_shown", self_cid or "", "", now)

    # ── memory_nudge ──────────────────────────────────────────────────────
    # Counter-driven (active push, not just passive surface): when N mutating
    # events have passed in this session without a memory save, escalate from
    # soft hint to demanding ⚠️. See threadkeeper/nudges.py for thresholds.
    try:
        from .nudges import compute_memory_nudge
        mem_nudge = compute_memory_nudge(conn, identity._session_id or "")
    except (sqlite3.OperationalError, ImportError):
        mem_nudge = None
    if mem_nudge and not eff_lean:
        out.append("")
        out.append(mem_nudge)

    # Memory writes from loops and session agents wait as proposals; surface
    # the whole queue so no kind of proposal sits unseen.
    pending_proposals = _pending_proposal_counts(conn)
    if pending_proposals:
        out.append("")
        out.append(_proposal_queue_line(pending_proposals))

    # ── skill_hint ────────────────────────────────────────────────────────
    # Behavioral nudge: after a rich thread closes, the lessons inside
    # it (insights + repeated moves) should
    # be materialized as a reusable skill mirrored across configured roots,
    # not just sit in notes. Trigger only on threads recently closed AND
    # rich enough to be worth a class-level skill — never on one-off chatter.
    #
    # Rich = ≥5 notes total AND ≥2 of those tagged 'insight' or 'move'.
    # Recently_closed = closed within last 24h.
    # Suppress if a "skill_materialized" event already logged for the thread.
    if self_cid and not eff_lean:
        try:
            rich_closed = conn.execute(
                "SELECT t.id, t.question, t.outcome, "
                "  (SELECT COUNT(*) FROM notes n WHERE n.thread_id=t.id) AS n_total, "
                "  (SELECT COUNT(*) FROM notes n WHERE n.thread_id=t.id "
                "   AND n.kind IN ('insight','move')) AS n_rich "
                "FROM threads t "
                "WHERE t.state='closed' AND t.last_touched_at > ? "
                "  AND NOT EXISTS ("
                "    SELECT 1 FROM events e "
                "    WHERE e.kind='skill_materialized' AND e.target=t.id"
                "  ) "
                "ORDER BY t.last_touched_at DESC LIMIT 5",
                (now - 86400,),
            ).fetchall()
        except sqlite3.OperationalError:
            rich_closed = []

        candidates = [r for r in rich_closed
                      if r["n_total"] >= 5 and r["n_rich"] >= 2]
        if candidates:
            # Count consecutive shows since the last skill_materialized event
            # for this cid — escalates if the agent keeps ignoring.
            try:
                last_mat_at = conn.execute(
                    "SELECT MAX(created_at) m FROM events "
                    "WHERE kind='skill_materialized' AND session_id=?",
                    (identity._session_id or "",),
                ).fetchone()["m"] or 0
                consecutive_ignored = conn.execute(
                    "SELECT COUNT(*) c FROM events "
                    "WHERE kind='skill_hint_shown' AND target=? "
                    "AND created_at > ?",
                    (self_cid, last_mat_at),
                ).fetchone()["c"]
            except sqlite3.OperationalError:
                consecutive_ignored = 0

            top = candidates[0]
            out.append("")
            parts = [
                f"n={top['n_total']}",
                f"rich={top['n_rich']}",
            ]
            if consecutive_ignored >= 3:
                parts.append(f"ignored={consecutive_ignored}x")
            out.append("skill_hint " + " ".join(parts))
            warn = "⚠️ " if consecutive_ignored >= 3 else ""
            out.append(
                f"  → {warn}closed thread is rich (≥5 notes, ≥2 insight/move). "
                "MATERIALIZE: invoke skill-creator or skill_manage to write "
                "<class-level-name>/SKILL.md from the insights — don't let "
                "learnings sit only in notes"
            )
            if consecutive_ignored >= 3:
                out.append(
                    f"  ⚠️ hint shown {consecutive_ignored}× without "
                    "materialization — next reply must invoke skill-creator "
                    "or explain why the thread isn't class-level"
                )

            # Log this show so the next render_brief can detect repeated ignore.
            _log_hint_event(conn, "skill_hint_shown", self_cid, top["id"], now)

    # ── skill_nudge ───────────────────────────────────────────────────────
    # Counter-driven companion to skill_hint: skill_hint reads thread state,
    # this one reads session event-counter. Together they catch "we have a
    # rich thread, materialize it" (hint) AND "we've been working hard
    # without saving any skill — likely missing something" (nudge).
    try:
        from .nudges import compute_skill_nudge
        sk_nudge = compute_skill_nudge(conn, identity._session_id or "")
    except (sqlite3.OperationalError, ImportError):
        sk_nudge = None
    if sk_nudge and not eff_lean:
        out.append("")
        out.append(sk_nudge)

    # ── lesson_patch ──────────────────────────────────────────────────────
    # Lesson bodies often need a narrow correction (for example, a stale
    # cross-link). Surface the atomic operation in the startup brief so an
    # agent does not reserialize a long, otherwise-correct lesson with
    # lesson_append just to change one line.
    if not eff_lean:
        out.append("")
        out.append("lesson_patch")
        out.append(
            "  lesson_patch(slug, old_string, new_string): replace one "
            "unique lesson-body substring without rewriting the full lesson"
        )

    # ── consulted_lessons (this session) ──────────────────────────────────
    # Lessons keep their access telemetry in lesson_usage rather than events:
    # lesson_list records a view and lesson_get records a full recall. Surface
    # the lessons touched since this session started so a later brief can show
    # which procedural memory was actually consulted, including its durable
    # read/view counts and the most recent full recall.
    try:
        session = conn.execute(
            "SELECT started_at FROM sessions WHERE id=?",
            (identity._session_id,),
        ).fetchone()
        session_started_at = session["started_at"] if session else now
        consulted_lessons = conn.execute(
            "SELECT slug, last_used_at, last_viewed_at, use_count, view_count "
            "FROM lesson_usage "
            "WHERE last_used_at >= ? OR last_viewed_at >= ? "
            "ORDER BY MAX(COALESCE(last_used_at, 0), "
            "             COALESCE(last_viewed_at, 0)) DESC, slug ASC",
            (session_started_at, session_started_at),
        ).fetchall()
    except sqlite3.OperationalError:
        consulted_lessons = []
    if consulted_lessons and full:
        out.append("")
        out.append("consulted_lessons")
        for lesson in consulted_lessons:
            parts = []
            if lesson["view_count"]:
                parts.append(f"viewed×{lesson['view_count']}")
            if lesson["use_count"]:
                parts.append(f"used×{lesson['use_count']}")
            if lesson["last_used_at"]:
                parts.append(
                    f"last_recalled={fmt_age(now - lesson['last_used_at'])}_ago"
                )
            out.append(f"  {lesson['slug']}: {' '.join(parts)}")

    # ── consulted_skills (this session) ───────────────────────────────────
    # Surface which skills the agent actually invoked / viewed in the
    # current session, plus any user-judgment outcomes ('helped' /
    # 'partial' / 'wrong'). Drives the patch-loop: if a recently-
    # consulted skill turned out 'wrong', the agent should PATCH it
    # before forgetting context, not next session.
    try:
        sess = identity._session_id or ""
        consulted = conn.execute(
            "SELECT target, kind, summary FROM events "
            "WHERE session_id = ? "
            "  AND kind IN ('skill_view', 'skill_use', 'skill_patch', "
            "               'skill_create', 'skill_outcome') "
            "  AND NOT EXISTS (SELECT 1 FROM skill_usage s "
            "                  WHERE s.name=events.target AND s.classification='fixture') "
            "ORDER BY created_at ASC",
            (sess,),
        ).fetchall()
    except sqlite3.OperationalError:
        consulted = []
    if consulted and full:
        # Group by skill name, collect kinds + outcomes.
        per_skill: dict[str, dict] = {}
        for r in consulted:
            tgt = r["target"] or "?"
            slot = per_skill.setdefault(
                tgt, {"used": 0, "viewed": 0, "patched": 0, "created": 0,
                       "outcomes": []},
            )
            kind = r["kind"]
            if kind == "skill_use":
                slot["used"] += 1
            elif kind == "skill_view":
                slot["viewed"] += 1
            elif kind == "skill_patch":
                slot["patched"] += 1
            elif kind == "skill_create":
                slot["created"] += 1
            elif kind == "skill_outcome" and r["summary"]:
                slot["outcomes"].append(r["summary"])
        out.append("")
        out.append("consulted_skills")
        for tgt in sorted(per_skill.keys()):
            s = per_skill[tgt]
            parts: list[str] = []
            if s["created"]:
                parts.append(f"created×{s['created']}")
            if s["viewed"]:
                parts.append(f"viewed×{s['viewed']}")
            if s["used"]:
                parts.append(f"used×{s['used']}")
            if s["patched"]:
                parts.append(f"patched×{s['patched']}")
            if s["outcomes"]:
                # Compact outcome tally
                tally: dict[str, int] = {}
                for o in s["outcomes"]:
                    tally[o] = tally.get(o, 0) + 1
                for o, n in tally.items():
                    parts.append(f"{o}×{n}")
            out.append(f"  {tgt}: {' '.join(parts)}")

    # ── style ─────────────────────────────────────────────────────────────
    style_rows = conn.execute("SELECT key, value FROM style").fetchall()
    if style_rows and full:
        out.append("")
        out.append("style " + " ".join(f"{r['key']}={r['value']}" for r in style_rows))

    # ── verbatim (reactivated threads first) ───────────────────────────────
    qt = conn.execute(
        "SELECT v.speaker, v.content, "
        "  ("
        "    SELECT COUNT(*) FROM events n "
        "    WHERE n.target=v.thread_id AND n.kind LIKE 'note:%' "
        "      AND n.created_at >= v.created_at "
        "      AND EXISTS ("
        "        SELECT 1 FROM events p "
        "        WHERE p.target=n.target "
        "          AND p.kind IN ('idle_thread','close_thread') "
        "          AND p.created_at >= v.created_at "
        "          AND (p.created_at < n.created_at "
        "               OR (p.created_at=n.created_at AND p.id < n.id)) "
        "          AND NOT EXISTS ("
        "            SELECT 1 FROM events n2 "
        "            WHERE n2.target=n.target AND n2.kind LIKE 'note:%' "
        "              AND (n2.created_at > p.created_at "
        "                   OR (n2.created_at=p.created_at AND n2.id > p.id)) "
        "              AND (n2.created_at < n.created_at "
        "                   OR (n2.created_at=n.created_at AND n2.id < n.id))"
        "          )"
        "      )"
        "  ) AS react "
        f"FROM verbatim v WHERE {verbatim_filter} "
        "ORDER BY react DESC, v.created_at DESC, v.id DESC LIMIT 5",
        verbatim_params,
    ).fetchall()
    if qt and full and allow_personal:
        out.append("")
        out.append("verbatim (reactivated first)")
        for r in qt:
            out.append(f"  react={r['react']} {r['speaker']}> {q(r['content'][:200])}")
    elif full and not allow_personal:
        # Personal memory withheld from a third-party vendor under the egress
        # policy. Disclose it so the consuming agent knows personal context
        # exists but was intentionally not sent (rather than assuming none).
        out.append("")
        out.append(
            f"egress policy={egress_policy}: personal memory "
            f"(verbatim + user_model) withheld from "
            f"{egress.vendor_for(consumer_cli) or consumer_cli or 'this vendor'}"
        )

    # ── relevant_to_query (only if query passed) ──────────────────────────
    if query:
        hits = retrieve_notes(conn, query, k=k, mode="hybrid")
        if hits:
            out.append("")
            out.append(f"relevant q={q(query[:80])}")
            for hit in hits:
                snip = hit.content[:160].replace("\n", " ")
                if len(hit.content) > 160:
                    snip += "…"
                score = hit.display_score
                score_part = f"s={score:.2f} " if score is not None else ""
                out.append(
                    f"  {hit.thread_id or '-'} {hit.kind or '-'} "
                    f"{score_part}{q(snip)}"
                )

    # ── weak_spots ────────────────────────────────────────────────────────
    # Top categories with high recent failure rate, plus categories that have
    # registered probes but never been tested in this DB. Skip if both empty.
    try:
        weak = conn.execute(
            "SELECT category, fail_rate_7d, attempts, last_at FROM reliability "
            "WHERE fail_rate_7d IS NOT NULL AND attempts >= 3 "
            "ORDER BY fail_rate_7d DESC LIMIT 3"
        ).fetchall()
        unknown = conn.execute(
            "SELECT DISTINCT p.category FROM probes p "
            "LEFT JOIN reliability r ON r.category = p.category "
            "WHERE p.enabled = 1 AND r.category IS NULL LIMIT 3"
        ).fetchall()
    except sqlite3.OperationalError:
        weak, unknown = [], []
    if (weak or unknown) and full:
        out.append("")
        out.append("weak_spots")
        for r in weak:
            age = fmt_age(now - r["last_at"]) if r["last_at"] else "?"
            out.append(
                f"  {r['category']} fail7d={r['fail_rate_7d']:.2f} "
                f"n={r['attempts']} last={age}_ago"
            )
        for r in unknown:
            out.append(f"  {r['category']} (never_tested)")

    # ── concepts (high-confidence, recently corroborated) ──────────────────
    # Order by last_evidence_at (falling back to registration time for rows
    # never re-corroborated) so the brief surfaces concepts by real
    # corroboration recency, not just when they were first registered.
    try:
        cs = conn.execute(
            "SELECT id, description FROM concepts "
            f"WHERE confidence='high' AND {recall_where('concepts')[0]} "
            "ORDER BY COALESCE(last_evidence_at, registered_at) DESC LIMIT 3",
            recall_where("concepts")[1],
        ).fetchall()
    except sqlite3.OperationalError:
        cs = []
    if cs and full:
        out.append("")
        out.append("concepts (high-conf)")
        for c in cs:
            snip = c["description"][:140].replace("\n", " ")
            out.append(f"  {c['id']} {q(snip)}")

    # ── user_model (dialectic) ────────────────────────────────────────────
    # Honcho-inspired dialectic snapshot, tier-gated:
    #   ★ validated  — load-bearing; agent applies by default
    #   · observed   — pattern with backing; agent references, may mention
    # Hypothesis-tier claims are rendered separately (`currently_testing`)
    # so the agent treats them as active probes rather than facts.
    try:
        syn_rows = conn.execute(
            "SELECT id, claim, domain, confidence, tier, "
            "  support_count, contradict_count, valid_from, valid_to "
            "FROM user_dialectic "
            f"WHERE state='active' AND tier IN ('observed','validated') AND {dialectic_filter} "
            "ORDER BY "
            "  CASE tier WHEN 'validated' THEN 0 ELSE 1 END, "
            "  (support_count - contradict_count) DESC, "
            "  domain ASC "
            "LIMIT 12", dialectic_params
        ).fetchall()
    except sqlite3.OperationalError:
        syn_rows = []
    if syn_rows and full and allow_personal:
        try:
            validity_history_exists = conn.execute(
                "SELECT 1 FROM user_dialectic "
                f"WHERE valid_to IS NOT NULL AND {dialectic_filter} LIMIT 1",
                dialectic_params,
            ).fetchone() is not None
        except sqlite3.OperationalError:
            validity_history_exists = False
        # Group by domain inline (keep total ≤ 10 lines incl. headers).
        out.append("")
        if validity_history_exists:
            as_of = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
            out.append(f"user_model (dialectic, current as of {as_of})")
        else:
            out.append("user_model (dialectic)")
        grouped: dict[str, list] = {}
        order: list[str] = []
        for r in syn_rows:
            key = r["domain"] or "other"
            if key not in grouped:
                grouped[key] = []
                order.append(key)
            grouped[key].append(r)
        line_budget = 8
        for dom in order:
            if line_budget <= 0:
                break
            out.append(f"  [{dom}]")
            line_budget -= 1
            for r in grouped[dom]:
                if line_budget <= 0:
                    break
                tier = r["tier"] or "observed"
                tag = "★" if tier == "validated" else "·"
                snip = r["claim"][:140].replace("\n", " ")
                if len(r["claim"]) > 140:
                    snip += "…"
                out.append(f"    {tag} {snip}")
                line_budget -= 1

    # ── currently_testing (hypothesis-tier dialectic claims) ──────────────
    # Active probes the system is actively trying to confirm or refute —
    # NOT facts. Surfaced so the agent watches the next user moves through
    # this lens rather than ignoring weak claims until they accumulate
    # enough evidence to promote. Cap at 3 to avoid drowning the brief.
    try:
        hyp_rows = conn.execute(
            "SELECT id, claim, domain "
            "FROM user_dialectic "
            f"WHERE state='active' AND tier='hypothesis' AND {dialectic_filter} "
            "  AND support_count >= 1 "
            "ORDER BY last_evidence_at DESC, created_at DESC "
            "LIMIT 3", dialectic_params
        ).fetchall()
    except sqlite3.OperationalError:
        hyp_rows = []
    if hyp_rows and not eff_lean and allow_personal:
        out.append("")
        out.append("currently_testing (hypothesis — watch next user moves)")
        for r in hyp_rows:
            dom = f"[{r['domain']}] " if r["domain"] else ""
            snip = r["claim"][:140].replace("\n", " ")
            if len(r["claim"]) > 140:
                snip += "…"
            out.append(f"  ? {dom}{snip}")

    # ── distill_pending (votes >= 2) ───────────────────────────────────────
    try:
        ds = conn.execute(
            "SELECT id, kind, vote_sum FROM distill "
            f"WHERE vote_sum >= 2 AND exported_at IS NULL AND {recall_where('distill')[0]} "
            "ORDER BY vote_sum DESC LIMIT 3", recall_where("distill")[1]
        ).fetchall()
    except sqlite3.OperationalError:
        ds = []
    if ds and not eff_lean:
        out.append("")
        out.append("distill_pending (vote≥2)")
        for d in ds:
            out.append(
                f"  {d['id']} {d['kind']} votes={d['vote_sum']:.1f}"
            )

    # ── extract_pending ────────────────────────────────────────────────────
    try:
        ex_pending = conn.execute(
            "SELECT COUNT(*) c FROM extract_candidates WHERE status='pending' "
            f"AND {recall_where('extract_candidates')[0]}",
            recall_where("extract_candidates")[1],
        ).fetchone()["c"]
    except sqlite3.OperationalError:
        ex_pending = 0
    if ex_pending > 0 and not eff_lean:
        out.append("")
        out.append(
            f"extract_pending n={ex_pending} (review_candidates / "
            f"accept_candidate to materialize)"
        )

    # ── lesson_reconciliation ─────────────────────────────────────────────
    # Dedup finds overlapping lessons, but cannot tell when a newer lesson
    # disproves a concrete recommendation in an older one. Surface those
    # exact inline-code references so the older lesson can be patched or
    # cross-linked before it keeps steering future sessions the wrong way.
    if not eff_lean:
        reconciliation = _lesson_reconciliation_candidates()
        if reconciliation:
            out.append("")
            out.append("lesson_reconciliation")
            for newer, older, reference in reconciliation[:3]:
                out.append(
                    f"  `{reference}` debunked_by={newer} "
                    f"still_recommended_by={older}"
                )
            out.append(
                "  → reconcile each older lesson: patch its recommendation "
                "or cross-link the correcting lesson"
            )

    # ── pickup_top ────────────────────────────────────────────────────────
    # Surface the single oldest unclaimed unresolved thread as a hint that
    # a free-context session could pick it up. Only show when no high-value
    # current work (i.e. fewer than 3 active threads).
    try:
        active_count = conn.execute(
            f"SELECT COUNT(*) c FROM threads WHERE state='active' AND {thread_filter}",
            thread_params,
        ).fetchone()["c"]
        if active_count < 3 and not eff_lean:
            top = conn.execute(
                "SELECT id, question, last_touched_at FROM threads "
                "WHERE state IN ('active','idle') "
                f"AND {thread_filter} "
                "AND (claimed_at IS NULL OR claimed_at <= ?) "
                "AND last_touched_at <= ? "
                "ORDER BY last_touched_at ASC LIMIT 1",
                (*thread_params, now - PICKUP_CLAIM_TTL_S, now - 3 * 86400),
            ).fetchone()
            if top:
                out.append("")
                out.append("pickup_top")
                out.append(
                    f"  {top['id']} idle={fmt_age(now - top['last_touched_at'])} "
                    f"q={q(top['question'][:120])}"
                )
    except sqlite3.OperationalError:
        pass

    # ── evolve hints ──────────────────────────────────────────────────────
    # Reviewer-vetted (promoted) suggestions sort first and get a ★ so the
    # agent acts on them; dismissed ones drop out entirely. Falls back
    # gracefully on pre-migration DBs where `status` doesn't exist yet.
    try:
        pend = conn.execute(
            "SELECT suggestion, COALESCE(status,'pending') AS st FROM evolve "
            "WHERE applied=0 AND COALESCE(status,'pending') != 'dismissed' "
            "ORDER BY CASE WHEN COALESCE(status,'pending')='promoted' "
            "         THEN 0 ELSE 1 END, created_at DESC LIMIT 3"
        ).fetchall()
    except sqlite3.OperationalError:
        pend = conn.execute(
            "SELECT suggestion, 'pending' AS st FROM evolve WHERE applied=0 "
            "ORDER BY created_at DESC LIMIT 3"
        ).fetchall()
    if pend and not eff_lean:
        out.append("")
        out.append("evolve_pending")
        for e in pend:
            mark = "★ " if e["st"] == "promoted" else ""
            out.append(f"  {mark}{q(e['suggestion'][:200])}")

    # ── footer reminder: IDs are tool-call internals only ─────────────────
    # Evolve_pending #1 noted that brief's T-codes/cids leak into user-facing
    # replies when claude paraphrases. Loud trailing reminder beats quiet
    # style line buried mid-brief.
    if not eff_lean:
        out.append("")
        out.append(
            "⚠️ user-facing: paraphrase plain. Do NOT cite internal IDs above "
            "(thread T-codes, cids, signal #ids, session s_codes, task tk_codes, "
            "probe P-codes) when replying to the user — those are tool-call only."
        )

    return "\n".join(out)


def render_context(conn: sqlite3.Connection) -> tuple[str, dict]:
    """Build the runtime-context snapshot shared by the ``context()`` tool and
    the ``memory://context`` MCP resource.

    Returns ``(text, fields)`` where ``text`` is the legacy human-readable block
    and ``fields`` keys match the ``ContextStatus`` model constructor. Read-only:
    a single ``GROUP BY`` over ``threads``, no writes — safe for a host to pull
    automatically as a resource.
    """
    now = int(time.time())
    thread_filter, thread_params = recall_where("threads")
    counts = conn.execute(
        f"SELECT state, COUNT(*) c FROM threads WHERE {thread_filter} GROUP BY state",
        thread_params,
    ).fetchall()
    thread_counts = {r["state"]: r["c"] for r in counts}
    cs = " ".join(f"{k}={v}" for k, v in thread_counts.items()) or "empty"
    started = identity._session_start or now
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    text = (
        f"sess={identity._session_id} "
        f"started={fmt_age(now - started)}_ago "
        f"sem={'on' if SEMANTIC_AVAILABLE else 'off'} "
        f"db={DB_PATH} "
        f"threads[{cs}] "
        f"now={now_iso}"
    )
    fields = {
        "session_id": identity._session_id,
        "started_age_s": now - started,
        "semantic": bool(SEMANTIC_AVAILABLE),
        "db_path": str(DB_PATH),
        "thread_counts": thread_counts,
        "now": now_iso,
    }
    return text, fields


def _append_dialog_log(from_cid: Optional[str], to_cid: Optional[str],
                      kind: str, content: str) -> None:
    """Single-line log of every cross-session signal. Tailed by
    open_dialog_window() so the user sees the live conversation."""
    try:
        ts = datetime.now().strftime("%H:%M:%S")
        f = (from_cid or "?")[:8]
        t = (to_cid or "*")[:8]
        # collapse newlines so each signal stays on one log line
        body = content.replace("\n", " ⏎ ")
        if len(body) > 280:
            body = body[:280] + "…"
        line = f"[{ts}] {f} → {t:<8} [{kind:<9}] {body}\n"
        append_spool_text(DIALOG_LOG, line)
    except OSError:
        pass
